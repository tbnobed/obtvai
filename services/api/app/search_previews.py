"""Bounded batch scene previews for timed transcript results.

Never extract video frames during search or fall back to an unrelated poster.
"""
import json
import os
import asyncio
import logging
import threading
import time
from collections import OrderedDict
from fastapi import HTTPException
from sqlalchemy import text
from .config import settings
from .search_runtime import thumbnail_executor

_cache = OrderedDict()
_cache_lock = threading.Lock()


async def attach_citation_previews(db, citations):
    """Reuse bounded scene lookup for new answers and historical citations.

    Preview failure must never roll back an answer or substitute a poster.
    """
    from types import SimpleNamespace
    from .routers.search import _is_black_thumbnail
    rows = []
    targets = []
    for citation in citations or []:
        citation.thumbnail_url = None
        if citation.end_time > citation.start_time >= 0 and len(rows) < 256:
            targets.append(citation)
            rows.append(SimpleNamespace(
                media_id=citation.media_id, start_time=citation.start_time,
                end_time=citation.end_time, match_type="transcript", thumbnail_url=None))
    if not rows:
        return
    try:
        async with db.begin_nested():
            await asyncio.wait_for(attach_moment_previews(db, rows, _is_black_thumbnail), timeout=3)
        for citation, row in zip(targets, rows):
            citation.thumbnail_url = row.thumbnail_url
    except Exception:
        logging.getLogger(__name__).warning("Citation previews unavailable; answer preserved")


async def unusable_previews(thumbnails, is_unusable):
    """Bound SMB reads per request and retain capacity after thread timeouts.

    Unchecked or unreadable files are unavailable, never unrelated posters.
    """
    names = list(dict.fromkeys(name for name in thumbnails if name))[:256]
    started = time.monotonic()

    def check():
        checked = {}
        for name in names:
            if time.monotonic() - started > 1.5:
                break
            key = (settings.thumbnails_dir, name)
            with _cache_lock:
                cached = _cache.get(key)
            if cached and time.monotonic() - cached[0] < 300:
                checked[name] = cached[1]
                continue
            path = os.path.join(settings.thumbnails_dir, os.path.basename(name))
            bad = not os.path.isfile(path) or is_unusable(name) or is_test_pattern(name)
            checked[name] = bad
            with _cache_lock:
                _cache[key] = (time.monotonic(), bad)
                _cache.move_to_end(key)
                while len(_cache) > 2048:
                    _cache.popitem(last=False)
        return checked

    try:
        checked = await thumbnail_executor.run(check, timeout=2)
    except (asyncio.TimeoutError, HTTPException, OSError):
        logging.getLogger("obtv.search").warning(
            "search_preview_checks unavailable candidates=%d elapsed_ms=%.1f",
            len(names), (time.monotonic() - started) * 1000)
        checked = {}
    logging.getLogger("obtv.search").info(
        "search_preview_checks candidates=%d checked=%d elapsed_ms=%.1f",
        len(names), len(checked), (time.monotonic() - started) * 1000)
    return {name for name in thumbnails if not name or checked.get(name, True)}


def is_test_pattern(thumbnail):
    """Reject legacy broadcast color bars, not normal colorful footage."""
    try:
        import numpy as np
        from PIL import Image
        path = os.path.join(settings.thumbnails_dir, os.path.basename(thumbnail))
        with Image.open(path) as image:
            top = np.asarray(image.convert("RGB").resize((64, 64)), dtype=float)[:32]
        columns = top.mean(axis=0)
        return bool(top.std(axis=0).mean() < 4
                    and columns.std(axis=0).mean() > 35
                    and len(np.unique(np.round(columns / 24), axis=0)) <= 12)
    except (OSError, ValueError):
        return False


async def attach_moment_previews(db, results, is_unusable):
    moments = []
    for i, result in enumerate(results):
        if result.match_type in ("transcript", "transcript_related"):
            moments.append(dict(idx=i, media_id=result.media_id,
                                start_time=result.start_time, end_time=result.end_time))
            result.thumbnail_url = None
    if not moments:
        return
    rows = (await db.execute(text("""
        WITH moments AS (
          SELECT * FROM jsonb_to_recordset(CAST(:moments AS jsonb))
          AS m(idx integer, media_id text, start_time double precision, end_time double precision)
        )
        SELECT m.idx, s.thumbnail_url
        FROM moments m
        JOIN LATERAL (
          SELECT thumbnail_url FROM scenes
          WHERE media_id=m.media_id AND thumbnail_url IS NOT NULL
            AND start_time <= m.end_time AND end_time >= m.start_time
          ORDER BY abs(start_time-m.start_time), id
          LIMIT 3
        ) s ON true
        ORDER BY m.idx
    """).bindparams(moments=json.dumps(moments)))).all()
    bad = await unusable_previews([thumbnail for _, thumbnail in rows], is_unusable)
    for index, thumbnail in rows:
        if results[index].thumbnail_url is None and thumbnail not in bad:
            results[index].thumbnail_url = thumbnail
