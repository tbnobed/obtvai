"""Read-only database observations. Never reconcile, dispatch or probe models."""
import os
from datetime import datetime, timezone

from sqlalchemy import func, select

from .catalog_models import CatalogAsset, CatalogCheckpoint, CatalogRun
from .catalog_service import PIPELINE_JOB_TYPES
from .models import MediaAsset, ProcessingJob


def stamp(value):
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc).isoformat() if value.tzinfo is None else value.isoformat()


def runner_health(runner, now):
    if runner is None:
        return False, "not_registered"
    interval = runner.cursor.get("interval_seconds", 60)
    age = (now - runner.updated_at).total_seconds()
    fresh = 0 <= age < max(300, 3 * interval)
    if not fresh:
        return False, "stale"
    return True, "paused" if runner.cursor.get("paused") else runner.cursor.get("state", "unknown")


async def overview(db):
    now = datetime.utcnow()
    runner = await db.get(CatalogCheckpoint, "runner")
    fresh, runner_state = runner_health(runner, now)
    counts = dict((await db.execute(select(CatalogAsset.status, func.count())
                                   .group_by(CatalogAsset.status))).all())
    # Use EXISTS rather than joining, so duplicate source records never inflate
    # the media/job totals or duplicate active stage rows.
    tracked_media = select(CatalogAsset.asset_id).where(
        CatalogAsset.media_id == MediaAsset.id).exists()
    media_counts = dict((await db.execute(
        select(MediaAsset.status, func.count()).where(tracked_media)
        .group_by(MediaAsset.status))).all())
    tracked_job = select(CatalogAsset.asset_id).where(
        CatalogAsset.media_id == ProcessingJob.media_id).exists()
    job_filter = (
        tracked_job, ProcessingJob.job_type.in_(PIPELINE_JOB_TYPES),
        ProcessingJob.status.in_(("pending", "running")),
    )
    task_counts = dict((await db.execute(
        select(ProcessingJob.status, func.count()).where(*job_filter)
        .group_by(ProcessingJob.status))).all())
    asset_id = select(func.min(CatalogAsset.asset_id)).where(
        CatalogAsset.media_id == ProcessingJob.media_id).correlate(ProcessingJob).scalar_subquery()
    jobs = (await db.execute(select(ProcessingJob, MediaAsset.filename, asset_id)
                            .join(MediaAsset, MediaAsset.id == ProcessingJob.media_id)
                            .where(*job_filter)
                            .order_by(ProcessingJob.status.desc(), ProcessingJob.created_at)
                            .limit(20))).all()
    runs = (await db.execute(select(CatalogRun).order_by(
        CatalogRun.started_at.desc()).limit(8))).scalars().all()
    # Do not guess an archive denominator from discovered rows. The API process
    # might not have the catalog service's audited manifest mounted.
    scope = {"configured": False, "total": None,
             "description": "Counts cover tracked catalog records, not the entire Curator archive. The runner's scope is unchanged."}
    if os.getenv("CURATOR_CATALOG_SCOPE_CSV"):
        try:
            from .catalog_scope import scoped_ids
            ids = scoped_ids()
            scope = {"configured": True, "total": len(ids),
                     "description": "Audited 2026 original-air-date manifest; oldest-first admission. Counts below include all tracked catalog records, not just this manifest."}
        except (OSError, ValueError, KeyError):
            scope = {"configured": True, "total": None,
                     "description": "The configured scope manifest could not be verified by this API. No archive-wide completion percentage is available."}
    return {
        "observed_at": stamp(now), "runner_state": runner_state,
        "heartbeat_fresh": fresh, "heartbeat_at": stamp(runner.updated_at) if runner else None,
        "paused": bool(runner and runner.cursor.get("paused")),
        "error": runner.last_error if runner else None,
        "max_inflight": runner.cursor.get("max_inflight") if runner else None,
        "counts": counts, "media_counts": media_counts, "task_counts": task_counts,
        "scope": scope,
        "tasks": [{"job_id": job.id, "asset_id": source_id, "media_id": job.media_id,
                   "filename": filename, "job_type": job.job_type, "status": job.status,
                   "progress": job.progress, "started_at": stamp(job.started_at),
                   "error": job.error_message} for job, filename, source_id in jobs],
        "runs": [{"id": run.id, "started_at": stamp(run.started_at),
                  "finished_at": stamp(run.finished_at), "dry_run": bool(run.options.get("dry_run")),
                  "stats": run.stats or {}, "error": run.error} for run in runs],
    }
