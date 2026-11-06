"""Bounded batch scene previews for timed transcript results.

Never extract video frames during search or fall back to an unrelated poster.
"""
import json
import os
from sqlalchemy import text
from .config import settings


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
    for index, thumbnail in rows:
        if results[index].thumbnail_url is None and not is_unusable(thumbnail) and not is_test_pattern(thumbnail):
            results[index].thumbnail_url = thumbnail
