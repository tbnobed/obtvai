"""Keep Curator SendToOBTV import status in step with its ingest job.

An import used to stop at "queued" once its ingest job was handed off, even
after the job finished. The status now follows the job: success → completed,
error/cancelled → failed, pending/running → queued (an auto-retried job goes
back to queued). Only rows in those three states that have an ingest job are
touched; "failed" rows from path/publish errors (no "Ingest job failed"
marker) are left alone so their own repair paths still see them.
"""
from __future__ import annotations

import asyncio
import logging

from sqlalchemy import text

logger = logging.getLogger(__name__)

INTERVAL_SECONDS = 60
FAILED_MARKER = "Ingest job failed"

_TARGET = """CASE j.status WHEN 'success' THEN 'completed'
                           WHEN 'error' THEN 'failed' WHEN 'cancelled' THEN 'failed'
                           ELSE 'queued' END"""

SYNC_UPDATE = f"""
UPDATE curator_inbox_imports i
SET status = {_TARGET},
    last_error = CASE WHEN j.status IN ('error', 'cancelled')
                      THEN '{FAILED_MARKER}: ' || left(coalesce(j.error_message, j.status), 500)
                      ELSE NULL END,
    updated_at = (now() AT TIME ZONE 'utc')
FROM processing_jobs j
WHERE j.id = i.job_id
  AND (i.status IN ('queued', 'completed')
       OR (i.status = 'failed' AND i.last_error LIKE '{FAILED_MARKER}%'))
  AND i.status <> {_TARGET}
"""

# One-time catch-up, as a single statement: applies the update and reports
# how many rows it set to each status and how many queued rows it left.
ONE_TIME_SQL = f"""
WITH u AS ({SYNC_UPDATE} RETURNING i.asset_id, i.status)
SELECT (SELECT count(*) FROM u WHERE status = 'completed') AS set_completed,
       (SELECT count(*) FROM u WHERE status = 'failed') AS set_failed,
       (SELECT count(*) FROM u WHERE status = 'queued')
         + (SELECT count(*) FROM curator_inbox_imports c
            WHERE c.status = 'queued' AND c.asset_id NOT IN (SELECT asset_id FROM u)) AS left_queued
"""


async def sync_once(db) -> int:
    res = await db.execute(text(SYNC_UPDATE))
    await db.commit()
    return res.rowcount or 0


async def loop() -> None:
    from .database import AsyncSessionLocal
    while True:
        try:
            async with AsyncSessionLocal() as db:
                n = await sync_once(db)
                if n:
                    logger.info("Curator imports: %d status(es) updated from their ingest jobs", n)
        except Exception:  # noqa: BLE001 — never let the loop die
            logger.exception("Curator import status sync failed")
        await asyncio.sleep(INTERVAL_SECONDS)
