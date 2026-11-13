"""Editor review of paused dubbing, with optimistic revisions and safe previews."""
import hashlib
from datetime import datetime
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
import redis.asyncio as redis
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from ..auth import current_user
from ..config import settings
from ..database import get_db
from ..models import ProcessingJob
from ..worker_client import enqueue_job

router = APIRouter(prefix="/media", tags=["media"], dependencies=[Depends(current_user)])


class Action(BaseModel):
    job_id: str
    revision: int = Field(ge=1)


class Draft(Action):
    text: str = Field(min_length=1, max_length=600)
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(ge=0, allow_inf_nan=False)


class Resume(BaseModel):
    job_id: str


def delivery_key(job_id, key, revision):
    if len(key) != 32 or any(c not in "0123456789abcdef" for c in key):
        raise HTTPException(404, "Passage not found")
    return f"dub:preview:{hashlib.sha256(job_id.encode()).hexdigest()[:32]}:{key}:{int(revision)}"


async def read_audio(job_id, key, revision):
    cache_key = delivery_key(job_id, key, revision)
    try:
        async with redis.Redis.from_url(settings.redis_url) as client:
            return await client.get(cache_key)
    except redis.RedisError:
        raise HTTPException(503, "Preview delivery is temporarily unavailable; retry")


def output(job, language):
    passages = []
    for r in ((job.params or {}).get("dub_reviews") or {}).values() if job else []:
        p = {k: r.get(k) for k in (
            "key", "state", "source_text", "original_text", "text", "start", "end",
            "min_start", "max_end", "revision", "error", "preview_duration")}
        if preview_stale(r):
            p.update(state="preview_error", error="Preview worker stopped responding; generate it again")
        p["preview_url"] = (
            f"/api/media/{job.media_id}/dub/review/{r['key']}/audio"
            f"?job_id={job.id}&revision={r['revision']}"
            if r["state"] in ("preview_ready", "approved") and r.get("preview_revision") == r["revision"] else None)
        passages.append(p)
    return {"job_id": job.id if job else None, "status": job.status if job else "none",
            "language": language, "passages": passages,
            "can_resume": bool(job and job.status == "needs_review" and passages
                               and all(p["state"] == "approved" for p in passages))}


async def get_job(db, media_id, job_id, lock=True):
    query = select(ProcessingJob).where(ProcessingJob.id == job_id,
        ProcessingJob.media_id == media_id, ProcessingJob.job_type == "dub")
    job = (await db.execute(query.with_for_update() if lock else query)).scalar_one_or_none()
    if not job:
        raise HTTPException(404, "Dubbing job not found")
    return job


def passage(job, key, revision):
    if job.status != "needs_review":
        raise HTTPException(409, "This job is not paused for passage review")
    params = dict(job.params or {})
    records = dict(params.get("dub_reviews") or {})
    record = dict(records.get(key) or {})
    if not record:
        raise HTTPException(404, "Passage not found")
    if record.get("restart_required"):
        raise HTTPException(409, record["error"])
    if record["revision"] != revision:
        raise HTTPException(409, "The passage changed. Reload before continuing")
    return params, records, record


def preview_stale(record):
    if record.get("state") not in ("preview_pending", "preview_running"):
        return False
    try:
        return (datetime.utcnow() - datetime.fromisoformat(record["preview_queued_at"])).total_seconds() > 600
    except (KeyError, ValueError):
        return True


def assign(job, params, records, record):
    job.params = {**params, "dub_reviews": {**records, record["key"]: record}}


async def validate_source(db, job, record):
    current = (await db.execute(text(
        "SELECT string_agg(text, ' ' ORDER BY start_time,end_time), "
        "string_agg(translations ->> :lang, ' ' ORDER BY start_time,end_time) "
        "FROM transcript_segments WHERE media_id=:mid AND start_time>=:start AND end_time<=:end "
        "AND speaker IS NOT DISTINCT FROM :speaker"
    ), {"mid": job.media_id, "lang": job.params["target_language"],
        "start": record["source_start"], "end": record["source_end"],
        "speaker": record.get("source_speaker")})).first()
    if not current or tuple(current) != (record["source_text"], record["source_translation"]):
        raise HTTPException(409, "The transcript changed. Cancel this dubbing job and start a new one")


@router.get("/{id}/dub/review")
async def get_review(id: str, language: str, db: AsyncSession = Depends(get_db)):
    job = (await db.execute(select(ProcessingJob).where(
        ProcessingJob.media_id == id, ProcessingJob.job_type == "dub",
        ProcessingJob.params["target_language"].astext == language.lower()
    ).order_by(ProcessingJob.created_at.desc()).limit(1))).scalar_one_or_none()
    return output(job, language.lower())


@router.patch("/{id}/dub/review/{key}")
async def save_draft(id: str, key: str, body: Draft, db: AsyncSession = Depends(get_db)):
    job = await get_job(db, id, body.job_id)
    params, records, record = passage(job, key, body.revision)
    await validate_source(db, job, record)
    if not body.text.strip():
        raise HTTPException(422, "Dialogue cannot be empty")
    if not (record["min_start"] <= body.start < body.end <= record["max_end"]):
        raise HTTPException(422, "Timing must stay within the available non-overlapping window")
    record.update(text=body.text.strip(), start=body.start, end=body.end,
                  revision=body.revision + 1, state="blocked", preview_revision=None,
                  preview_token=None, preview_duration=None, error=None, approved_by=None)
    assign(job, params, records, record)
    await db.commit()
    return output(job, params["target_language"])


@router.post("/{id}/dub/review/{key}/preview")
async def create_preview(id: str, key: str, body: Action, db: AsyncSession = Depends(get_db)):
    job = await get_job(db, id, body.job_id)
    params, records, record = passage(job, key, body.revision)
    await validate_source(db, job, record)
    if record["state"] in ("preview_pending", "preview_running") and not preview_stale(record):
        raise HTTPException(409, "This preview is already being generated")
    token = str(uuid4())
    record.update(state="preview_pending", preview_token=token,
                  preview_revision=None, error=None, approved_by=None,
                  preview_queued_at=datetime.utcnow().isoformat())
    assign(job, params, records, record)
    await db.commit()
    try:
        await enqueue_job("dub_preview", id, job.id,
                          {"key": key, "revision": body.revision, "token": token})
    except Exception:
        # Another editor may have changed the draft while publication failed.
        db.expire_all()
        job = await get_job(db, id, body.job_id)
        p = dict(job.params or {}); rs = dict(p.get("dub_reviews") or {}); r = dict(rs[key])
        if r.get("preview_token") == token:
            r.update(state="preview_error", error="Could not queue preview; retry", preview_token=None)
            assign(job, p, rs, r)
            await db.commit()
        raise HTTPException(503, "Could not queue preview; retry")
    return output(job, params["target_language"])


@router.get("/{id}/dub/review/{key}/audio")
async def audio(id: str, key: str, job_id: str, revision: int, db: AsyncSession = Depends(get_db)):
    job = await get_job(db, id, job_id, lock=False)
    record = ((job.params or {}).get("dub_reviews") or {}).get(key) or {}
    if (record.get("revision") != revision or record.get("preview_revision") != revision
            or record.get("state") not in ("preview_ready", "approved")):
        raise HTTPException(409, "The audio is not the current preview")
    payload = await read_audio(job.id, key, revision)
    if payload is not None:
        return Response(payload, media_type="audio/wav", headers={"Cache-Control": "private, no-store"})
    raise HTTPException(404, "Preview audio expired or is unavailable; generate it again")


@router.post("/{id}/dub/review/{key}/approve")
async def approve(id: str, key: str, body: Action, db: AsyncSession = Depends(get_db),
                  user=Depends(current_user)):
    job = await get_job(db, id, body.job_id)
    params, records, record = passage(job, key, body.revision)
    await validate_source(db, job, record)
    if record["state"] != "preview_ready" or record.get("preview_revision") != body.revision:
        raise HTTPException(409, "Generate and listen to the current draft before approving")
    payload = await read_audio(job.id, key, body.revision)
    if payload is None:
        raise HTTPException(409, "Preview audio is unavailable; generate it again")
    if hashlib.sha256(payload).hexdigest() != record.get("preview_sha256"):
        raise HTTPException(409, "Preview audio changed; generate and review it again")
    record.update(state="approved", approved_by=user.id, approved_at=datetime.utcnow().isoformat())
    assign(job, params, records, record)
    await db.commit()
    return output(job, params["target_language"])


@router.post("/{id}/dub/review/resume")
async def resume(id: str, body: Resume, db: AsyncSession = Depends(get_db)):
    job = await get_job(db, id, body.job_id)
    params = job.params or {}
    if not output(job, params.get("target_language", ""))["can_resume"]:
        raise HTTPException(409, "Approve every blocked passage before resuming")
    for record in params["dub_reviews"].values():
        await validate_source(db, job, record)
    # Durable approved WAVs live on the GPU/shared artifacts mount. The worker
    # revalidates those exact files; expiring a temporary delivery copy must not
    # invalidate a human's approval or require shared writable Dell/GPU storage.
    job.status = "pending"
    job.error_message = None
    job.finished_at = None
    await db.commit()
    try:
        await enqueue_job("dub", id, job.id, {k: params[k] for k in
                          ("target_language", "use_cloned_voices", "lip_sync") if k in params})
    except Exception:
        db.expire_all()
        job = await get_job(db, id, body.job_id)
        if job.status == "pending":
            job.status = "needs_review"
            job.error_message = "Could not queue resume; retry"
            await db.commit()
        raise HTTPException(503, "Could not queue resume; retry")
    return output(job, params["target_language"])
