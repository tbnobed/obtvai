"""On-demand, bounded source probes. Never changes analysis or editorial records."""
import asyncio
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from .models import MediaAsset, SourceAvailability

_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="source-check")
_slots = asyncio.Semaphore(4)
TTL = 30
MIN_RETRY = 3


def output(row=None, media_id=None):
    return dict(media_id=row.media_id if row else media_id,
                status=row.status if row else "unknown",
                checked_at=row.checked_at.isoformat() + "Z" if row and row.checked_at else None,
                last_available_at=row.last_available_at.isoformat() + "Z" if row and row.last_available_at else None,
                reason=row.reason if row else None)


def probe(asset):
    from . import playback
    try:
        if playback.archive_asset(asset):
            # Mount validation is performed BEFORE trusting a missing path.
            path = playback.source(asset)
        else:
            paths = [Path(p) for p in (asset.proxy_path, asset.original_path) if p]
            path = next((p for p in paths if p.is_file()), None)
            if path is None:
                # Only classify local missing if an accessible parent exists.
                if paths and any(p.parent.is_dir() and os.access(p.parent, os.R_OK | os.X_OK) for p in paths):
                    return "missing", "The referenced source file could not be found."
                return "temporarily_unreachable", "Source storage is unavailable or cannot be verified."
        with path.open("rb") as f:
            if not f.read(1):
                return "temporarily_unreachable", "The source file is empty."
        return "available", None
    except HTTPException as exc:
        if exc.status_code == 404:
            return "missing", "The referenced source file could not be found."
        return "temporarily_unreachable", "Archive storage is temporarily unavailable."
    except (OSError, ValueError):
        return "temporarily_unreachable", "Source storage is unavailable or unreadable."


async def bounded_probe(asset):
    # Timed-out SMB threads retain their slot until they truly finish.
    try:
        await asyncio.wait_for(_slots.acquire(), timeout=.2)
    except asyncio.TimeoutError:
        return "temporarily_unreachable", "Storage checks are busy. Try again shortly."
    loop = asyncio.get_running_loop()
    snapshot = SimpleNamespace(proxy_path=asset.proxy_path, original_path=asset.original_path)
    future = loop.run_in_executor(_executor, probe, snapshot)
    future.add_done_callback(lambda _: _slots.release())
    try:
        return await asyncio.wait_for(asyncio.shield(future), timeout=4)
    except asyncio.TimeoutError:
        return "temporarily_unreachable", "Source storage did not respond in time."


async def check(db, asset, retry=False, fresh=False):
    row = (await db.execute(select(SourceAvailability).where(
        SourceAvailability.media_id == asset.id))).scalar_one_or_none()
    now = datetime.utcnow()
    if row and row.checked_at:
        age = (now - row.checked_at).total_seconds()
        if age < (MIN_RETRY if retry or fresh else TTL):
            return output(row)
    status, reason = await bounded_probe(asset)
    await db.execute(insert(SourceAvailability).values(
        media_id=asset.id, status="unknown", missing_count=0
    ).on_conflict_do_nothing(index_elements=["media_id"]))
    row = (await db.execute(select(SourceAvailability).where(
        SourceAvailability.media_id == asset.id).with_for_update()
        .execution_options(populate_existing=True))).scalar_one()
    now = datetime.utcnow()
    # Concurrent requests cannot turn one missing observation into confirmation.
    if row.checked_at and (now-row.checked_at).total_seconds() < MIN_RETRY:
        return output(row)
    if status == "missing":
        row.missing_count += 1
        if row.missing_count < 2:
            status = "temporarily_unreachable"
            reason = "Source not found on the first check. Retry shortly to confirm."
    else:
        row.missing_count = 0
    row.status, row.reason, row.checked_at = status, reason, now
    if status == "available":
        row.last_available_at = now
    await db.flush()
    return output(row)


async def require_sources(db, media_ids):
    """Fail before job creation; return all affected clip identities, not just one."""
    ids = list(dict.fromkeys(str(i) for i in media_ids if i))
    assets = (await db.execute(select(MediaAsset).where(MediaAsset.id.in_(ids)))).scalars().all()
    found = {a.id for a in assets}
    unavailable = [dict(media_id=i, filename=i, status="missing",
                        reason="Asset no longer exists in the library.") for i in ids if i not in found]
    deadline = time.monotonic() + 15
    for asset in assets:
        if time.monotonic() > deadline:
            state = dict(status="temporarily_unreachable", reason="Source validation time limit reached. Retry the export.")
        else:
            state = await check(db, asset, fresh=True)
        if state["status"] != "available":
            unavailable.append(dict(media_id=asset.id, filename=asset.filename,
                                    status=state["status"], reason=state["reason"]))
    if unavailable:
        # Caller must invoke before any export/job mutations, so only checks persist.
        await db.commit()
        raise HTTPException(409, dict(code="sources_unavailable",
            message="Export cannot start because one or more source files are unavailable. Your cut and selections are unchanged.",
            assets=unavailable))
