"""Explicit source speech settings, separate from transcript translation."""
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, field_validator
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from ..auth import current_user
from ..database import get_db
from ..models import MediaAsset, ProcessingJob, User
from ..schemas import MediaAssetOut

router = APIRouter(prefix="/media", tags=["media"])
SUPPORTED = set(("en zh de es ru ko fr ja pt tr pl ca nl ar sv it id hi fi vi he uk el ms cs ro da hu ta no th ur "
                 "hr bg lt la mi ml cy sk te fa lv bn sr az sl kn et mk br eu is hy ne mn bs kk sq sw gl mr pa si "
                 "km sn yo so af oc ka be tg sd gu am yi lo uz fo ht ps tk nn mt sa lb my bo tl mg as tt haw ln ha "
                 "ba jw su yue").split())


class SourceLanguageIn(BaseModel):
    language: str | None = None
    reprocess: bool = False

    @field_validator("language")
    @classmethod
    def valid_language(cls, value):
        if value is None:
            return None
        value = value.strip().lower()
        if value not in SUPPORTED:
            raise ValueError("Unsupported source speech language")
        return value


@router.put("/{id}/source-language", response_model=MediaAssetOut)
async def set_source_language(id: str, body: SourceLanguageIn,
                              db: AsyncSession = Depends(get_db),
                              user: User = Depends(current_user)):
    if user.role == "viewer":
        raise HTTPException(403, "Viewer accounts cannot change source speech settings")
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext('obtv_run_stage:' || :key))"),
                     {"key": f"{id}:transcribe"})
    asset = (await db.execute(select(MediaAsset).where(MediaAsset.id == id).with_for_update())).scalar_one_or_none()
    if asset is None:
        raise HTTPException(404, "Media not found")
    active = (await db.execute(select(ProcessingJob.id).where(
        ProcessingJob.media_id == id, ProcessingJob.job_type.in_(("transcribe", "index", "analyze")),
        ProcessingJob.status.in_(("pending", "running"))).limit(1))).scalar_one_or_none()
    if active:
        raise HTTPException(409, "Transcript analysis is already pending or running; wait before changing its source language")
    asset.source_language_override = body.language
    asset.updated_at = datetime.utcnow()
    job = None
    if body.reprocess:
        job = ProcessingJob(media_id=id, job_type="transcribe", status="pending",
                            logs=["Source speech setting saved; re-transcription requested"])
        db.add(job)
    await db.commit()
    if job:
        await db.refresh(job)
        from ..worker_client import enqueue_job
        try:
            await enqueue_job("transcribe", id, job.id, interactive=True)
        except Exception as error:
            job.status = "error"
            job.error_message = "Failed to enqueue source-language repair"
            await db.commit()
            raise HTTPException(502, "Language was saved, but transcription could not be queued. Retry from Pipeline Jobs.") from error
    await db.refresh(asset)
    return asset
