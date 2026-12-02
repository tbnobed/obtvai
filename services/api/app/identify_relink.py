"""Identify-only runs (People → Maintenance).

A run re-links voices and faces from lip-sync results on the people already
attached to each asset in its scope. The worker task
(tasks.identify.relink_people) does the per-asset work; this module creates
runs, feeds a few assets at a time to the worker queue at low priority, and
builds the run report. Nothing here creates, deletes, renames, unnames or
merges people.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timedelta

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from .models import IdentifyRelinkItem, IdentifyRelinkRun, Person

logger = logging.getLogger(__name__)

IN_FLIGHT = 4                       # assets on the worker queue at once (keeps pause prompt)
REQUEUE_AFTER = timedelta(minutes=20)
MAX_ATTEMPTS = 3
TICK_SECONDS = 5
TASK_NAME = "tasks.identify.relink_people"
TASK_QUEUE = "llm"


class ScopeError(ValueError):
    pass


async def resolve_scope(db: AsyncSession, kind: str, media_ids: list[str] | None,
                        person_id: str | None) -> tuple[list[str], dict]:
    if kind == "assets":
        ids = list(dict.fromkeys(m.strip() for m in (media_ids or []) if m and m.strip()))
        if not ids:
            raise ScopeError("List at least one asset ID")
        found = set((await db.execute(text(
            "SELECT id FROM media_assets WHERE id = ANY(:ids)"), {"ids": ids})).scalars().all())
        missing = [m for m in ids if m not in found]
        if missing:
            raise ScopeError(f"Unknown asset IDs: {', '.join(missing[:10])}")
        return ids, {"media_ids": ids}
    if kind == "person":
        p = await db.get(Person, person_id) if person_id else None
        if p is None:
            raise ScopeError("Person not found")
        ids = list((await db.execute(text("""
            SELECT a.media_id FROM person_appearances a JOIN media_assets m ON m.id = a.media_id
            WHERE a.person_id = :pid GROUP BY a.media_id ORDER BY min(m.created_at), a.media_id
        """), {"pid": p.id})).scalars().all())
        if not ids:
            raise ScopeError(f"{p.display_name} is not in any asset")
        return ids, {"person_id": p.id, "person_name": p.display_name}
    if kind == "library":
        ids = list((await db.execute(text("""
            SELECT a.media_id FROM person_appearances a JOIN media_assets m ON m.id = a.media_id
            GROUP BY a.media_id ORDER BY min(m.created_at), a.media_id
        """))).scalars().all())
        if not ids:
            raise ScopeError("No assets have people attached")
        return ids, {}
    raise ScopeError("Scope must be assets, person or library")


async def create_run(db: AsyncSession, kind: str, media_ids, person_id, actor_name: str | None) -> IdentifyRelinkRun:
    active = (await db.execute(select(IdentifyRelinkRun.id).where(
        IdentifyRelinkRun.status.in_(("running", "paused"))))).scalars().first()
    if active:
        raise ScopeError("Another identify-only run is not finished. Resume it or wait for it to complete.")
    ids, scope = await resolve_scope(db, kind, media_ids, person_id)
    run = IdentifyRelinkRun(id=str(uuid.uuid4()), scope_kind=kind, scope=scope, status="running",
                            total=len(ids), created_by=actor_name, created_at=datetime.utcnow())
    db.add(run)
    await db.flush()
    db.add_all([IdentifyRelinkItem(id=str(uuid.uuid4()), run_id=run.id, media_id=m, position=i)
                for i, m in enumerate(ids)])
    return run


async def counts(db: AsyncSession, run_id: str) -> dict:
    rows = (await db.execute(select(IdentifyRelinkItem.status, func.count()).where(
        IdentifyRelinkItem.run_id == run_id).group_by(IdentifyRelinkItem.status))).all()
    c = {s: int(n) for s, n in rows}
    return {k: c.get(k, 0) for k in ("pending", "queued", "done", "skipped", "error")}


async def report(db: AsyncSession, run: IdentifyRelinkRun, *, item_limit: int = 300) -> dict:
    """Totals across finished assets plus people now left with no clips.
    The no-clips list is computed now, so it reflects the current library."""
    items = (await db.execute(select(IdentifyRelinkItem).where(
        IdentifyRelinkItem.run_id == run.id).order_by(IdentifyRelinkItem.position))).scalars().all()
    totals = {k: 0 for k in ("changed_assets", "changed_rows", "linked", "made_off_camera", "detached_faces",
                             "folded_face_rows", "kept_confirmed", "conflicts", "speakers_without_person",
                             "ambiguous_speakers")}
    affected: set[str] = set()
    skipped_reasons: dict[str, int] = {}
    changed, errors = [], []
    for it in items:
        r = it.result or {}
        if it.status == "skipped":
            reason = r.get("reason") or "skipped"
            skipped_reasons[reason] = skipped_reasons.get(reason, 0) + 1
        elif it.status == "error":
            errors.append({"media_id": it.media_id, "error": it.error})
        if it.status != "done":
            continue
        for k in totals:
            if k == "changed_assets":
                continue
            v = r.get(k)
            totals[k] += v if isinstance(v, int) else len(v or [])
        if r.get("changed_rows"):
            totals["changed_assets"] += 1
            changed.append({"media_id": it.media_id, **{k: r.get(k) for k in (
                "linked", "made_off_camera", "detached_faces", "folded_face_rows", "conflicts", "kept_confirmed")}})
        affected.update(r.get("affected_people") or [])

    titles = {}
    media = {c["media_id"] for c in changed[:item_limit]} | {e["media_id"] for e in errors[:item_limit]}
    if media:
        titles = dict((await db.execute(text(
            "SELECT id, filename FROM media_assets WHERE id = ANY(:ids)"),
            {"ids": list(media)})).all())
    names: dict[str, str] = {}
    people_without_clips = []
    if affected:
        rows = (await db.execute(text("""
            SELECT p.id, p.display_name, p.name_source, coalesce(p.status, 'active'), coalesce(p.anchor, FALSE),
                   (SELECT count(*) FROM person_appearances a WHERE a.person_id = p.id)
            FROM people p WHERE p.id = ANY(:ids)
        """), {"ids": list(affected)})).all()
        for pid, name, src, status, anchor, n in rows:
            names[pid] = name
            if int(n) == 0:
                people_without_clips.append({"id": pid, "display_name": name, "name_source": src,
                                             "status": status, "anchor": bool(anchor)})
        people_without_clips.sort(key=lambda p: (p["name_source"] is None, p["display_name"]))

    def named(entries):
        return [{**e, "person_name": names.get(e.get("person_id"))} for e in (entries or [])]

    for c in changed:
        c["title"] = titles.get(c["media_id"])
        for k in ("linked", "made_off_camera", "detached_faces", "folded_face_rows", "conflicts", "kept_confirmed"):
            c[k] = named(c[k])
    for e in errors:
        e["title"] = titles.get(e["media_id"])
    return {
        "totals": totals,
        "skipped": skipped_reasons,
        "people_without_clips": people_without_clips,
        "changed_assets": changed[:item_limit],
        "changed_assets_truncated": max(0, len(changed) - item_limit),
        "errors": errors[:item_limit],
    }


async def _publish(run_id: str, item_id: str, media_id: str) -> None:
    from .worker_client import BACKFILL_PRIORITY, _publish as publish
    await publish(TASK_QUEUE, TASK_NAME, {"run_id": run_id, "item_id": item_id, "media_id": media_id},
                  str(uuid.uuid4()), priority=BACKFILL_PRIORITY)


async def tick(db: AsyncSession) -> None:
    run = (await db.execute(select(IdentifyRelinkRun).where(IdentifyRelinkRun.status == "running")
                            .order_by(IdentifyRelinkRun.created_at).limit(1))).scalars().first()
    if run is None:
        return
    now = datetime.utcnow()
    # Items whose worker never reported back (worker restart, lost message).
    # The per-asset work is idempotent, so sending it again is safe.
    stale = (await db.execute(select(IdentifyRelinkItem).where(
        IdentifyRelinkItem.run_id == run.id, IdentifyRelinkItem.status == "queued",
        IdentifyRelinkItem.queued_at < now - REQUEUE_AFTER))).scalars().all()
    resend = []
    for it in stale:
        if it.attempts >= MAX_ATTEMPTS:
            it.status, it.error, it.finished_at = "error", "No result from the worker after 3 attempts", now
        else:
            it.attempts += 1
            it.queued_at = now
            resend.append(it)
    in_flight = (await db.execute(select(func.count()).where(
        IdentifyRelinkItem.run_id == run.id, IdentifyRelinkItem.status == "queued"))).scalar() or 0
    new = []
    if in_flight < IN_FLIGHT:
        new = (await db.execute(select(IdentifyRelinkItem).where(
            IdentifyRelinkItem.run_id == run.id, IdentifyRelinkItem.status == "pending")
            .order_by(IdentifyRelinkItem.position).limit(IN_FLIGHT - in_flight))).scalars().all()
        for it in new:
            it.status, it.attempts, it.queued_at = "queued", it.attempts + 1, now
    if not new and not in_flight and not resend:
        left = (await db.execute(select(func.count()).where(
            IdentifyRelinkItem.run_id == run.id,
            IdentifyRelinkItem.status.in_(("pending", "queued"))))).scalar() or 0
        if not left:
            run.status, run.finished_at = "completed", now
            from .people_maintenance import _audit
            c = await counts(db, run.id)
            _audit(db, run.created_by, f"/people/maintenance/identify-runs/{run.id}", {
                "action": "identify-only run completed", "scope": run.scope_kind, **(run.scope or {}),
                "assets": run.total, **c,
            })
    sends = [(it.id, it.media_id) for it in [*resend, *new]]
    await db.commit()
    for item_id, media_id in sends:
        try:
            await _publish(run.id, item_id, media_id)
        except Exception:  # noqa: BLE001 — stays queued; re-sent after REQUEUE_AFTER
            logger.exception("identify-only run %s: publish failed for %s", run.id, media_id)


async def loop() -> None:
    from .database import AsyncSessionLocal
    while True:
        try:
            async with AsyncSessionLocal() as db:
                await tick(db)
        except Exception:  # noqa: BLE001 — never let the loop die
            logger.exception("identify-only run loop error")
        await asyncio.sleep(TICK_SECONDS)


async def set_paused(db: AsyncSession, run: IdentifyRelinkRun, paused: bool) -> None:
    if paused:
        if run.status != "running":
            raise ScopeError(f"Run is {run.status}")
        run.status, run.paused_at = "paused", datetime.utcnow()
    else:
        if run.status != "paused":
            raise ScopeError(f"Run is {run.status}")
        other = (await db.execute(select(IdentifyRelinkRun.id).where(
            IdentifyRelinkRun.status == "running", IdentifyRelinkRun.id != run.id))).scalars().first()
        if other:
            raise ScopeError("Another identify-only run is running")
        run.status, run.paused_at = "running", None
