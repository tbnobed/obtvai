import csv
import io
import os
import secrets
import uuid
from datetime import datetime, timedelta
from typing import Optional, Literal
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, UploadFile, File, Form
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, desc, delete, text
from ..database import get_db
from ..auth import current_user
from ..models import (
    MediaAsset, Scene, TranscriptSegment, FaceCluster, ProcessingJob, Person,
    PersonAppearance, CuratorInboxImport,
)
from ..schemas import (
    MediaAssetOut, MediaListResponse, MediaIngestInput, MediaLinkImportInput,
    LibraryStats, SceneOut, TranscriptSegmentOut, FaceClusterOut, FaceAppearance,
    ProcessingJobOut, TranslateRequest, DubRequest, TranscriptSegmentUpdate,
    SocialCutsRequestIn, RenderJobOut,
    ClipExportResult, TightenInput, TightenCut, TightenResult,
    RoughCutInput, ReelJobOut, ResumeStalledOut, RunStageIn,
    MarkerOut, MarkerInput,
    MediaMoveInput, MediaMoveResult,
    AssetPersonOut, SpeakingMomentOut, OnCameraRangeOut,
    HighlightRenderIn,
    CuratorLinkInput, CuratorLinkResult,
    CuratorManifestImportIn, CuratorManifestImportOut,
    CuratorManifestImportItemOut,
    MediaReportInput, MediaReportStatusOut,
)
from ..models import ClipList, Clip, ReelJob
from ..config import settings
import redis.asyncio as aioredis

router = APIRouter(prefix="/media", tags=["media"])


@router.get("/source-availability")
async def source_statuses(ids: str = Query(..., max_length=12000), db: AsyncSession = Depends(get_db)):
    from ..models import SourceAvailability
    from ..source_availability import output
    media_ids = list(dict.fromkeys(i for i in ids.split(",") if i))
    if len(media_ids) > 200:
        raise HTTPException(422, "At most 200 source statuses per request")
    existing = set((await db.execute(select(MediaAsset.id).where(MediaAsset.id.in_(media_ids)))).scalars())
    rows = (await db.execute(select(SourceAvailability).where(SourceAvailability.media_id.in_(existing)))).scalars()
    by_id = {r.media_id: r for r in rows}
    return [output(by_id.get(i), i) for i in media_ids if i in existing]


@router.get("/{id}/availability")
async def source_status(id: str, db: AsyncSession = Depends(get_db)):
    from ..source_availability import check
    asset = (await db.execute(select(MediaAsset).where(MediaAsset.id == id))).scalar_one_or_none()
    if not asset:
        raise HTTPException(404, "Media not found")
    result = await check(db, asset, retry=True)
    await db.commit()
    return result


def _curator_metadata_datetime(payload: dict, name: str) -> datetime | None:
    field = payload.get(name)
    if not isinstance(field, dict):
        return None
    values = field.get("values")
    if not isinstance(values, list) or not values:
        return None
    value = values[0]
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


async def _refresh_curator_air_info(asset: MediaAsset, db: AsyncSession) -> None:
    """Best-effort refresh of the two air dates Curator currently exposes."""
    if not asset.curator_asset_id:
        return
    if (
        asset.editorial_role is not None and asset.curator_air_info_fetched_at
        and asset.curator_air_info_fetched_at > datetime.utcnow() - timedelta(hours=6)
    ):
        return
    client_id = os.environ.get("CURATOR_CLIENT_ID")
    client_secret = os.environ.get("CURATOR_CLIENT_SECRET")
    if not client_id or not client_secret:
        return
    import httpx
    # Keep this separate from CURATOR_GATEWAY_URL, which existing NLE export
    # code may configure as the gateway's /Proxies streaming endpoint.
    base = (os.environ.get("CURATOR_API_BASE_URL") or os.environ.get("CURATOR_API_URL")
            or "https://curator.tbn.tv/CuratorGateway").rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            token_response = await client.post(
                f"{base}/connect/token",
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "grant_type": "client_credentials",
                },
            )
            token_response.raise_for_status()
            token = token_response.json()["access_token"]
            asset_response = await client.get(
                f"{base}/api/v1/assets/{asset.curator_asset_id}",
                headers={"Authorization": f"Bearer {token}"},
            )
            asset_response.raise_for_status()
            payload = asset_response.json()
    except (httpx.HTTPError, KeyError, ValueError):
        return
    from ..asset_editorial_role import curator_role
    asset.editorial_role, asset.curator_confirmed_not_aired = curator_role(payload)
    asset.curator_original_air_date = _curator_metadata_datetime(
        payload, "TBN_OriginalAirDate"
    )
    asset.curator_last_air_date = _curator_metadata_datetime(
        payload, "TBN_LastAirDate"
    )
    asset.curator_air_info_fetched_at = datetime.utcnow()
    await db.commit()


def redis_client():
    return aioredis.from_url(settings.redis_url)


def _media_report_status(job: ProcessingJob) -> MediaReportStatusOut:
    """Expose report-job progress without exposing its stored CSV row data."""
    params = job.params if isinstance(job.params, dict) else {}
    media_ids = params.get("media_ids")
    rows = params.get("rows")
    failures = params.get("failures")
    published = params.get("published_report")
    if not isinstance(published, dict):
        published = {}
    total = len(media_ids) if isinstance(media_ids, list) else 0
    processed = len(rows) if isinstance(rows, list) else 0
    failed = len(failures) if isinstance(failures, list) else 0
    return MediaReportStatusOut(
        id=job.id,
        status=job.status,
        progress=float(job.progress or 0.0),
        total_assets=total,
        processed_assets=processed,
        failed_assets=failed,
        logs=[str(line) for line in (job.logs or [])],
        error_message=job.error_message,
        download_url=(
            f"/api/media/reports/{job.id}/download"
            if job.status == "success"
            else None
        ),
        publish_status=params.get("publish_status"),
        publish_error=params.get("publish_error"),
        published_report_id=(
            str(published["id"]) if published.get("id") is not None else None
        ),
        published_name=published.get("name"),
        published_clip_count=published.get("clip_count"),
        published_at=published.get("uploaded_at"),
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
    )


def _report_air_dates(row: dict) -> str:
    def label(kind: str, value) -> str | None:
        if not value:
            return None
        if isinstance(value, datetime):
            return f"{kind}: {value:%Y-%m-%d}"
        try:
            return f"{kind}: {datetime.fromisoformat(str(value).replace('Z', '+00:00')):%Y-%m-%d}"
        except ValueError:
            return f"{kind}: {value}"

    parts = []
    for value in (
        label("Original", row.get("curator_original_air_date")),
        label("Last", row.get("curator_last_air_date")),
    ):
        if value:
            parts.append(value)
    return " | ".join(parts)


def _render_media_report_csv(rows: list) -> str:
    headers = [
        "ClipID",
        "Air Dates",
        "Host",
        "Guests",
        "Short Synopsis",
        "Long Synopsis",
        "Any dates mentioned (timecode where)",
        "Any date sensitive material (timecode where)",
    ]
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=headers, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    for row in rows:
        if not isinstance(row, dict):
            continue
        writer.writerow({
            "ClipID": row.get("clip_id") or "",
            "Air Dates": _report_air_dates(row),
            "Host": row.get("host") or "",
            "Guests": row.get("guests") or "",
            "Short Synopsis": row.get("short_synopsis") or "",
            "Long Synopsis": row.get("long_synopsis") or "",
            "Any dates mentioned (timecode where)": row.get("date_mentions") or "",
            "Any date sensitive material (timecode where)": row.get("date_sensitive") or "",
        })
    return "\ufeff" + output.getvalue()


@router.post("/reports", response_model=MediaReportStatusOut, status_code=202)
async def create_media_report(body: MediaReportInput, db: AsyncSession = Depends(get_db)):
    """Queue one sequential LLM-backed report so a large selection stays observable."""
    media_ids = list(dict.fromkeys(media_id.strip() for media_id in body.media_ids if media_id.strip()))
    if not media_ids:
        raise HTTPException(status_code=400, detail="Select at least one media asset")

    assets = (
        await db.execute(select(MediaAsset.id).where(MediaAsset.id.in_(media_ids)))
    ).scalars().all()
    missing = sorted(set(media_ids) - set(assets))
    if missing:
        raise HTTPException(status_code=404, detail=f"Media not found: {', '.join(missing[:5])}")

    # A report shares one LLM worker and carries its CSV rows in a single job,
    # so serializing active runs avoids interleaved progress or GPU contention.
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext('obtv_media_report'))"))
    active = (
        await db.execute(
            select(ProcessingJob).where(
                ProcessingJob.media_id.is_(None),
                ProcessingJob.job_type == "media_report",
                ProcessingJob.status.in_(("pending", "running")),
            )
        )
    ).scalar_one_or_none()
    if active:
        raise HTTPException(
            status_code=409,
            detail="A Re-Air Report is already running. Wait for it to finish before starting another.",
        )

    job = ProcessingJob(
        media_id=None,
        job_type="media_report",
        status="pending",
        progress=0.0,
        logs=[f"Queued Re-Air Report for {len(media_ids)} asset{'s' if len(media_ids) != 1 else ''}"],
        params={
            "media_ids": media_ids,
            "rows": [],
            "failures": [],
            "publish_status": "pending",
            "publish_error": None,
            "published_report": None,
        },
    )
    db.add(job)
    await db.commit()
    await db.refresh(job)

    from ..worker_client import enqueue_job
    try:
        await enqueue_job("media_report", None, job.id)
    except Exception as exc:
        job.status = "error"
        job.error_message = f"enqueue failed: {exc}"
        await db.commit()
        raise HTTPException(status_code=502, detail="Failed to queue Re-Air Report") from exc
    return _media_report_status(job)


@router.get("/reports/{report_id}", response_model=MediaReportStatusOut)
async def get_media_report(report_id: str, db: AsyncSession = Depends(get_db)):
    job = (
        await db.execute(
            select(ProcessingJob).where(
                ProcessingJob.id == report_id,
                ProcessingJob.job_type == "media_report",
            )
        )
    ).scalar_one_or_none()
    if not job:
        raise HTTPException(status_code=404, detail="Re-Air Report not found")
    return _media_report_status(job)


@router.get("/reports/{report_id}/download")
async def download_media_report(report_id: str, db: AsyncSession = Depends(get_db)):
    job = (
        await db.execute(
            select(ProcessingJob).where(
                ProcessingJob.id == report_id,
                ProcessingJob.job_type == "media_report",
            )
        )
    ).scalar_one_or_none()
    if not job:
        raise HTTPException(status_code=404, detail="Re-Air Report not found")
    if job.status != "success":
        raise HTTPException(status_code=409, detail="Re-Air Report is not complete yet")

    params = job.params if isinstance(job.params, dict) else {}
    rows = params.get("rows") if isinstance(params.get("rows"), list) else []
    csv_content = params.get("csv_content")
    if not isinstance(csv_content, str):
        csv_content = _render_media_report_csv(rows)
    csv_name = params.get("csv_name")
    if not isinstance(csv_name, str) or not csv_name:
        stamp = (job.finished_at or job.created_at).strftime("%Y%m%d-%H%M%S")
        csv_name = f"reair-report-{stamp}.csv"
    return Response(
        content=csv_content.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{csv_name}"'},
    )


@router.get("/stats/summary", response_model=LibraryStats)
async def get_library_stats(db: AsyncSession = Depends(get_db)):
    total_q = await db.execute(select(func.count(MediaAsset.id)))
    total = total_q.scalar() or 0

    duration_q = await db.execute(select(func.sum(MediaAsset.duration_seconds)))
    total_duration = float(duration_q.scalar() or 0)

    # Duration of assets whose speech is actually searchable (they have
    # transcript segments) — the reconciled figure shown on the Dashboard
    # and Insights pages.
    speech_q = await db.execute(
        select(func.coalesce(func.sum(MediaAsset.duration_seconds), 0)).where(
            MediaAsset.id.in_(select(func.distinct(TranscriptSegment.media_id)))
        )
    )
    speech_indexed = float(speech_q.scalar() or 0)

    storage_q = await db.execute(select(func.sum(MediaAsset.file_size_bytes)))
    storage_bytes = int(storage_q.scalar() or 0)

    status_q = await db.execute(
        select(MediaAsset.status, func.count(MediaAsset.id)).group_by(MediaAsset.status)
    )
    status_counts = {row[0]: row[1] for row in status_q.all()}

    recent_q = await db.execute(
        select(MediaAsset).order_by(desc(MediaAsset.created_at)).limit(10)
    )
    recent = recent_q.scalars().all()

    return LibraryStats(
        total_assets=total,
        total_duration_seconds=total_duration,
        speech_indexed_seconds=speech_indexed,
        status_counts=status_counts,
        storage_bytes=storage_bytes,
        recent_activity=[MediaAssetOut.model_validate(a) for a in recent],
    )


@router.post("/move", response_model=MediaMoveResult)
async def move_media(payload: MediaMoveInput, db: AsyncSession = Depends(get_db)):
    from ..models import MediaFolder
    from sqlalchemy import update as sa_update

    if payload.folder_id:
        f = await db.execute(select(MediaFolder).where(MediaFolder.id == payload.folder_id))
        if not f.scalar_one_or_none():
            raise HTTPException(status_code=404, detail="Folder not found")
    result = await db.execute(
        sa_update(MediaAsset)
        .where(MediaAsset.id.in_(payload.media_ids))
        .values(folder_id=payload.folder_id)
    )
    await db.commit()
    return MediaMoveResult(moved=result.rowcount or 0)


RUNNABLE_STAGES = {
    "proxy", "audio_extract", "transcribe", "diarize", "scene_detect", "qc", "qc_editorial",
    "visual_embed", "face_detect", "index", "analyze", "creative", "identify", "active_speaker",
    "sprite", "florence_caption", "bagel_caption",
}


@router.post("/{id}/run-stage", response_model=ProcessingJobOut, status_code=202)
async def run_stage(id: str, body: RunStageIn, db: AsyncSession = Depends(get_db)):
    """Run a pipeline stage for this asset as a fresh job — works even when
    no prior job rows exist (e.g. history was cleared before soft-clear)."""
    if body.job_type not in RUNNABLE_STAGES:
        raise HTTPException(status_code=422, detail=f"Unknown stage: {body.job_type}")
    asset = (await db.execute(select(MediaAsset).where(MediaAsset.id == id))).scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media not found")

    # Serialize concurrent run-stage calls for the same (asset, stage) so two
    # requests can't both pass the active-job check and double-enqueue.
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext('obtv_run_stage:' || :key))"),
        {"key": f"{id}:{body.job_type}"},
    )

    active = (
        await db.execute(
            select(ProcessingJob).where(
                ProcessingJob.media_id == id,
                ProcessingJob.job_type == body.job_type,
                ProcessingJob.status.in_(("pending", "running")),
            )
        )
    ).scalar_one_or_none()
    if active:
        # A pending job that never started after a grace period usually means
        # its queue message was lost — re-publish it instead of blocking the
        # user behind a permanent 409.
        from datetime import timedelta
        stuck = (
            active.status == "pending"
            and active.started_at is None
            and active.created_at is not None
            and datetime.utcnow() - active.created_at > timedelta(minutes=2)
        )
        if not stuck:
            raise HTTPException(status_code=409, detail="This stage is already pending or running")
        from ..worker_client import enqueue_job
        try:
            await enqueue_job(body.job_type, id, active.id, interactive=True)
        except Exception as e:
            raise HTTPException(status_code=502, detail=f"Failed to re-queue stuck stage: {e}")
        out = ProcessingJobOut.model_validate(active)
        out.filename = asset.filename
        return out

    from .jobs import prune_finished_jobs
    await prune_finished_jobs(db, id, body.job_type)
    job = ProcessingJob(media_id=id, job_type=body.job_type, status="pending", logs=[])
    db.add(job)
    await db.commit()
    await db.refresh(job)

    from ..worker_client import enqueue_job
    try:
        await enqueue_job(body.job_type, id, job.id, interactive=True)
    except Exception as e:
        job.status = "error"
        job.error_message = f"enqueue failed: {e}"
        await db.commit()
        raise HTTPException(status_code=502, detail=f"Failed to queue stage: {e}")

    out = ProcessingJobOut.model_validate(job)
    out.filename = asset.filename
    return out


@router.post("/resume-stalled", response_model=ResumeStalledOut, status_code=202)
async def resume_stalled_media(db: AsyncSession = Depends(get_db)):
    """Re-queue the missing pipeline stages for assets stranded mid-processing
    (e.g. their jobs were lost/cleared after an infra outage). For each asset
    not ready/error with no pending or running jobs, inspect what outputs
    already exist and queue only the producing stages that are missing. If
    nothing is missing, the asset is marked ready."""
    from sqlalchemy import text as sa_text
    from ..models import ProcessingJob
    from .jobs import prune_finished_jobs
    from ..worker_client import enqueue_job

    await db.execute(sa_text("SELECT pg_advisory_xact_lock(hashtext('obtv_resume'))"))

    stalled = (
        await db.execute(
            select(MediaAsset).where(
                MediaAsset.status.in_(("pending", "processing")),
                ~MediaAsset.id.in_(
                    select(ProcessingJob.media_id).where(
                        ProcessingJob.status.in_(("pending", "running")),
                        ProcessingJob.media_id.isnot(None),
                    )
                ),
            )
        )
    ).scalars().all()

    assets_resumed = 0
    jobs_created = 0
    assets_marked_ready = 0
    pending: list[tuple[str, str, str]] = []

    for asset in stalled:
        media_id = asset.id

        if asset.status == "pending":
            # Ingest never ran (or its queue message was lost): restart the pipeline.
            job_types = ["ingest"]
        else:
            transcript = (
                await db.execute(
                    sa_text(
                        "SELECT COUNT(*), COUNT(*) FILTER (WHERE embedding_id IS NULL) "
                        "FROM transcript_segments WHERE media_id = :mid"
                    ),
                    {"mid": media_id},
                )
            ).first()
            scenes = (
                await db.execute(
                    sa_text(
                        "SELECT COUNT(*), COUNT(*) FILTER (WHERE embedding_id IS NULL) "
                        "FROM scenes WHERE media_id = :mid"
                    ),
                    {"mid": media_id},
                )
            ).first()
            has_faces = (
                await db.execute(
                    sa_text("SELECT 1 FROM face_clusters WHERE media_id = :mid LIMIT 1"),
                    {"mid": media_id},
                )
            ).first()

            job_types = []
            if not asset.proxy_path:
                job_types.append("proxy")
            elif not asset.sprite_url:
                job_types.append("sprite")
            if transcript[0] == 0:
                # No transcript at all: restart from audio extraction, which
                # chains transcribe -> diarize + index downstream.
                job_types.append("audio_extract")
            elif transcript[1] > 0:
                job_types.append("index")
            if scenes[0] == 0:
                # scene_detect chains visual_embed + face_detect downstream.
                job_types.append("scene_detect")
            else:
                if scenes[1] > 0:
                    job_types.append("visual_embed")
                if not has_faces:
                    job_types.append("face_detect")

            if not job_types:
                asset.status = "ready"
                asset.processing_stage = "complete"
                asset.processing_progress = 100.0
                assets_marked_ready += 1
                continue

        for job_type in job_types:
            await prune_finished_jobs(db, media_id, job_type)
            job = ProcessingJob(media_id=media_id, job_type=job_type, status="pending", logs=[])
            db.add(job)
            await db.flush()
            pending.append((job_type, media_id, job.id))
            jobs_created += 1
        assets_resumed += 1

    await db.commit()

    for job_type, media_id, job_id in pending:
        try:
            await enqueue_job(job_type, media_id, job_id)
        except Exception as e:
            # Don't leave the job stranded as "pending" with no queue message —
            # mark it error so it's picked up by Retry All Failed.
            from sqlalchemy import update as sa_update
            await db.execute(
                sa_update(ProcessingJob)
                .where(ProcessingJob.id == job_id)
                .values(status="error", error_message=f"enqueue failed: {e}")
            )
            await db.commit()

    return ResumeStalledOut(
        assets_resumed=assets_resumed,
        jobs_created=jobs_created,
        assets_marked_ready=assets_marked_ready,
    )


@router.get("/{id}/markers", response_model=list[MarkerOut])
async def list_markers(id: str, db: AsyncSession = Depends(get_db)):
    from ..models import Marker
    rows = (
        await db.execute(select(Marker).where(Marker.media_id == id).order_by(Marker.time))
    ).scalars().all()
    return [MarkerOut.model_validate(m) for m in rows]


@router.post("/{id}/markers", response_model=MarkerOut, status_code=201)
async def create_marker(id: str, body: MarkerInput, db: AsyncSession = Depends(get_db)):
    from ..models import Marker
    asset = await db.get(MediaAsset, id)
    if not asset:
        raise HTTPException(404, "Media not found")
    if body.kind not in ("select", "reject", "marker"):
        raise HTTPException(422, "kind must be select, reject, or marker")
    m = Marker(
        media_id=id,
        time=max(0.0, body.time),
        end_time=body.end_time,
        kind=body.kind,
        note=(body.note or None),
        source="editor",
    )
    db.add(m)
    await db.commit()
    await db.refresh(m)
    return MarkerOut.model_validate(m)


@router.delete("/{id}/markers/{marker_id}", status_code=204)
async def delete_marker(id: str, marker_id: str, db: AsyncSession = Depends(get_db)):
    from ..models import Marker
    m = await db.get(Marker, marker_id)
    if not m or m.media_id != id:
        raise HTTPException(404, "Marker not found")
    await db.delete(m)
    await db.commit()


@router.get("", response_model=MediaListResponse)
async def list_media(
    media_type: Optional[Literal["all", "hide_images", "images"]] = Query(None),
    editorial_role: Optional[Literal["source", "episode", "unclassified"]] = Query(None),
    status: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    sort: Optional[str] = Query(None),
    person: Optional[str] = Query(None),
    topic: Optional[str] = Query(None),
    folder: Optional[str] = Query(None),
    ids: Optional[str] = Query(None),
    workspace_id: Optional[str] = Query(None),
    collection_id: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    request: Request = None,
):
    from ..library_air_dates import library_air_fields
    from ..catalog_models import CatalogAsset
    from sqlalchemy.orm import aliased
    air_catalog = aliased(CatalogAsset)
    original_air, role, broadcast, air_order = library_air_fields(MediaAsset, air_catalog, sort)
    sort_map = {
        "created_desc": desc(MediaAsset.created_at),
        "created_asc": MediaAsset.created_at.asc(),
        "name_asc": func.lower(MediaAsset.filename).asc(),
        "name_desc": func.lower(MediaAsset.filename).desc(),
        "duration_desc": desc(MediaAsset.duration_seconds).nulls_last(),
        "duration_asc": MediaAsset.duration_seconds.asc().nulls_last(),
        "size_desc": desc(MediaAsset.file_size_bytes).nulls_last(),
        "size_asc": MediaAsset.file_size_bytes.asc().nulls_last(),
        "codec_asc": func.lower(MediaAsset.codec).asc().nulls_last(),
        "codec_desc": func.lower(MediaAsset.codec).desc().nulls_last(),
        "status_asc": MediaAsset.status.asc(),
        "status_desc": desc(MediaAsset.status),
    }
    q = select(MediaAsset, original_air, role, broadcast).outerjoin(
        air_catalog, air_catalog.asset_id == MediaAsset.curator_asset_id
    ).order_by(*(air_order or [sort_map.get(sort, original_air.desc().nulls_last())]), MediaAsset.id)
    if editorial_role:
        q = q.where(role == editorial_role)
    if workspace_id or collection_id:
        from .editorial import resolve_scope
        scoped_ids, _ = await resolve_scope(db, current_user(request), workspace_id, collection_id)
        if scoped_ids is not None:
            q = q.where(MediaAsset.id.in_(scoped_ids))
    if media_type in ("hide_images", "images"):
        from ..media_filter import image_asset_condition
        image_condition = image_asset_condition(MediaAsset, CatalogAsset)
        q = q.where(image_condition if media_type == "images" else ~image_condition)
    if status:
        q = q.where(MediaAsset.status == status)
    if ids and ids.strip():
        wanted = [s.strip() for s in ids.split(",") if s.strip()]
        if wanted:
            q = q.where(MediaAsset.id.in_(wanted))
    if folder == "root":
        q = q.where(MediaAsset.folder_id.is_(None))
    elif folder:
        q = q.where(MediaAsset.folder_id == folder)
    if person:
        q = q.where(
            MediaAsset.id.in_(
                select(PersonAppearance.media_id).where(PersonAppearance.person_id == person)
            )
        )
    if topic and topic.strip():
        from ..topic_norm import normalize_topic_key

        # Compare against the same normalization the insights endpoint uses so
        # "Local AI Infrastructure" and "local_ai_infrastructure" both match.
        q = q.where(
            text(
                "EXISTS (SELECT 1 FROM jsonb_array_elements_text(media_assets.topics) AS t(v) "
                "WHERE trim(regexp_replace(regexp_replace(lower(t.v), '[_-]+', ' ', 'g'), "
                "'\\s+', ' ', 'g')) = :topic_key)"
            ).bindparams(topic_key=normalize_topic_key(topic))
        )
    if search and search.strip():
        needle = f"%{search.strip()}%"
        # Match filename only; media_assets has no title column, and matching
        # the full original_path makes every asset match when the media folder
        # name contains the search term.
        cond = MediaAsset.filename.ilike(needle)
        if "/" in search:
            # Explicit path search (query contains a slash).
            cond = cond | MediaAsset.original_path.ilike(needle)
        q = q.where(cond)

    count_q = select(func.count()).select_from(q.order_by(None).subquery())
    total_r = await db.execute(count_q)
    total = total_r.scalar() or 0

    q = q.offset(offset).limit(limit)
    result = await db.execute(q)
    items = [MediaAssetOut.model_validate(asset).model_copy(update={"curator_original_air_date": air, "editorial_role": role_name, "broadcast_status": state})
             for asset, air, role_name, state in result.all()]

    return MediaListResponse(
        items=items,
        total=total,
    )


_CURATOR_FS_ROOT = os.getenv("CURATOR_PROXY_ROOT", "/curator").rstrip("/")


async def _ensure_folder_chain(parts: list[str], db: AsyncSession) -> str | None:
    """Get-or-create a nested MediaFolder chain and return the leaf id.
    Serialized under an advisory lock so concurrent watcher posts never
    create duplicate folders."""
    from sqlalchemy import text as _text
    from ..models import MediaFolder
    parts = [p for p in parts if p]
    if not parts:
        return None
    await db.execute(_text("SELECT pg_advisory_xact_lock(hashtext('obtv_curator_mirror'))"))
    parent_id: str | None = None
    for name in parts:
        row = (await db.execute(
            select(MediaFolder).where(
                MediaFolder.name == name, MediaFolder.parent_id.is_(None) if parent_id is None
                else MediaFolder.parent_id == parent_id
            ).limit(1)
        )).scalar_one_or_none()
        if row is None:
            row = MediaFolder(id=str(uuid.uuid4()), name=name, parent_id=parent_id)
            db.add(row)
            await db.flush()
        parent_id = row.id
    return parent_id


async def _mirror_curator_folder(file_path: str, db: AsyncSession) -> str | None:
    """For Curator-share ingests, mirror the share's folder structure as
    library folders under a top-level "Curator" folder and return the leaf
    folder id. The per-clip proxy folder (the dir holding *_video.mp4) is not
    mirrored — its clips land in the content folder above it."""
    if not file_path.startswith(_CURATOR_FS_ROOT + "/"):
        return None
    rel_dir = os.path.dirname(file_path[len(_CURATOR_FS_ROOT) + 1:])
    parts = [p for p in rel_dir.split("/") if p]
    if parts and os.path.basename(file_path).lower().endswith("_video.mp4"):
        # Foldered proxy layout keeps one clip per folder — drop that clip
        # folder. Flat layout (many *_video.mp4 in one content folder) keeps
        # the folder. Same exactly-one heuristic as the sidebar scanner.
        try:
            videos = [
                f for f in os.listdir(os.path.dirname(file_path))
                if f.lower().endswith("_video.mp4")
            ]
            if len(videos) == 1:
                parts = parts[:-1]
        except OSError:
            parts = parts[:-1]
    return await _ensure_folder_chain(["Curator"] + parts, db)


async def _relink_curator_record(asset: MediaAsset, db: AsyncSession) -> None:
    """On (re-)ingest, match the new asset against persisted Curator XML
    records so linking + folder placement survive delete-and-reingest cycles
    (the watcher only re-posts an XML when it changes on disk). Mirrors the
    curator-link matching rules; fuzzy stem matches must be unambiguous."""
    from ..models import CuratorAssetRecord
    recs = (await db.execute(select(CuratorAssetRecord))).scalars().all()
    if not recs:
        return
    op = asset.original_path or ""
    base = os.path.basename(op)
    asset_keys = {_curator_norm(os.path.splitext(asset.filename or "")[0])}
    if base:
        asset_keys.add(_curator_norm(os.path.splitext(base)[0]))
    if base.lower().endswith("_video.mp4"):
        asset_keys.add(_curator_norm(_CURATOR_TS_SUFFIX.sub("", os.path.basename(os.path.dirname(op)))))
        asset_keys.add(_curator_norm(_CURATOR_TS_SUFFIX.sub("", base[: -len("_video.mp4")])))
    asset_keys.discard("")

    exact: CuratorAssetRecord | None = None
    fuzzy: list[CuratorAssetRecord] = []
    for r in recs:
        proxy_folder = ""
        if r.web_proxy_path:
            proxy_folder = r.web_proxy_path.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
        if proxy_folder and (f"/{proxy_folder}/" in op or base == f"{proxy_folder}_video.mp4"):
            exact = r
            break
        keys = set()
        if proxy_folder:
            keys.add(_curator_norm(_CURATOR_TS_SUFFIX.sub("", proxy_folder)))
        if r.name:
            keys.add(_curator_norm(r.name))
        keys.discard("")
        if keys & asset_keys:
            fuzzy.append(r)
    rec = exact or (fuzzy[0] if len(fuzzy) == 1 else None)
    if rec is None:
        return
    asset.curator_asset_id = rec.asset_id
    asset.curator_folder_path = rec.folder_path
    asset.curator_web_proxy_path = rec.web_proxy_path
    asset.curator_requested_by = rec.requested_by
    if rec.folder_path:
        parts = [p for p in rec.folder_path.replace("\\", "/").split("/") if p]
        fid = await _ensure_folder_chain(["Curator"] + parts, db)
        if fid:
            asset.folder_id = fid


@router.post("", response_model=MediaAssetOut, status_code=202)
async def ingest_media(body: MediaIngestInput, db: AsyncSession = Depends(get_db)):
    if not os.path.exists(body.file_path):
        raise HTTPException(status_code=400, detail=f"File not found: {body.file_path}")

    # Dedupe by source path: the watcher rescans all roots on startup, so the
    # same file will be posted repeatedly — return the existing asset instead
    # of ingesting a duplicate.
    existing = (await db.execute(
        select(MediaAsset).where(MediaAsset.original_path == body.file_path).limit(1)
    )).scalar_one_or_none()
    if existing:
        return MediaAssetOut.model_validate(existing)

    asset = MediaAsset(
        id=str(uuid.uuid4()),
        filename=body.title or os.path.basename(body.file_path),
        original_path=body.file_path,
        status="pending",
        file_size_bytes=os.path.getsize(body.file_path),
        recorded_at=datetime.utcfromtimestamp(os.path.getmtime(body.file_path)),
        created_at=datetime.utcnow(),
        folder_id=await _mirror_curator_folder(body.file_path, db),
    )
    db.add(asset)
    await _relink_curator_record(asset, db)
    await db.commit()
    await db.refresh(asset)

    from ..worker_client import enqueue_ingest
    await enqueue_ingest(asset.id)

    return MediaAssetOut.model_validate(asset)


import re as _re

# Mirrors the worker's Curator matching rules (services/worker/tasks/curator.py):
# normalize punctuation runs to "_" and strip the trailing -HHMMSS/_HHMMSS
# timestamp Curator appends to WebProxy folder names.
_CURATOR_TS_SUFFIX = _re.compile(r"[-_]\d{6}$")


def _curator_norm(name: str) -> str:
    return _re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def _require_internal(request: Request) -> None:
    """Curator linking is a machine-to-machine endpoint (watcher only): it
    mutates library-wide linkage, so regular user sessions may not call it."""
    tok = request.headers.get("x-internal-token")
    if not (tok and settings.internal_api_token and secrets.compare_digest(tok, settings.internal_api_token)):
        raise HTTPException(status_code=403, detail="Internal endpoint")


def _resolve_curator_manifest_proxy(web_proxy_path: str) -> tuple[str | None, str | None, bool]:
    """Translate Curator's UNC WebProxyPath to the mounted proxy tree.

    Returns (video_path, error, retryable). The mount starts at Curator's
    WebProxy directory, so the path tail after the final "WebProxy" component
    is portable across Curator server/share names.
    """
    raw = (web_proxy_path or "").strip().replace("\\", "/")
    if not raw:
        return None, "WebProxyPath is empty", False
    parts = [p for p in raw.split("/") if p not in ("", ".")]
    if ".." in parts:
        return None, "WebProxyPath contains an invalid parent segment", False

    root = os.path.realpath(_CURATOR_FS_ROOT)
    normalized = os.path.normpath(raw)
    if normalized == _CURATOR_FS_ROOT or normalized.startswith(_CURATOR_FS_ROOT + "/"):
        candidate = normalized
    else:
        markers = [i for i, p in enumerate(parts) if p.casefold() == "webproxy"]
        if not markers:
            return None, "WebProxyPath does not contain a WebProxy directory", False
        tail = parts[markers[-1] + 1:]
        if not tail:
            return None, "WebProxyPath does not identify an asset proxy folder", False
        candidate = os.path.join(_CURATOR_FS_ROOT, *tail)

    candidate = os.path.realpath(candidate)
    try:
        if os.path.commonpath((root, candidate)) != root:
            return None, "WebProxyPath resolves outside the Curator proxy mount", False
    except ValueError:
        return None, "WebProxyPath is not valid for this Curator mount", False

    if not os.path.exists(candidate):
        return None, f"Curator proxy folder is not available yet: {candidate}", True
    if os.path.isfile(candidate):
        videos = [candidate] if candidate.lower().endswith("_video.mp4") else []
    else:
        try:
            videos = [
                os.path.join(candidate, name)
                for name in os.listdir(candidate)
                if name.lower().endswith("_video.mp4")
                and os.path.isfile(os.path.join(candidate, name))
            ]
        except OSError as e:
            return None, f"Could not read Curator proxy folder: {e}", True
    if not videos:
        return None, f"Curator video proxy is not available yet: {candidate}", True
    if len(videos) > 1:
        return None, f"Curator proxy folder contains {len(videos)} video proxies", False
    try:
        if os.path.getsize(videos[0]) <= 0:
            return None, f"Curator video proxy is still empty: {videos[0]}", True
    except OSError as e:
        return None, f"Could not stat Curator video proxy: {e}", True
    return videos[0], None, False


async def _set_curator_import_error(
    db: AsyncSession,
    asset_id: str,
    error: str,
    status: str,
) -> None:
    row = await db.get(CuratorInboxImport, asset_id)
    if row is not None:
        row.status = status
        row.last_error = error[:4000]
        row.updated_at = datetime.utcnow()
        await db.commit()


@router.post(
    "/curator-import",
    response_model=CuratorManifestImportOut,
    status_code=202,
)
async def curator_manifest_import(
    body: CuratorManifestImportIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Create/link and queue assets directly from Curator SendToOBTV XML.

    Each asset is independent so one not-yet-generated proxy does not block
    valid siblings in the same manifest. Curator asset id + an advisory lock
    make duplicate XML delivery and concurrent watcher events idempotent.
    """
    _require_internal(request)
    results: list[CuratorManifestImportItemOut] = []

    for item in body.assets:
        should_publish = False
        media: MediaAsset | None = None
        job: ProcessingJob | None = None
        try:
            await db.execute(text(
                "SELECT pg_advisory_xact_lock("
                "hashtext('obtv_curator_import:' || :asset_id))"
            ), {"asset_id": item.asset_id})

            imported = await db.get(CuratorInboxImport, item.asset_id)
            if imported is None:
                imported = CuratorInboxImport(asset_id=item.asset_id)
                db.add(imported)
            imported.manifest_name = body.manifest_name
            imported.name = item.name
            imported.web_proxy_path = item.web_proxy_path
            imported.folder_path = item.folder_path
            imported.requested_by = item.requested_by
            imported.attempts = (imported.attempts or 0) + 1
            imported.updated_at = datetime.utcnow()

            from ..models import CuratorAssetRecord
            rec = await db.get(CuratorAssetRecord, item.asset_id)
            if rec is None:
                rec = CuratorAssetRecord(asset_id=item.asset_id)
                db.add(rec)
            rec.name = item.name
            rec.web_proxy_path = item.web_proxy_path
            rec.folder_path = item.folder_path
            rec.requested_by = item.requested_by
            rec.updated_at = datetime.utcnow()

            video_path, path_error, retryable = _resolve_curator_manifest_proxy(
                item.web_proxy_path
            )
            if path_error:
                imported.status = "waiting" if retryable else "failed"
                imported.last_error = path_error
                await db.commit()
                results.append(CuratorManifestImportItemOut(
                    asset_id=item.asset_id,
                    status="waiting" if retryable else "failed",
                    media_id=imported.media_id,
                    job_id=imported.job_id,
                    retryable=retryable,
                    error=path_error,
                ))
                continue

            media = (await db.execute(
                select(MediaAsset).where(
                    MediaAsset.curator_asset_id == item.asset_id
                ).limit(1)
            )).scalar_one_or_none()
            if media is None:
                media = (await db.execute(
                    select(MediaAsset).where(
                        MediaAsset.original_path == video_path
                    ).limit(1)
                )).scalar_one_or_none()

            folder_id: str | None = None
            if item.folder_path:
                folder_parts = [
                    p for p in item.folder_path.replace("\\", "/").split("/") if p
                ]
                folder_id = await _ensure_folder_chain(
                    ["Curator"] + folder_parts, db
                )

            created = media is None
            if created:
                media = MediaAsset(
                    id=str(uuid.uuid4()),
                    filename=item.name or os.path.basename(video_path),
                    original_path=video_path,
                    status="pending",
                    file_size_bytes=os.path.getsize(video_path),
                    recorded_at=datetime.utcfromtimestamp(
                        os.path.getmtime(video_path)
                    ),
                    created_at=datetime.utcnow(),
                    folder_id=folder_id or await _mirror_curator_folder(
                        video_path, db
                    ),
                    curator_asset_id=item.asset_id,
                    curator_folder_path=item.folder_path,
                    curator_web_proxy_path=item.web_proxy_path,
                    curator_requested_by=item.requested_by,
                )
                db.add(media)
                await db.flush()
                job = ProcessingJob(
                    id=str(uuid.uuid4()),
                    media_id=media.id,
                    job_type="ingest",
                    status="pending",
                    progress=0.0,
                    logs=[],
                    created_at=datetime.utcnow(),
                )
                db.add(job)
                imported.job_id = job.id
                imported.status = "publish_pending"
                should_publish = True
            else:
                media.curator_asset_id = item.asset_id
                media.curator_folder_path = item.folder_path
                media.curator_web_proxy_path = item.web_proxy_path
                media.curator_requested_by = item.requested_by
                if folder_id:
                    media.folder_id = folder_id
                if (
                    imported.status in ("publish_failed", "publish_pending")
                    and imported.job_id
                ):
                    job = await db.get(ProcessingJob, imported.job_id)
                    should_publish = bool(job and job.status == "pending")

            imported.media_id = media.id
            imported.last_error = None
            if not should_publish:
                imported.status = "existing"
            await db.commit()

            if should_publish and job is not None:
                try:
                    from ..worker_client import enqueue_job
                    await enqueue_job("ingest", media.id, job.id)
                except Exception as e:
                    error = f"Could not publish ingest job: {e}"
                    await _set_curator_import_error(
                        db, item.asset_id, error, "publish_failed"
                    )
                    results.append(CuratorManifestImportItemOut(
                        asset_id=item.asset_id,
                        status="waiting",
                        media_id=media.id,
                        job_id=job.id,
                        retryable=True,
                        error=error,
                    ))
                    continue
                imported = await db.get(CuratorInboxImport, item.asset_id)
                if imported is not None:
                    imported.status = "queued"
                    imported.last_error = None
                    imported.updated_at = datetime.utcnow()
                    await db.commit()
                results.append(CuratorManifestImportItemOut(
                    asset_id=item.asset_id,
                    status="queued",
                    media_id=media.id,
                    job_id=job.id,
                ))
            else:
                results.append(CuratorManifestImportItemOut(
                    asset_id=item.asset_id,
                    status="existing",
                    media_id=media.id,
                    job_id=imported.job_id,
                ))
        except Exception as e:
            await db.rollback()
            error = str(e)[:4000]
            try:
                await _set_curator_import_error(
                    db, item.asset_id, error, "failed"
                )
            except Exception:
                await db.rollback()
            results.append(CuratorManifestImportItemOut(
                asset_id=item.asset_id,
                status="waiting",
                media_id=media.id if media else None,
                job_id=job.id if job else None,
                retryable=True,
                error=error,
            ))

    return CuratorManifestImportOut(items=results)


def _escape_like(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@router.post("/curator-link", response_model=CuratorLinkResult)
async def curator_link(
    body: CuratorLinkInput,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Link a Curator asset record (from a dropped <assets> XML sidecar) to
    existing library media. Match order:
    1) exact WebProxy folder name inside original_path (Curator-direct ingests)
    2) normalized WebProxy-folder/name stem vs. proxy folder or filename stem —
       applied only when it is unambiguous (exactly one candidate).
    Stores curator_asset_id + curator_folder_path on matched assets."""
    _require_internal(request)
    proxy_folder = ""
    if body.web_proxy_path:
        # UNC (\\server\share\...) or POSIX — take the last path component.
        proxy_folder = body.web_proxy_path.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]

    matched: list[MediaAsset] = []
    ambiguous = False
    if proxy_folder:
        # Literal match (LIKE metacharacters escaped) on the WebProxy clip
        # name, either as a path component (real share layout:
        # .../<clip>/<id>_video.mp4) or as the file prefix (flat test copies:
        # .../<clip>_video.mp4). All hits share the exact same WebProxy clip,
        # so linking them all is correct.
        esc = _escape_like(proxy_folder)
        r = await db.execute(
            select(MediaAsset).where(
                MediaAsset.original_path.like(f"%/{esc}/%", escape="\\")
                | MediaAsset.original_path.like(f"%/{esc}\\_video.mp4", escape="\\")
            )
        )
        matched = list(r.scalars().all())

    if not matched:
        # Fallback: normalized stem match against Curator proxy folders and
        # plain filename stems (hi-res ingests from other roots). Fuzzy, so
        # only link when exactly one asset matches.
        keys = set()
        if proxy_folder:
            keys.add(_curator_norm(_CURATOR_TS_SUFFIX.sub("", proxy_folder)))
        if body.name:
            keys.add(_curator_norm(body.name))
        keys.discard("")
        if keys:
            candidates: list[MediaAsset] = []
            r = await db.execute(select(MediaAsset))
            for a in r.scalars().all():
                cand_keys = set()
                op = a.original_path or ""
                base = os.path.basename(op)
                if base.lower().endswith("_video.mp4"):
                    # Foldered layout: the parent dir is the WebProxy clip name.
                    cand_keys.add(_curator_norm(_CURATOR_TS_SUFFIX.sub("", os.path.basename(os.path.dirname(op)))))
                    # Flat layout: the clip name is the filename prefix.
                    cand_keys.add(_curator_norm(_CURATOR_TS_SUFFIX.sub("", base[: -len("_video.mp4")])))
                cand_keys.add(_curator_norm(os.path.splitext(a.filename)[0]))
                if base:
                    cand_keys.add(_curator_norm(os.path.splitext(base)[0]))
                cand_keys.discard("")
                if cand_keys & keys:
                    candidates.append(a)
            if len(candidates) == 1:
                matched = candidates
            elif len(candidates) > 1:
                ambiguous = True

    # Persist the record so re-ingested media can re-link at ingest time
    # without the XML being dropped again.
    from ..models import CuratorAssetRecord
    rec = await db.get(CuratorAssetRecord, body.asset_id)
    if rec is None:
        rec = CuratorAssetRecord(asset_id=body.asset_id)
        db.add(rec)
    rec.name = body.name
    rec.web_proxy_path = body.web_proxy_path
    rec.folder_path = body.folder_path
    rec.requested_by = body.requested_by
    rec.updated_at = datetime.utcnow()

    # Place matched media in the library tree per the Curator asset record's
    # folder_path (e.g. "Library\\TBN-Fast" -> Curator > Library > TBN-Fast).
    # This overrides the filesystem-mirrored placement from ingest time.
    folder_id: str | None = None
    if matched and body.folder_path:
        parts = [p for p in body.folder_path.replace("\\", "/").split("/") if p]
        folder_id = await _ensure_folder_chain(["Curator"] + parts, db)
    for a in matched:
        a.curator_asset_id = body.asset_id
        a.curator_folder_path = body.folder_path
        a.curator_web_proxy_path = body.web_proxy_path
        a.curator_requested_by = body.requested_by
        if folder_id:
            a.folder_id = folder_id
    await db.commit()
    return CuratorLinkResult(
        asset_id=body.asset_id,
        matched_media_ids=[a.id for a in matched],
        ambiguous=ambiguous,
    )


VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".mxf", ".ts", ".m2ts", ".wmv", ".flv", ".webm"}


@router.post("/upload", response_model=MediaAssetOut, status_code=202)
async def upload_media(
    file: UploadFile = File(...),
    title: Optional[str] = Form(None),
    db: AsyncSession = Depends(get_db),
):
    original_name = os.path.basename(file.filename or "")
    ext = os.path.splitext(original_name)[1].lower()
    if ext not in VIDEO_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type: {ext or 'unknown'}. Supported: {', '.join(sorted(VIDEO_EXTENSIONS))}",
        )

    os.makedirs(settings.upload_dir, exist_ok=True)
    asset_id = str(uuid.uuid4())
    dest_path = os.path.join(settings.upload_dir, f"{asset_id}_{original_name}")

    from fastapi.concurrency import run_in_threadpool

    total_bytes = 0
    try:
        with open(dest_path, "wb") as out:
            while True:
                chunk = await file.read(8 * 1024 * 1024)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > settings.max_upload_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"File exceeds the maximum upload size of {settings.max_upload_bytes} bytes",
                    )
                # Write off the event loop so multi-GB uploads don't starve the API.
                await run_in_threadpool(out.write, chunk)
    except HTTPException:
        try:
            if os.path.exists(dest_path):
                os.remove(dest_path)
        except OSError:
            pass
        raise
    except Exception:
        try:
            if os.path.exists(dest_path):
                os.remove(dest_path)
        except OSError:
            pass
        raise HTTPException(status_code=500, detail="Failed to save uploaded file")
    finally:
        await file.close()

    if os.path.getsize(dest_path) == 0:
        os.remove(dest_path)
        raise HTTPException(status_code=400, detail="Uploaded file is empty")

    asset = MediaAsset(
        id=asset_id,
        filename=title or original_name,
        original_path=dest_path,
        status="pending",
        file_size_bytes=os.path.getsize(dest_path),
        recorded_at=datetime.utcfromtimestamp(os.path.getmtime(dest_path)),
        created_at=datetime.utcnow(),
    )
    db.add(asset)
    await db.commit()
    await db.refresh(asset)

    from ..worker_client import enqueue_ingest
    await enqueue_ingest(asset.id)

    return MediaAssetOut.model_validate(asset)


@router.post("/import-link", response_model=MediaAssetOut, status_code=202)
async def import_media_from_link(body: MediaLinkImportInput, db: AsyncSession = Depends(get_db)):
    """Import a video from a shared link (Dropbox links are normalized to
    direct-download form). The download runs in a worker; folder links come
    down as a zip and every video inside becomes its own asset."""
    from urllib.parse import urlparse, parse_qsl, urlencode, urlunparse, unquote

    try:
        parsed = urlparse(body.url.strip())
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid URL")
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise HTTPException(status_code=400, detail="Invalid URL — must be an http(s) link")

    url = body.url.strip()
    host = parsed.netloc.lower()
    if "dropbox.com" in host:
        # Force direct download: dl=1 (works for file and folder shared links;
        # folders arrive as a zip).
        q = dict(parse_qsl(parsed.query))
        q["dl"] = "1"
        url = urlunparse(parsed._replace(query=urlencode(q)))

    # Best-effort display name until the download reveals the real filename
    guess = unquote(os.path.basename(parsed.path)) or "link import"
    asset = MediaAsset(
        id=str(uuid.uuid4()),
        filename=(body.title or guess)[:255],
        original_path=f"pending-download:{uuid.uuid4()}",
        status="pending",
        processing_stage="downloading",
        file_size_bytes=0,
        created_at=datetime.utcnow(),
    )
    db.add(asset)
    await db.commit()
    await db.refresh(asset)

    from ..worker_client import _publish
    await _publish(
        "ingest", "tasks.ingest.import_from_link",
        {"media_id": asset.id, "url": url, "title": body.title},
        str(uuid.uuid4()),
    )
    return MediaAssetOut.model_validate(asset)


@router.post("/repair-link-imports", status_code=202)
async def repair_link_imports():
    """Scan link-imported assets and re-download any whose file on disk is
    broken (HTML error pages / truncated downloads saved before validation
    existed). Runs in a worker; each broken asset is re-imported from its
    original URL and re-processed under the same asset id."""
    from ..worker_client import _publish
    await _publish("ingest", "tasks.ingest.repair_link_imports", {}, str(uuid.uuid4()))
    return {"status": "queued", "detail": "Repair scan started — broken link imports will re-download and re-process automatically."}


@router.get("/{id}", response_model=MediaAssetOut)
async def get_media(id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(MediaAsset).where(MediaAsset.id == id))
    asset = result.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media not found")
    await _refresh_curator_air_info(asset, db)
    from ..library_air_dates import library_air_fields
    from ..catalog_models import CatalogAsset
    air, role, status, _ = library_air_fields(MediaAsset, CatalogAsset, None)
    date, name, state = (await db.execute(select(air, role, status).select_from(MediaAsset).outerjoin(
        CatalogAsset, CatalogAsset.asset_id == MediaAsset.curator_asset_id).where(MediaAsset.id == id))).one()
    return MediaAssetOut.model_validate(asset).model_copy(update={"curator_original_air_date": date,
        "editorial_role": name, "broadcast_status": state})


@router.delete("/{id}", status_code=204)
async def delete_media(id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(MediaAsset).where(MediaAsset.id == id))
    asset = result.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media not found")
    original_path = asset.original_path
    # Explicit cleanup in case the markers table predates the CASCADE FK.
    from ..models import Marker
    await db.execute(delete(Marker).where(Marker.media_id == id))

    # Remove this asset's hidden Studio session (single-asset project) so its
    # chat/cut state doesn't linger as inaccessible orphaned data. Linked jobs
    # are unlinked, mirroring delete_project.
    from ..models import Project
    from sqlalchemy import update as sa_update
    sessions = (await db.execute(
        select(Project).where(Project.status == "asset")
    )).scalars().all()
    for p in sessions:
        if (p.media_ids or []) == [id]:
            for model in (ClipList, ReelJob):
                await db.execute(
                    sa_update(model).where(model.project_id == p.id).values(project_id=None)
                )
            from ..models import RenderJob, StoryJob
            for model in (RenderJob, StoryJob):
                await db.execute(
                    sa_update(model).where(model.project_id == p.id).values(project_id=None)
                )
            await db.delete(p)

    await db.delete(asset)
    await db.commit()

    # Uploaded files live in our writable upload dir (unlike watched media,
    # which is mounted read-only and never touched) — clean them up.
    if original_path:
        upload_root = os.path.realpath(settings.upload_dir)
        real_path = os.path.realpath(original_path)
        if real_path.startswith(upload_root + os.sep) and os.path.isfile(real_path):
            try:
                os.remove(real_path)
            except OSError:
                import logging
                logging.getLogger("obtv.media").exception(
                    "Failed to delete uploaded file for media %s: %s", id, real_path
                )

    # Remove search vectors so deleted media stops surfacing in results.
    # Best-effort: DB row is already gone; log but don't fail if Qdrant is down.
    from ..services.qdrant_client import delete_by_media_id
    for collection in ("transcripts", "scenes"):
        try:
            await delete_by_media_id(collection, id)
        except Exception:
            import logging
            logging.getLogger("obtv.media").exception(
                "Failed to delete vectors for media %s from collection %s", id, collection
            )


@router.get("/{id}/scenes", response_model=list[SceneOut])
async def get_media_scenes(id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Scene).where(Scene.media_id == id).order_by(Scene.start_time)
    )
    return [SceneOut.model_validate(s) for s in result.scalars().all()]


@router.get("/{id}/transcript", response_model=list[TranscriptSegmentOut])
async def get_media_transcript(id: str, lang: str | None = None, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(TranscriptSegment)
        .where(TranscriptSegment.media_id == id)
        .order_by(TranscriptSegment.start_time)
    )
    segments = result.scalars().all()

    # Resolve diarization labels (SPEAKER_00, ...) to current person names so
    # transcripts reflect renames immediately.
    name_rows = await db.execute(
        select(PersonAppearance.speaker_label, Person.display_name)
        .join(Person, Person.id == PersonAppearance.person_id)
        .where(
            PersonAppearance.media_id == id,
            PersonAppearance.speaker_label.is_not(None),
        )
    )
    speaker_names = {label: name for label, name in name_rows.all() if label}

    out = []
    for s in segments:
        seg = TranscriptSegmentOut.model_validate(s)
        if lang and s.translations and s.translations.get(lang):
            seg.text = s.translations[lang]
        if seg.speaker and seg.speaker in speaker_names:
            seg.speaker = speaker_names[seg.speaker]
        out.append(seg)
    return out


@router.patch("/{id}/transcript/{segment_id}", response_model=TranscriptSegmentOut)
async def update_transcript_segment(
    id: str, segment_id: str, body: TranscriptSegmentUpdate,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(TranscriptSegment).where(
            TranscriptSegment.id == segment_id,
            TranscriptSegment.media_id == id,
        )
    )
    seg = result.scalar_one_or_none()
    if not seg:
        raise HTTPException(status_code=404, detail="Segment not found")

    text_value = body.text.strip()
    if not text_value:
        raise HTTPException(status_code=400, detail="Text cannot be empty")

    lang = (body.lang or "").strip().lower() or None
    if lang:
        translations = dict(seg.translations or {})
        if lang not in translations:
            raise HTTPException(
                status_code=400,
                detail=f"No '{lang}' translation exists for this segment — run translation first",
            )
        translations[lang] = text_value
        seg.translations = translations
    else:
        seg.text = text_value

    await db.commit()
    await db.refresh(seg)

    out = TranscriptSegmentOut.model_validate(seg)
    if lang:
        out.text = seg.translations[lang]
    return out


@router.get("/{id}/faces", response_model=list[FaceClusterOut])
async def get_media_faces(id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(FaceCluster).where(FaceCluster.media_id == id)
    )
    clusters = result.scalars().all()
    out = []
    for c in clusters:
        appearances = [FaceAppearance(**a) for a in (c.appearances or [])]
        out.append(FaceClusterOut(
            cluster_id=c.cluster_id,
            media_id=c.media_id,
            label=c.label,
            thumbnail_url=c.thumbnail_url,
            appearances=appearances,
        ))
    return out


@router.get("/{id}/people", response_model=list[AssetPersonOut])
async def get_asset_people(id: str, db: AsyncSession = Depends(get_db)):
    """People who appear in this asset with timecoded speaking and on-camera ranges."""
    pa_rows = (
        await db.execute(
            select(PersonAppearance, Person)
            .join(Person, Person.id == PersonAppearance.person_id)
            .where(PersonAppearance.media_id == id)
        )
    ).all()
    if not pa_rows:
        return []

    segs = (
        await db.execute(
            select(TranscriptSegment)
            .where(TranscriptSegment.media_id == id, TranscriptSegment.speaker.isnot(None))
            .order_by(TranscriptSegment.start_time)
        )
    ).scalars().all()
    segs_by_speaker: dict[str, list] = {}
    for s in segs:
        segs_by_speaker.setdefault(s.speaker, []).append(s)

    clusters = (
        await db.execute(select(FaceCluster).where(FaceCluster.media_id == id))
    ).scalars().all()
    clusters_by_id = {c.cluster_id: c for c in clusters}

    grouped: dict[str, dict] = {}
    for pa, person in pa_rows:
        g = grouped.setdefault(pa.person_id, {"person": person, "appearances": []})
        g["appearances"].append(pa)

    out: list[AssetPersonOut] = []
    for person_id, g in grouped.items():
        person = g["person"]
        apps = g["appearances"]
        speakers = {pa.speaker_label for pa in apps if pa.speaker_label}
        cluster_ids = {pa.face_cluster_id for pa in apps if pa.face_cluster_id}

        speaking = [
            SpeakingMomentOut(start_time=s.start_time, end_time=s.end_time, text=s.text)
            for sp in sorted(speakers)
            for s in segs_by_speaker.get(sp, [])
        ]
        speaking.sort(key=lambda m: m.start_time)

        ranges = []
        thumbnail = None
        for cid in cluster_ids:
            c = clusters_by_id.get(cid)
            if not c:
                continue
            if thumbnail is None and c.thumbnail_url:
                thumbnail = c.thumbnail_url
            for a in c.appearances or []:
                try:
                    ranges.append((float(a["start_time"]), float(a["end_time"])))
                except (KeyError, TypeError, ValueError):
                    continue
        on_camera: list[OnCameraRangeOut] = []
        for start, end in sorted(ranges):
            if on_camera and start <= on_camera[-1].end_time:
                on_camera[-1].end_time = max(on_camera[-1].end_time, end)
            else:
                on_camera.append(OnCameraRangeOut(start_time=start, end_time=end))

        out.append(AssetPersonOut(
            person_id=person_id,
            display_name=person.display_name,
            thumbnail_url=person.thumbnail_url or thumbnail,
            speaker_label=next(iter(sorted(speakers)), None),
            speaking_seconds=sum(pa.speaking_seconds or 0 for pa in apps) or None,
            speaking=speaking,
            on_camera=on_camera,
        ))

    out.sort(key=lambda p: p.speaking_seconds or 0, reverse=True)
    return out


@router.get("/{id}/download")
async def download_media(id: str, db: AsyncSession = Depends(get_db)):
    from fastapi.responses import FileResponse
    result = await db.execute(select(MediaAsset).where(MediaAsset.id == id))
    asset = result.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media not found")
    src = asset.original_path if asset.original_path and os.path.exists(asset.original_path) else None
    if not src and asset.proxy_path and os.path.exists(asset.proxy_path):
        src = asset.proxy_path
    if not src:
        raise HTTPException(status_code=404, detail="No source file available")
    return FileResponse(
        src,
        media_type="application/octet-stream",
        filename=asset.filename or os.path.basename(src),
    )


@router.get("/{id}/stream")
async def stream_media(id: str, db: AsyncSession = Depends(get_db)):
    from fastapi.responses import FileResponse
    result = await db.execute(select(MediaAsset).where(MediaAsset.id == id))
    asset = result.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media not found")
    from .. import playback
    if playback.archive_asset(asset):
        import mimetypes
        path = playback.source(asset)
        mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        if mime.startswith("image/"):
            return FileResponse(path, media_type=mime, headers=playback.NO_STORE)
        # Do not silently serve a video-only Curator source. Clients negotiate
        # /playback first; non-HLS integrations get an actionable error.
        raise HTTPException(409, "Archive playback requires /playback and HLS")
    proxy = asset.proxy_path or asset.original_path
    if not proxy or not os.path.exists(proxy):
        raise HTTPException(status_code=404, detail="No streamable file available")
    return FileResponse(proxy, media_type="video/mp4")


@router.get("/{id}/playback")
async def playback_info(id: str, request: Request, db: AsyncSession = Depends(get_db)):
    from .. import playback
    import mimetypes
    asset = (await db.execute(select(MediaAsset).where(MediaAsset.id == id))).scalar_one_or_none()
    if not asset:
        raise HTTPException(404, "Media not found")
    info = {"type": "file", "url": f"/api/media/{id}/stream"}
    if playback.archive_asset(asset):
        mime = mimetypes.guess_type(str(playback.source(asset)))[0] or ""
        if mime.startswith("image/"):
            info["type"] = "image"
        else:
            _, duration, video, audio, sides = await playback.describe(asset, request)
            info = {"type": "hls", "url": f"/api/media/{id}/hls.m3u8",
                    "duration": duration, "hasVideo": video, "hasAudio": audio or bool(sides)}
    from fastapi.responses import JSONResponse
    return JSONResponse(info, headers=playback.NO_STORE)


@router.get("/{id}/hls.m3u8")
async def archive_playlist(id: str, request: Request, db: AsyncSession = Depends(get_db)):
    from .. import playback
    asset = (await db.execute(select(MediaAsset).where(MediaAsset.id == id))).scalar_one_or_none()
    if not asset or not playback.archive_asset(asset):
        raise HTTPException(404, "Archive playback unavailable")
    _, duration, _, _, _ = await playback.describe(asset, request)
    return Response(playback.playlist(duration), media_type="application/vnd.apple.mpegurl", headers=playback.NO_STORE)


@router.get("/{id}/segments/{number}.ts")
async def archive_segment(id: str, number: int, request: Request, db: AsyncSession = Depends(get_db)):
    from .. import playback
    asset = (await db.execute(select(MediaAsset).where(MediaAsset.id == id))).scalar_one_or_none()
    if not asset or not playback.archive_asset(asset):
        raise HTTPException(404, "Archive playback unavailable")
    if request.headers.get("range"):
        raise HTTPException(416, "Generated segments use time-based seeking, not byte ranges")
    return await playback.segment_response(asset, number, request)


@router.get("/{id}/frame")
async def get_media_frame(id: str, t: float = 0.0, db: AsyncSession = Depends(get_db)):
    import asyncio
    import subprocess
    from fastapi.responses import FileResponse
    result = await db.execute(select(MediaAsset).where(MediaAsset.id == id))
    asset = result.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media not found")
    src = asset.proxy_path or asset.original_path
    from .. import playback
    if playback.archive_asset(asset):
        import mimetypes
        src = str(playback.source(asset))
        mime = mimetypes.guess_type(src)[0] or ""
        if mime.startswith("audio/"):
            raise HTTPException(415, "Audio assets do not have video frames")
        if mime.startswith("image/"):
            return FileResponse(src, media_type=mime, headers=playback.NO_STORE)
    if not src or not os.path.exists(src):
        raise HTTPException(status_code=404, detail="No source file available")
    t = max(0.0, t)
    if asset.duration_seconds and t >= float(asset.duration_seconds):
        t = max(0.0, float(asset.duration_seconds) - 0.5)
    frames_dir = os.path.join(settings.thumbnails_dir, "frames")
    os.makedirs(frames_dir, exist_ok=True)
    out_path = os.path.join(frames_dir, f"{asset.id}_{t:.1f}.jpg")
    if not os.path.exists(out_path):
        tmp_path = f"{out_path}.{uuid.uuid4().hex[:8]}.tmp.jpg"
        cmd = [
            "ffmpeg", "-y", "-ss", f"{t:.3f}", "-i", src,
            "-frames:v", "1", "-vf", "scale=320:-2", "-q:v", "4",
            "-f", "image2", tmp_path,
        ]
        try:
            proc = await asyncio.to_thread(
                subprocess.run, cmd, capture_output=True, timeout=30
            )
        except subprocess.TimeoutExpired:
            raise HTTPException(status_code=404, detail="Frame extraction timed out")
        if proc.returncode != 0 or not os.path.exists(tmp_path):
            raise HTTPException(status_code=404, detail="Could not extract frame")
        os.replace(tmp_path, out_path)
    return FileResponse(
        out_path,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=86400"},
    )


# Keep in sync with services/worker/tasks/highlight.py — the preview must
# show exactly the windows the worker will render.
_HL_CLIP_SECONDS = 8.0
_HL_LEAD_IN_SECONDS = 1.0
_HL_MAX_CLIPS = 8


# Pace bounds the length of each key-moment clip window.
_HL_PACE_SECONDS = {"fast": 6.0, "normal": 8.0, "cinematic": 15.0}


def _highlight_windows(moments: list, duration: float,
                       max_clips: int = _HL_MAX_CLIPS,
                       clip_seconds: float = _HL_CLIP_SECONDS) -> list:
    times = []
    for m in moments:
        try:
            t = float(m.get("time")) if isinstance(m, dict) else float(m)
        except (TypeError, ValueError):
            continue
        if t < 0 or (duration > 0 and t >= duration):
            continue
        times.append(t)
    times.sort()
    windows = []
    for t in times[: max_clips * 2]:
        start = max(0.0, t - _HL_LEAD_IN_SECONDS)
        end = start + clip_seconds
        if duration > 0:
            end = min(end, duration)
        if end - start < 2.0:
            continue
        if windows and start < windows[-1][1]:
            prev_start, prev_end = windows[-1]
            windows[-1] = (prev_start, max(prev_end, end))
            continue
        windows.append((start, end))
        if len(windows) >= max_clips:
            break
    return windows


@router.get("/{id}/highlight/preview")
async def preview_highlight(id: str, max_clips: int = 8, pace: str = "normal",
                            db: AsyncSession = Depends(get_db)):
    """The exact clips a highlight reel render would cut, without rendering —
    same shape as Studio cut clips so the same preview player can play them."""
    result = await db.execute(select(MediaAsset).where(MediaAsset.id == id))
    asset = result.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media not found")
    if not asset.key_moments:
        raise HTTPException(
            status_code=400,
            detail="No key moments available — run AI analysis first",
        )
    duration = float(asset.duration_seconds or 0)
    moments = asset.key_moments or []
    windows = _highlight_windows(
        moments, duration,
        max_clips=max(1, min(int(max_clips), 20)),
        clip_seconds=_HL_PACE_SECONDS.get(pace, _HL_CLIP_SECONDS),
    )

    def _label(start: float, end: float):
        for m in moments:
            if isinstance(m, dict):
                try:
                    t = float(m.get("time"))
                except (TypeError, ValueError):
                    continue
                if start <= t <= end and (m.get("label") or m.get("description")):
                    return m.get("label") or m.get("description")
        return None

    clips = [
        {
            "media_id": asset.id,
            "filename": asset.filename,
            "start_time": round(s, 2),
            "end_time": round(e, 2),
            "snippet": _label(s, e),
        }
        for s, e in windows
    ]
    return {"clips": clips, "total_seconds": round(sum(e - s for s, e in windows), 2)}


@router.post("/{id}/highlight", response_model=ProcessingJobOut, status_code=202)
async def create_highlight(id: str, body: HighlightRenderIn | None = None,
                           db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(MediaAsset).where(MediaAsset.id == id))
    asset = result.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media not found")
    if not asset.key_moments:
        raise HTTPException(
            status_code=400,
            detail="No key moments available — run AI analysis first",
        )

    existing = (
        await db.execute(
            select(ProcessingJob).where(
                ProcessingJob.media_id == id,
                ProcessingJob.job_type == "highlight",
                ProcessingJob.status.in_(("pending", "running")),
            )
        )
    ).scalars().first()
    if existing:
        out = ProcessingJobOut.model_validate(existing)
        out.filename = asset.filename
        return out

    from .jobs import prune_finished_jobs
    await prune_finished_jobs(db, id, "highlight")
    job = ProcessingJob(media_id=id, job_type="highlight", status="pending", logs=[])
    db.add(job)
    await db.commit()
    await db.refresh(job)

    from ..worker_client import enqueue_job
    extra = {
        "preset": body.preset if body else "original",
        "burn_captions": bool(body.burn_captions) if body else False,
        "max_clips": body.max_clips if body else 8,
        "pace": body.pace if body else "normal",
    }
    if body and body.clips:
        import math
        duration = float(asset.duration_seconds or 0)
        validated = []
        for c in body.clips:
            s, e = float(c.start_time), float(c.end_time)
            if not (math.isfinite(s) and math.isfinite(e)) or s < 0 or e <= s:
                raise HTTPException(status_code=422, detail=f"Invalid clip window {c.start_time}–{c.end_time}")
            if duration > 0 and e > duration + 0.5:
                raise HTTPException(status_code=422, detail=f"Clip end {e}s exceeds asset duration {duration}s")
            if e - s < 0.5:
                raise HTTPException(status_code=422, detail="Clips must be at least 0.5s long")
            validated.append({"start_time": s, "end_time": e})
        extra["clips"] = validated
    await enqueue_job("highlight", id, job.id, extra=extra)

    out = ProcessingJobOut.model_validate(job)
    out.filename = asset.filename
    return out


@router.post("/{id}/creative", response_model=ProcessingJobOut, status_code=202)
async def create_creative_pass(id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(MediaAsset).where(MediaAsset.id == id))
    asset = result.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media not found")

    has_transcript = (
        await db.execute(
            select(func.count(TranscriptSegment.id)).where(TranscriptSegment.media_id == id)
        )
    ).scalar_one()
    if not has_transcript:
        raise HTTPException(
            status_code=400,
            detail="No transcript available — the creative pass needs a transcribed asset",
        )

    existing = (
        await db.execute(
            select(ProcessingJob).where(
                ProcessingJob.media_id == id,
                ProcessingJob.job_type == "creative",
                ProcessingJob.status.in_(("pending", "running")),
            )
        )
    ).scalars().first()
    if existing:
        out = ProcessingJobOut.model_validate(existing)
        out.filename = asset.filename
        return out

    from .jobs import prune_finished_jobs
    await prune_finished_jobs(db, id, "creative")
    job = ProcessingJob(media_id=id, job_type="creative", status="pending", logs=[])
    db.add(job)
    await db.commit()
    await db.refresh(job)

    from ..worker_client import enqueue_job
    await enqueue_job("creative", id, job.id)

    out = ProcessingJobOut.model_validate(job)
    out.filename = asset.filename
    return out


def _caption_ts(seconds: float, vtt: bool) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int((seconds % 1) * 1000)
    sep = "." if vtt else ","
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


@router.get("/{id}/captions", response_model=ClipExportResult)
async def get_captions(
    id: str, format: str = Query(...), lang: str | None = None, db: AsyncSession = Depends(get_db)
):
    fmt = format.lower()
    if fmt not in ("srt", "vtt"):
        raise HTTPException(status_code=400, detail="Format must be srt or vtt")

    asset = (await db.execute(select(MediaAsset).where(MediaAsset.id == id))).scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media not found")

    segments = (await db.execute(
        select(TranscriptSegment)
        .where(TranscriptSegment.media_id == id)
        .order_by(TranscriptSegment.start_time)
    )).scalars().all()
    if not segments:
        raise HTTPException(status_code=404, detail="No transcript available")

    vtt = fmt == "vtt"
    lines: list[str] = ["WEBVTT", ""] if vtt else []
    for i, s in enumerate(segments, 1):
        text = s.text
        if lang and s.translations and s.translations.get(lang):
            text = s.translations[lang]
        if not vtt:
            lines.append(str(i))
        lines.append(f"{_caption_ts(s.start_time, vtt)} --> {_caption_ts(s.end_time, vtt)}")
        # Speaker labels are internal metadata — captions carry dialogue only.
        lines.append(text)
        lines.append("")

    stem = os.path.splitext(asset.filename)[0]
    suffix = f".{lang}" if lang else ""
    return ClipExportResult(
        format=fmt, content="\n".join(lines), filename=f"{stem}{suffix}.{fmt}"
    )


_FILLER_TOKENS = {
    "um", "uh", "uhm", "erm", "er", "hmm", "hm", "mhm", "mm", "ah", "eh",
    "you know", "i mean", "like", "so", "well", "right", "okay", "ok", "yeah",
}


def _is_filler(text: str) -> bool:
    """True when a segment carries no content beyond filler words."""
    import re as _re
    words = [w for w in _re.sub(r"[^a-z' ]", " ", text.lower()).split() if w]
    if not words or len(words) > 4:
        return False
    return all(w in _FILLER_TOKENS for w in words)


@router.post("/{id}/tighten", response_model=TightenResult, status_code=201)
async def tighten_media(
    id: str, body: TightenInput | None = None, db: AsyncSession = Depends(get_db)
):
    body = body or TightenInput()
    threshold = max(0.3, float(body.silence_threshold))

    asset = (await db.execute(select(MediaAsset).where(MediaAsset.id == id))).scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media not found")

    segments = (await db.execute(
        select(TranscriptSegment)
        .where(TranscriptSegment.media_id == id)
        .order_by(TranscriptSegment.start_time)
    )).scalars().all()
    if not segments:
        raise HTTPException(status_code=404, detail="No transcript available")

    duration = float(asset.duration_seconds or segments[-1].end_time)
    cuts: list[TightenCut] = []
    kept: list[tuple[float, float]] = []  # merged keep windows
    cursor = 0.0

    for s in segments:
        start, end = float(s.start_time), float(s.end_time)
        if start - cursor >= threshold:
            cuts.append(TightenCut(start=cursor, end=start, reason="silence"))
        if body.remove_fillers and _is_filler(s.text or ""):
            cuts.append(TightenCut(start=start, end=end, reason="filler"))
            cursor = max(cursor, end)
            continue
        # Keep this segment: extend the previous keep window when contiguous.
        pad_start = max(cursor, start - 0.15)
        pad_end = min(duration, end + 0.15)
        if kept and pad_start - kept[-1][1] < threshold:
            kept[-1] = (kept[-1][0], pad_end)
        else:
            kept.append((pad_start, pad_end))
        cursor = max(cursor, end)

    if duration - cursor >= threshold:
        cuts.append(TightenCut(start=cursor, end=duration, reason="silence"))

    if not kept:
        raise HTTPException(status_code=400, detail="Nothing left after tightening")

    removed = sum(c.end - c.start for c in cuts)
    stem = os.path.splitext(asset.filename)[0]
    clip_list = ClipList(
        name=f"{stem} — tightened",
        description=(
            f"Auto-tightened cut: {len(cuts)} cuts, {removed:.1f}s removed "
            f"(silence ≥ {threshold:.2f}s{', fillers' if body.remove_fillers else ''})"
        ),
    )
    db.add(clip_list)
    await db.flush()
    for pos, (ks, ke) in enumerate(kept):
        db.add(Clip(
            clip_list_id=clip_list.id, media_id=id,
            start_time=round(ks, 2), end_time=round(ke, 2),
            label=f"Keep {pos + 1:02d}", position=pos,
        ))
    await db.commit()

    return TightenResult(
        media_id=id,
        clip_list_id=clip_list.id,
        kept_segments=len(kept),
        cuts=cuts,
        removed_seconds=round(removed, 2),
        original_duration=round(duration, 2),
    )


@router.post("/{id}/roughcut", response_model=ReelJobOut, status_code=202)
async def create_rough_cut(
    id: str, body: RoughCutInput | None = None, db: AsyncSession = Depends(get_db)
):
    body = body or RoughCutInput()
    if body.preset not in ("original", "vertical"):
        raise HTTPException(status_code=400, detail="Preset must be original or vertical")

    asset = (await db.execute(select(MediaAsset).where(MediaAsset.id == id))).scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media not found")

    suggestions = ((asset.creative or {}).get("clip_suggestions") or [])
    if not suggestions:
        raise HTTPException(
            status_code=409,
            detail="No creative clip suggestions yet — run the creative pass first",
        )

    clips = [
        {
            "media_id": id,
            "filename": asset.filename,
            "start_time": float(c["start"]),
            "end_time": float(c["end"]),
            "snippet": c.get("title") or c.get("quote"),
        }
        for c in sorted(suggestions, key=lambda c: float(c.get("start", 0)))
        if c.get("start") is not None and c.get("end") is not None
    ]
    if not clips:
        raise HTTPException(status_code=409, detail="Creative suggestions have no usable clips")

    from ..source_availability import require_sources
    await require_sources(db, [id])
    reel = ReelJob(
        prompt=f"Rough cut — {asset.filename}",
        media_id=id,
        preset=body.preset,
        burn_captions=body.burn_captions,
        clips=clips,
        status="pending",
    )
    db.add(reel)
    await db.commit()
    await db.refresh(reel)

    from ..worker_client import enqueue_reel
    await enqueue_reel(reel.id)

    from .reels import _to_out
    return _to_out(reel)


@router.post("/{id}/studio")
async def get_media_studio_session(id: str, db: AsyncSession = Depends(get_db)):
    """Find or create the per-asset Studio chat session.

    An asset session is a Project with status "asset" whose media pool is just
    this one asset. It reuses the entire Studio chat/cut machinery but is
    hidden from the Projects list.
    """
    from ..models import Project
    from .projects import _to_out as project_to_out

    asset = (await db.execute(select(MediaAsset).where(MediaAsset.id == id))).scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media not found")

    # Serialize concurrent opens for the same asset — read-then-insert would
    # otherwise race and split the chat/cut history across duplicate sessions.
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext('studio-session-' || :mid))"), {"mid": id})

    sessions = (await db.execute(
        select(Project).where(Project.status == "asset").order_by(Project.created_at)
    )).scalars().all()
    existing = next((p for p in sessions if (p.media_ids or []) == [id]), None)
    if existing is not None:
        return await project_to_out(existing, db)

    p = Project(
        id=str(uuid.uuid4()),
        name=f"Studio — {asset.filename}",
        status="asset",
        media_ids=[id],
    )
    db.add(p)
    await db.commit()
    await db.refresh(p)
    return await project_to_out(p, db)


_SOCIAL_BG_TASKS: set = set()


@router.post("/{id}/social", response_model=ProcessingJobOut, status_code=202)
async def create_social_analysis(
    id: str,
    force: bool = Query(False),
    db: AsyncSession = Depends(get_db),
):
    import asyncio
    from datetime import datetime
    from .. import social_analysis as sa

    result = await db.execute(select(MediaAsset).where(MediaAsset.id == id))
    asset = result.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media not found")

    segments = (
        await db.execute(
            select(TranscriptSegment)
            .where(TranscriptSegment.media_id == id)
            .order_by(TranscriptSegment.start_time)
        )
    ).scalars().all()
    has_transcript = len(segments) > 0
    if not has_transcript and not asset.synopsis:
        raise HTTPException(
            status_code=400,
            detail="No transcript or analysis available — process the media first",
        )

    existing = (
        await db.execute(
            select(ProcessingJob).where(
                ProcessingJob.media_id == id,
                ProcessingJob.job_type == "social",
                ProcessingJob.status.in_(("pending", "running")),
            )
        )
    ).scalars().first()
    if existing:
        out = ProcessingJobOut.model_validate(existing)
        out.filename = asset.filename
        return out

    try:
        active_provider = sa.provider()
    except ValueError as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    use_claude = active_provider == "claude"
    if use_claude and not has_transcript:
        raise HTTPException(
            status_code=400,
            detail="No transcript available — transcribe the video first",
        )
    if use_claude and not force:
        t_hash = sa.compute_transcript_hash(segments)
        saved = asset.social_analysis if isinstance(asset.social_analysis, dict) else None
        if saved and saved.get("transcript_hash") == t_hash and asset.social_scores:
            now = datetime.utcnow()
            job = ProcessingJob(
                media_id=id,
                job_type="social",
                status="success",
                progress=100.0,
                started_at=now,
                finished_at=now,
                logs=["Returned saved social analysis (transcript unchanged — 0 tokens spent)"],
                params={"provider": "claude", "cached": True, "transcript_hash": t_hash},
            )
            db.add(job)
            await db.commit()
            await db.refresh(job)
            out = ProcessingJobOut.model_validate(job)
            out.filename = asset.filename
            return out

    from .jobs import prune_finished_jobs
    await prune_finished_jobs(db, id, "social")
    job = ProcessingJob(
        media_id=id,
        job_type="social",
        status="pending",
        logs=[],
        params={"provider": "claude" if use_claude else "local", "force": force},
    )
    db.add(job)
    await db.commit()
    await db.refresh(job)

    if use_claude:
        task = asyncio.create_task(sa.run_claude_social_job(id, job.id))
        _SOCIAL_BG_TASKS.add(task)
        task.add_done_callback(_SOCIAL_BG_TASKS.discard)
    else:
        from ..worker_client import enqueue_job
        await enqueue_job("social", id, job.id)

    out = ProcessingJobOut.model_validate(job)
    out.filename = asset.filename
    return out


# Platform defaults for social cut rendering.
_SOCIAL_PLATFORM_DEFAULTS: dict[str, dict] = {
    "youtube": {"aspect": "16:9", "framing": "fit_blur", "burn_captions": False, "caption_style": "clean", "caption_position": "lower"},
    "instagram": {"aspect": "9:16", "framing": "follow_speaker", "burn_captions": True, "caption_style": "bold_outline", "caption_position": "lower"},
    "tiktok": {"aspect": "9:16", "framing": "follow_speaker", "burn_captions": True, "caption_style": "bold_outline", "caption_position": "lower"},
    "facebook": {"aspect": "4:5", "framing": "follow_speaker", "burn_captions": True, "caption_style": "bold_outline", "caption_position": "lower"},
    "x": {"aspect": "1:1", "framing": "follow_speaker", "burn_captions": True, "caption_style": "bold_outline", "caption_position": "lower"},
}


@router.get("/{id}/frame")
async def get_media_frame(
    id: str,
    t: float = Query(0.0, ge=0.0),
    db: AsyncSession = Depends(get_db),
):
    """Extract a single JPEG preview frame at timestamp t (seconds)."""
    import asyncio
    from fastapi.responses import Response

    result = await db.execute(select(MediaAsset).where(MediaAsset.id == id))
    asset = result.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media not found")

    src = None
    for cand in (asset.proxy_path, asset.original_path):
        if cand and os.path.exists(cand):
            src = cand
            break
    if not src:
        raise HTTPException(status_code=404, detail="No readable video source for frame preview")

    dur = float(asset.duration_seconds or 0.0)
    ts = max(0.0, min(float(t), max(0.0, dur - 0.1))) if dur > 0 else max(0.0, float(t))

    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-v", "error", "-nostdin",
        "-ss", f"{ts:.3f}", "-i", src,
        "-frames:v", "1", "-vf", "scale='min(960,iw)':-2",
        "-q:v", "4", "-f", "image2", "pipe:1",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=20)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise HTTPException(status_code=504, detail="Frame extraction timed out")

    if proc.returncode != 0 or not stdout:
        raise HTTPException(status_code=500, detail=f"Frame extraction failed: {stderr.decode(errors='ignore')[:200]}")

    return Response(
        content=stdout,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=300"},
    )


@router.post("/{id}/social/cuts", response_model=list[RenderJobOut], status_code=202)
async def create_social_cuts(
    id: str, body: SocialCutsRequestIn, db: AsyncSession = Depends(get_db)
):
    result = await db.execute(select(MediaAsset).where(MediaAsset.id == id))
    asset = result.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media not found")

    if body.platform is not None and body.platform not in _SOCIAL_PLATFORM_DEFAULTS:
        raise HTTPException(status_code=400, detail=f"Unknown platform: {body.platform}")

    duration = float(asset.duration_seconds or 0)
    saved_clips = (
        asset.social_analysis.get("clips")
        if isinstance(asset.social_analysis, dict) and isinstance(asset.social_analysis.get("clips"), list)
        else []
    )
    if not saved_clips:
        raise HTTPException(
            status_code=400,
            detail="No saved Claude clips — run Analyze Social Potential (or Re-analyze) first",
        )

    from .renders import _create_render, _mark_enqueue_failed, _to_out
    from ..worker_client import enqueue_render
    from ..source_availability import require_sources

    # Each planned item: (label, start, end, preset, burn_captions, options, needs_gpu)
    planned: list[tuple[str, float, float, str, bool, dict, bool]] = []

    if body.items:
        for item in body.items:
            start = max(0.0, float(item.start_time))
            end = float(item.end_time)
            if duration > 0:
                end = min(end, duration)
            if end - start < 2.0:
                continue
            platform = item.platform
            title = (item.title or "Clip").strip() or "Clip"
            label = f"{platform}: {title}" if platform else title
            preset = "vertical" if item.aspect in ("9:16", "4:5") else "original"
            options = {
                "platform": platform,
                "aspect": item.aspect,
                "framing": item.framing,
                "captions": {
                    "enabled": bool(item.burn_captions),
                    "style": item.caption_style,
                    "position": item.caption_position,
                },
            }
            needs_gpu = item.framing == "follow_speaker" and item.aspect != "16:9"
            planned.append((label[:200], start, end, preset, bool(item.burn_captions), options, needs_gpu))
        if not planned:
            raise HTTPException(status_code=400, detail="No valid clip windows in render request")
    else:
        wanted_ids = set(body.clip_ids) if body.clip_ids else None
        for clip in saved_clips:
            if not isinstance(clip, dict):
                continue
            cid = str(clip.get("id") or "")
            if wanted_ids is not None and cid not in wanted_ids:
                continue
            clip_platforms = [
                p for p in (clip.get("platforms") or [])
                if p in _SOCIAL_PLATFORM_DEFAULTS
            ]
            if body.platform is not None:
                if body.platform not in clip_platforms and wanted_ids is None:
                    continue
                target_platforms = [body.platform]
            else:
                target_platforms = clip_platforms or list(_SOCIAL_PLATFORM_DEFAULTS)

            p_ranges = clip.get("platform_ranges") if isinstance(clip.get("platform_ranges"), dict) else {}
            title = str(clip.get("title") or "Clip")
            for platform in target_platforms:
                rng = p_ranges.get(platform) if isinstance(p_ranges.get(platform), dict) else None
                try:
                    start = float(rng["start_time"] if rng else clip["start_time"])
                    end = float(rng["end_time"] if rng else clip["end_time"])
                except (KeyError, TypeError, ValueError):
                    continue
                start = max(0.0, start)
                if duration > 0:
                    end = min(end, duration)
                if end - start < 2.0:
                    continue
                spec = _SOCIAL_PLATFORM_DEFAULTS[platform]
                aspect = spec["aspect"]
                framing = spec["framing"]
                burn = bool(spec["burn_captions"])
                preset = "vertical" if aspect in ("9:16", "4:5") else "original"
                options = {
                    "platform": platform,
                    "aspect": aspect,
                    "framing": framing,
                    "captions": {
                        "enabled": burn,
                        "style": spec["caption_style"],
                        "position": spec["caption_position"],
                    },
                }
                needs_gpu = framing == "follow_speaker" and aspect != "16:9"
                planned.append((f"{platform}: {title}"[:200], start, end, preset, burn, options, needs_gpu))
        if not planned:
            raise HTTPException(
                status_code=400,
                detail="No saved clips match the selected clip/platform filter",
            )

    await require_sources(db, [id])
    created: list[tuple[RenderJob, bool]] = []
    for label, start, end, preset, burn_captions, options, needs_gpu in planned:
        r = await _create_render(
            db, id, start, end, preset, burn_captions,
            label=label, options=options,
        )
        created.append((r, needs_gpu))
    await db.commit()

    outs = []
    for r, needs_gpu in created:
        try:
            await enqueue_render(r.id, gpu=needs_gpu)
        except Exception as exc:
            await _mark_enqueue_failed(db, r, exc)
        outs.append(_to_out(r, asset.filename))
    return outs


SUPPORTED_TRANSLATION_LANGUAGES = {
    "en", "es", "fr", "de", "pt", "it", "nl", "ru", "ja", "ko", "zh", "ar", "hi",
}


@router.post("/{id}/translate", response_model=ProcessingJobOut, status_code=202)
async def create_translation(id: str, body: TranslateRequest, db: AsyncSession = Depends(get_db)):
    target = body.target_language.strip().lower()
    if target not in SUPPORTED_TRANSLATION_LANGUAGES:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported language '{target}'. Supported: {', '.join(sorted(SUPPORTED_TRANSLATION_LANGUAGES))}",
        )

    result = await db.execute(select(MediaAsset).where(MediaAsset.id == id))
    asset = result.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media not found")

    has_transcript = (
        await db.execute(
            select(func.count(TranscriptSegment.id)).where(TranscriptSegment.media_id == id)
        )
    ).scalar_one() > 0
    if not has_transcript:
        raise HTTPException(status_code=400, detail="No transcript available — process the media first")

    marker = f"Target language: {target}"
    active = (
        await db.execute(
            select(ProcessingJob).where(
                ProcessingJob.media_id == id,
                ProcessingJob.job_type == "translate",
                ProcessingJob.status.in_(("pending", "running")),
            )
        )
    ).scalars().all()
    existing = next((j for j in active if marker in (j.logs or [])), None)
    if existing:
        if existing.status == "pending":
            # Stuck "pending" usually means the queue message was lost
            # (worker restart/rebuild). Re-enqueue; the task is idempotent.
            from ..worker_client import enqueue_job
            await enqueue_job("translate", id, existing.id, extra={"target_language": target})
        out = ProcessingJobOut.model_validate(existing)
        out.filename = asset.filename
        return out

    from .jobs import prune_finished_jobs
    await prune_finished_jobs(db, id, "translate")
    job = ProcessingJob(
        media_id=id, job_type="translate", status="pending",
        logs=[f"Target language: {target}"],
        params={"target_language": target},
    )
    db.add(job)
    await db.commit()
    await db.refresh(job)

    from ..worker_client import enqueue_job
    await enqueue_job("translate", id, job.id, extra={"target_language": target})

    out = ProcessingJobOut.model_validate(job)
    out.filename = asset.filename
    return out


# Multilingual dubbing supports every language offered for translation.
SUPPORTED_DUB_LANGUAGES = SUPPORTED_TRANSLATION_LANGUAGES


@router.post("/{id}/dub", response_model=ProcessingJobOut, status_code=202)
async def create_dub(id: str, body: DubRequest, db: AsyncSession = Depends(get_db)):
    target = body.target_language.strip().lower()
    if target not in SUPPORTED_DUB_LANGUAGES:
        raise HTTPException(
            status_code=400,
            detail=f"Dubbing not supported for '{target}'. Supported: {', '.join(sorted(SUPPORTED_DUB_LANGUAGES))}",
        )

    result = await db.execute(select(MediaAsset).where(MediaAsset.id == id))
    asset = result.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media not found")

    if target not in (asset.translated_languages or []):
        raise HTTPException(
            status_code=400,
            detail=f"Transcript not translated to '{target}' yet — run translation first",
        )

    paused = (await db.execute(select(ProcessingJob).where(
        ProcessingJob.media_id == id, ProcessingJob.job_type == "dub",
        ProcessingJob.status == "needs_review",
        ProcessingJob.params["target_language"].astext == target,
    ))).scalars().first()
    if paused:
        raise HTTPException(409, "Review the blocked dubbing passages before generating another dub")
    marker = f"Target language: {target}"
    active = (
        await db.execute(
            select(ProcessingJob).where(
                ProcessingJob.media_id == id,
                ProcessingJob.job_type == "dub",
                ProcessingJob.status.in_(("pending", "running")),
            )
        )
    ).scalars().all()
    existing = next((j for j in active if marker in (j.logs or [])), None)
    if existing:
        if existing.status == "pending":
            # Stuck "pending" usually means the queue message was lost
            # (worker restart/rebuild). Re-enqueue; the task is idempotent.
            from ..worker_client import enqueue_job
            await enqueue_job(
                "dub", id, existing.id,
                extra={"target_language": target, "use_cloned_voices": bool(body.use_cloned_voices), "lip_sync": bool(body.lip_sync)},
            )
        out = ProcessingJobOut.model_validate(existing)
        out.filename = asset.filename
        return out

    from .jobs import prune_finished_jobs
    await prune_finished_jobs(db, id, "dub")
    job = ProcessingJob(
        media_id=id, job_type="dub", status="pending",
        logs=[f"Target language: {target}"],
        params={"target_language": target, "use_cloned_voices": bool(body.use_cloned_voices), "lip_sync": bool(body.lip_sync)},
    )
    db.add(job)
    await db.commit()
    await db.refresh(job)

    from ..worker_client import enqueue_job
    await enqueue_job("dub", id, job.id, extra={"target_language": target, "use_cloned_voices": bool(body.use_cloned_voices), "lip_sync": bool(body.lip_sync)})

    out = ProcessingJobOut.model_validate(job)
    out.filename = asset.filename
    return out


@router.get("/{id}/dub/{lang}/stream")
async def stream_dub(id: str, lang: str, download: bool = False,
                     db: AsyncSession = Depends(get_db)):
    """Standalone dubbed audio (M4A). ?download=true forces a file download."""
    from fastapi.responses import FileResponse
    result = await db.execute(select(MediaAsset).where(MediaAsset.id == id))
    asset = result.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media not found")
    lang = lang.strip().lower()
    if lang not in (asset.dubbed_languages or []):
        raise HTTPException(status_code=404, detail="No dubbed audio for this language")
    path = os.path.join(settings.artifacts_root, "dubs", f"{id}_{lang}.m4a")
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="Dubbed audio file missing")
    return FileResponse(
        path,
        media_type="audio/mp4",
        filename=f"dub_{lang}_{asset.filename.rsplit('.', 1)[0]}.m4a",
        content_disposition_type="attachment" if download else "inline",
    )


@router.get("/{id}/dub/{lang}/video")
async def stream_dub_video(id: str, lang: str, db: AsyncSession = Depends(get_db)):
    """Dubbed video (source video stream + dubbed audio track muxed)."""
    from fastapi.responses import FileResponse
    result = await db.execute(select(MediaAsset).where(MediaAsset.id == id))
    asset = result.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media not found")
    lang = lang.strip().lower()
    if lang not in (asset.dubbed_languages or []):
        raise HTTPException(status_code=404, detail="No dub for this language")
    path = os.path.join(settings.artifacts_root, "dubs", f"{id}_{lang}.mp4")
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="Dubbed video file missing — re-run dubbing to generate it")
    return FileResponse(
        path,
        media_type="video/mp4",
        filename=f"dub_{lang}_{asset.filename.rsplit('.', 1)[0]}.mp4",
        content_disposition_type="inline",
    )


@router.delete("/{id}/highlight", status_code=204)
async def delete_highlight(id: str, db: AsyncSession = Depends(get_db)):
    """Delete the generated highlight reel (file + reference)."""
    result = await db.execute(select(MediaAsset).where(MediaAsset.id == id))
    asset = result.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media not found")
    if not asset.highlight_url:
        raise HTTPException(status_code=404, detail="No highlight reel to delete")
    path = os.path.join(settings.artifacts_root, "reels", asset.highlight_url)
    if os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass
    asset.highlight_url = None
    db.add(asset)
    await db.commit()


@router.get("/{id}/highlight/stream")
async def stream_highlight(id: str, db: AsyncSession = Depends(get_db)):
    from fastapi.responses import FileResponse
    result = await db.execute(select(MediaAsset).where(MediaAsset.id == id))
    asset = result.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media not found")
    if not asset.highlight_url:
        raise HTTPException(status_code=404, detail="No highlight reel available")
    path = os.path.join(settings.artifacts_root, "reels", asset.highlight_url)
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="Highlight reel file missing")
    return FileResponse(
        path,
        media_type="video/mp4",
        filename=f"highlight_{asset.filename.rsplit('.', 1)[0]}.mp4",
        content_disposition_type="inline",
        # The reel is always written to the same filename, so a regenerated
        # reel would otherwise be masked by the browser's cached copy.
        headers={"Cache-Control": "no-store"},
    )


# ── Asset UX persistence helpers (Creative notes, shared clips, QC state/dict) ─

def _qc_show_key(filename: str | None) -> str:
    """Derive a stable show key from an episode filename (e.g. HD-TFRVB0007B -> hd-tfrvb)."""
    import re
    base = (filename or "").rsplit(".", 1)[0].strip()
    m = re.match(r"^([A-Za-z][A-Za-z0-9_-]{1,20}?)(?:[_-]?\d{2,}.*)?$", base)
    key = (m.group(1) if m else base[:16]).lower().strip("-_ ")
    return key or "global"


@router.patch("/{id}/creative-notes")
async def patch_creative_notes(
    id: str,
    body: dict,
    db: AsyncSession = Depends(get_db),
):
    """Persist per-note done/dismissed states inside asset.creative JSONB."""
    asset = (await db.execute(select(MediaAsset).where(MediaAsset.id == id))).scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media not found")
    creative = dict(asset.creative) if isinstance(asset.creative, dict) else {}
    raw_states = body.get("note_states")
    if not isinstance(raw_states, dict):
        raise HTTPException(status_code=422, detail="note_states must be an object")
    allowed = {"done", "dismissed", None, ""}
    states = dict(creative.get("note_states") or {})
    for k, v in raw_states.items():
        if v not in allowed:
            raise HTTPException(status_code=422, detail=f"Invalid note state: {v}")
        if not v:
            states.pop(str(k), None)
        else:
            states[str(k)] = v
    creative["note_states"] = states
    asset.creative = creative
    db.add(asset)
    await db.commit()
    return {"note_states": states}


@router.post("/{id}/social-clips")
async def add_social_clip(
    id: str,
    body: dict,
    db: AsyncSession = Depends(get_db),
):
    """Add a clip (e.g. from Creative Suggested Clips) to asset.social_analysis.clips."""
    asset = (await db.execute(select(MediaAsset).where(MediaAsset.id == id))).scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media not found")
    try:
        start_time = max(0.0, float(body["start_time"]))
        end_time = float(body["end_time"])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=422, detail="start_time and end_time are required")
    if end_time <= start_time:
        raise HTTPException(status_code=422, detail="end_time must exceed start_time")
    title = str(body.get("title") or "Clip").strip()[:120] or "Clip"
    hook = str(body.get("hook") or "").strip()[:240]
    raw_platforms = body.get("platforms")
    valid_p = {"youtube", "instagram", "x", "facebook", "tiktok"}
    platforms = [p for p in (raw_platforms if isinstance(raw_platforms, list) else []) if p in valid_p]
    if not platforms:
        platforms = ["youtube", "instagram"]

    sa = dict(asset.social_analysis) if isinstance(asset.social_analysis, dict) else {}
    clips = list(sa.get("clips") or [])
    for c in clips:
        if (
            isinstance(c, dict)
            and abs(float(c.get("start_time", -999)) - start_time) < 1.0
            and abs(float(c.get("end_time", -999)) - end_time) < 1.0
        ):
            return {"clip": c, "already_present": True, "clips": clips}

    clip = {
        "id": f"creative_{uuid.uuid4().hex[:8]}",
        "title": title,
        "hook": hook,
        "start_time": round(start_time, 2),
        "end_time": round(end_time, 2),
        "platforms": platforms,
        "source": "creative",
    }
    clips.append(clip)
    sa["clips"] = clips
    asset.social_analysis = sa
    db.add(asset)
    await db.commit()
    return {"clip": clip, "already_present": False, "clips": clips}


@router.patch("/{id}/qc-state")
async def patch_qc_state(
    id: str,
    body: dict,
    db: AsyncSession = Depends(get_db),
):
    """Persist per-issue QC review statuses inside asset.qc_flags JSONB."""
    asset = (await db.execute(select(MediaAsset).where(MediaAsset.id == id))).scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media not found")
    raw = body.get("issue_statuses")
    if not isinstance(raw, dict):
        raise HTTPException(status_code=422, detail="issue_statuses must be an object")
    allowed = {"open", "fixed", "intentional", "false_positive"}
    qc = dict(asset.qc_flags) if isinstance(asset.qc_flags, dict) else {}
    statuses = dict(qc.get("issue_statuses") or {})
    for k, v in raw.items():
        if v not in allowed:
            raise HTTPException(status_code=422, detail=f"Invalid QC status: {v}")
        if v == "open":
            statuses.pop(str(k), None)
        else:
            statuses[str(k)] = v
    qc["issue_statuses"] = statuses
    asset.qc_flags = qc
    db.add(asset)
    await db.commit()
    return {"issue_statuses": statuses}


@router.post("/{id}/qc-dictionary")
async def add_qc_dictionary_word(
    id: str,
    body: dict,
    db: AsyncSession = Depends(get_db),
):
    """Add a word to the show-level QC typo dictionary (skipped in future QC runs)."""
    from ..models import IdentitySetting
    asset = (await db.execute(select(MediaAsset).where(MediaAsset.id == id))).scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media not found")
    word = str(body.get("word") or "").strip()[:80]
    if not word:
        raise HTTPException(status_code=422, detail="word is required")
    show_key = _qc_show_key(asset.filename)
    setting_key = f"qc_dictionary:{show_key}"
    row = (await db.execute(select(IdentitySetting).where(IdentitySetting.key == setting_key))).scalar_one_or_none()
    words = list(row.value) if (row and isinstance(row.value, list)) else []
    if word.lower() not in {str(w).lower() for w in words}:
        words.append(word)
    if row is None:
        row = IdentitySetting(key=setting_key, value=words, updated_at=datetime.utcnow())
        db.add(row)
    else:
        row.value = words
        row.updated_at = datetime.utcnow()
        db.add(row)

    # Also mark matching typo(s) on this asset as false_positive immediately.
    qc = dict(asset.qc_flags) if isinstance(asset.qc_flags, dict) else {}
    statuses = dict(qc.get("issue_statuses") or {})
    for t in (qc.get("typos") or []):
        if isinstance(t, dict) and str(t.get("word") or "").lower() == word.lower():
            tkey = f"typo:{round(float(t.get('time', 0)), 2)}:{str(t.get('word') or '').lower()}"
            statuses[tkey] = "false_positive"
    qc["issue_statuses"] = statuses
    asset.qc_flags = qc
    db.add(asset)
    await db.commit()
    return {"show_key": show_key, "words": words, "issue_statuses": statuses}


@router.post("/{id}/qc-fix-embeddings", status_code=202)
async def qc_fix_embeddings(
    id: str,
    db: AsyncSession = Depends(get_db),
):
    """Queue visual_embed and then qc_editorial to fix missing scene embeddings."""
    asset = (await db.execute(select(MediaAsset).where(MediaAsset.id == id))).scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Media not found")
    from ..worker_client import enqueue_job
    embed_job = ProcessingJob(
        id=str(uuid.uuid4()),
        media_id=id,
        job_type="visual_embed",
        status="pending",
        progress=0.0,
        logs=["Queued from QC Fix & re-run (visual_embed -> qc_editorial)"],
    )
    qc_job = ProcessingJob(
        id=str(uuid.uuid4()),
        media_id=id,
        job_type="qc_editorial",
        status="pending",
        progress=0.0,
        logs=["Queued after visual_embed from QC Fix & re-run"],
    )
    db.add(embed_job)
    db.add(qc_job)
    await db.commit()
    await enqueue_job("visual_embed", id, embed_job.id, interactive=True)
    await enqueue_job("qc_editorial", id, qc_job.id, interactive=True)
    return {"embed_job_id": embed_job.id, "qc_job_id": qc_job.id}
