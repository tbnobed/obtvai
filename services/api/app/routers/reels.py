"""Prompt-based highlight reels across the library.

Segment selection happens here at request time (same embedding + Qdrant path
as semantic search, with an ilike fallback), so the worker only has to cut
and concatenate the chosen windows.
"""
import logging
import os
import re
import uuid
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc
from ..database import get_db
from .projects import touch_project
from ..models import ReelJob, MediaAsset, TranscriptSegment, Scene, Project
from ..schemas import ReelRequestIn, ReelJobOut, ReelClipOut, ReelFeedbackIn, HighlightRenderIn
from ..worker_client import enqueue_reel

router = APIRouter(prefix="/reels", tags=["reels"])

logger = logging.getLogger("obtv.reels")

_VALID_PRESETS = ("original", "vertical")
# Widen short transcript hits so clips don't feel like jump cuts.
_MIN_CLIP_SECONDS = 6.0
_MAX_CLIP_SECONDS = 30.0
_LEAD_IN_SECONDS = 1.0
# Long-form targets: cap individual clip length at 5 minutes, cap clip count at 500.
_MAX_CLIP_SECONDS_LONGFORM = 300.0
_MAX_CLIPS_HARD = 500
# Planning assumption when converting a runtime target into a clip count.
# Transcript hits average well under 10s once widened, so plan generously —
# the accumulation loop stops at the runtime target anyway.
_ASSUMED_CLIP_SECONDS = 8.0


def _to_out(r: ReelJob) -> ReelJobOut:
    return ReelJobOut(
        id=r.id,
        prompt=r.prompt,
        media_id=r.media_id,
        project_id=r.project_id,
        target_duration_seconds=r.target_duration_seconds,
        pace=r.pace,
        rating=r.rating,
        cut_version=r.cut_version,
        preset=r.preset,
        burn_captions=r.burn_captions,
        unreviewed=bool(r.unreviewed),
        clips=[ReelClipOut(**c) for c in (r.clips or [])],
        status=r.status,
        progress=r.progress or 0.0,
        output_url=f"/api/reels/{r.id}/download" if r.status == "success" and r.output_path else None,
        error_message=r.error_message,
        created_at=r.created_at,
        finished_at=r.finished_at,
    )


_SENT_END = re.compile(r"[.!?\u2026][\"')\]]*\s*$")


async def _expand_to_sentence(
    db: AsyncSession, seg: TranscriptSegment,
    max_back: float = 12.0, max_fwd: float = 20.0,
) -> tuple[float, float, str]:
    """Snap a transcript hit to complete-thought boundaries: walk backwards
    to the start of the sentence and forwards to its end, so clips don't
    start or stop mid-sentence. Extension is capped and stops at gaps
    (speaker pauses / different takes)."""
    rows = (await db.execute(
        select(TranscriptSegment)
        .where(
            TranscriptSegment.media_id == seg.media_id,
            TranscriptSegment.end_time >= seg.start_time - (max_back + 5.0),
            TranscriptSegment.start_time <= seg.end_time + (max_fwd + 5.0),
        )
        .order_by(TranscriptSegment.start_time)
    )).scalars().all()
    idx = next((i for i, r in enumerate(rows) if r.id == seg.id), None)
    if idx is None:
        return seg.start_time, seg.end_time, seg.text or ""
    start_i = idx
    while start_i > 0:
        prev = rows[start_i - 1]
        if _SENT_END.search((prev.text or "").strip()):
            break  # previous segment ends a sentence — ours starts one
        if (seg.start_time - prev.start_time > max_back
                or rows[start_i].start_time - prev.end_time > 2.0):
            break
        start_i -= 1
    end_i = idx
    while not _SENT_END.search((rows[end_i].text or "").strip()) and end_i + 1 < len(rows):
        nxt = rows[end_i + 1]
        if (nxt.end_time - seg.end_time > max_fwd
                or nxt.start_time - rows[end_i].end_time > 2.0):
            break
        end_i += 1
    text = " ".join((r.text or "").strip() for r in rows[start_i:end_i + 1] if r.text)
    return float(rows[start_i].start_time), float(rows[end_i].end_time), text


def _window(
    start: float, end: float, duration: float,
    max_clip_seconds: float = _MAX_CLIP_SECONDS,
) -> tuple[float, float]:
    """Widen a transcript hit into a watchable clip window."""
    s = max(0.0, float(start) - _LEAD_IN_SECONDS)
    e = float(end)
    if e - s < _MIN_CLIP_SECONDS:
        e = s + _MIN_CLIP_SECONDS
    if e - s > max_clip_seconds:
        e = s + max_clip_seconds
    if duration > 0:
        e = min(e, duration)
    return s, e


def _fill_to_target(clips: list[dict], target: float) -> None:
    """If the selected clips fall short of the runtime target, widen them
    around their moments — extending each clip's end in small rounds, bounded
    by the asset duration, the next clip in the same asset, and the per-clip
    longform cap — until the target is met or no headroom remains."""
    total = sum(c["end_time"] - c["start_time"] for c in clips)
    deficit = target - total
    if deficit <= 0.5:
        return
    ordered = sorted(clips, key=lambda c: (c["media_id"], c["start_time"]))
    step = 5.0
    progress = True
    while deficit > 0.5 and progress:
        progress = False
        for i, c in enumerate(ordered):
            if deficit <= 0.5:
                break
            limit = c["start_time"] + _MAX_CLIP_SECONDS_LONGFORM
            dur = c.get("_dur") or 0.0
            if dur > 0:
                limit = min(limit, dur)
            nxt = ordered[i + 1] if i + 1 < len(ordered) else None
            if nxt is not None and nxt["media_id"] == c["media_id"]:
                limit = min(limit, nxt["start_time"])
            room = limit - c["end_time"]
            if room <= 0.01:
                continue
            ext = min(step, room, deficit)
            c["end_time"] += ext
            deficit -= ext
            progress = True


def _merge_overlaps(clips: list[dict]) -> list[dict]:
    """Merge overlapping windows within the same asset, keep cross-asset order by score."""
    out: list[dict] = []
    for c in clips:
        merged = False
        for prev in out:
            if prev["media_id"] == c["media_id"] and not (
                c["start_time"] >= prev["end_time"] or c["end_time"] <= prev["start_time"]
            ):
                prev["start_time"] = min(prev["start_time"], c["start_time"])
                prev["end_time"] = max(prev["end_time"], c["end_time"])
                merged = True
                break
        if not merged:
            out.append(c)
    return out


async def _select_clips(
    prompt: str, max_clips: int, db: AsyncSession,
    media_id: str | None = None,
    media_ids: list[str] | None = None,
    target_duration: float | None = None,
) -> list[dict]:
    """Pick the best transcript moments for the prompt — across the whole
    library, within one asset (media_id), or within a media pool (media_ids).

    With a target_duration, keep adding clips by relevance until the total
    runtime reaches the target (or the material runs out)."""
    clips: list[dict] = []
    max_clip_seconds = _MAX_CLIP_SECONDS_LONGFORM if target_duration else _MAX_CLIP_SECONDS

    try:
        from ..services.embedding import get_text_embedding
        from ..services.qdrant_client import search_vectors

        vec = await get_text_embedding(prompt)
        vector_hits = await search_vectors(
            collection="transcripts", vector=vec,
            limit=min(max(max_clips * 3, 300 if target_duration else 0), 1500),
            media_id=media_id, media_ids=media_ids,
        )
        for hit in vector_hits:
            seg_id = hit.payload.get("segment_id")
            row = (await db.execute(
                select(TranscriptSegment, MediaAsset)
                .join(MediaAsset, TranscriptSegment.media_id == MediaAsset.id)
                .where(TranscriptSegment.id == seg_id)
            )).first()
            if not row:
                continue
            seg, asset = row
            xs, xe, xtext = await _expand_to_sentence(db, seg)
            s, e = _window(xs, xe, float(asset.duration_seconds or 0), max_clip_seconds)
            clips.append({
                "media_id": asset.id,
                "filename": asset.filename,
                "start_time": s,
                "end_time": e,
                "snippet": xtext or seg.text,
                "_score": float(hit.score),
                "_dur": float(asset.duration_seconds or 0),
            })
    except Exception:
        logger.exception("Vector search failed for reel prompt %r — falling back to text search", prompt)

    if not clips:
        q = (
            select(TranscriptSegment, MediaAsset)
            .join(MediaAsset, TranscriptSegment.media_id == MediaAsset.id)
            .where(TranscriptSegment.text.ilike(f"%{prompt}%"))
        )
        if media_id:
            q = q.where(TranscriptSegment.media_id == media_id)
        elif media_ids:
            q = q.where(TranscriptSegment.media_id.in_(media_ids))
        rows = (await db.execute(q.limit(min(max(max_clips * 3, 300 if target_duration else 0), 1500)))).all()
        for seg, asset in rows:
            s, e = _window(seg.start_time, seg.end_time, float(asset.duration_seconds or 0), max_clip_seconds)
            clips.append({
                "media_id": asset.id,
                "filename": asset.filename,
                "start_time": s,
                "end_time": e,
                "snippet": seg.text,
                "_score": 0.5,
                "_dur": float(asset.duration_seconds or 0),
            })

    clips.sort(key=lambda c: c["_score"], reverse=True)
    clips = _merge_overlaps(clips)
    if target_duration:
        # Accumulate best-first until the runtime target is met.
        selected: list[dict] = []
        total = 0.0
        for c in clips:
            if len(selected) >= max_clips:
                break
            selected.append(c)
            total += c["end_time"] - c["start_time"]
            if total >= target_duration:
                break
        clips = selected
        # Material ran out (or clips were shorter than planned) — widen the
        # picked windows so the reel still reaches the requested runtime.
        _fill_to_target(clips, target_duration)
    else:
        clips = clips[:max_clips]
    for c in clips:
        c.pop("_score", None)
        c.pop("_dur", None)
    # Story order: keep assets grouped and windows chronological within each.
    clips.sort(key=lambda c: (c["media_id"], c["start_time"]))

    await _attach_thumbnails(clips, db)
    return clips


async def _attach_thumbnails(clips: list[dict], db: AsyncSession) -> None:
    """Attach a preview frame to each clip: the scene covering (or nearest
    before) the clip start, falling back to the asset poster thumbnail."""
    for c in clips:
        thumb = None
        try:
            scene = (await db.execute(
                select(Scene)
                .where(Scene.media_id == c["media_id"], Scene.start_time <= c["start_time"])
                .order_by(Scene.start_time.desc())
                .limit(1)
            )).scalar_one_or_none()
            if scene is not None and scene.thumbnail_url:
                thumb = scene.thumbnail_url
            if not thumb:
                asset = (await db.execute(
                    select(MediaAsset).where(MediaAsset.id == c["media_id"])
                )).scalar_one_or_none()
                thumb = asset.thumbnail_url if asset is not None else None
        except Exception:
            logger.exception("Failed to attach thumbnail for reel clip %s", c["media_id"])
        c["thumbnail_url"] = thumb


async def _backfill_thumbnails(r: ReelJob, db: AsyncSession) -> None:
    """Reels created before clip previews existed have no thumbnail_url on
    their clips — attach and persist them once, on read."""
    clips = r.clips or []
    if not clips or all(c.get("thumbnail_url") for c in clips):
        return
    try:
        clips = [dict(c) for c in clips]
        await _attach_thumbnails(clips, db)
        r.clips = clips
        db.add(r)
        await db.commit()
    except Exception:
        logger.exception("Thumbnail backfill failed for reel %s", r.id)
        await db.rollback()


@router.get("", response_model=list[ReelJobOut])
async def list_reels(
    limit: int = 100, media_id: str | None = None, project_id: str | None = None,
    db: AsyncSession = Depends(get_db)
):
    q = select(ReelJob).order_by(desc(ReelJob.created_at))
    if media_id:
        q = q.where(ReelJob.media_id == media_id)
    if project_id:
        q = q.where(ReelJob.project_id == project_id)
    rows = (await db.execute(q.limit(min(max(limit, 1), 500)))).scalars().all()
    for r in rows:
        await _backfill_thumbnails(r, db)
    return [_to_out(r) for r in rows]


@router.post("", response_model=ReelJobOut, status_code=202)
async def create_reel(body: ReelRequestIn, db: AsyncSession = Depends(get_db)):
    prompt = body.prompt.strip()
    if len(prompt) < 3:
        raise HTTPException(status_code=400, detail="Prompt is too short")
    if body.preset not in _VALID_PRESETS:
        raise HTTPException(status_code=400, detail="Preset must be original or vertical")
    # Project rule: work created inside a project inherits its target run time
    # unless the request sets an explicit duration.
    target = body.target_duration_seconds
    if target is None and body.project_id:
        proj_target = (await db.execute(
            select(Project.target_runtime_seconds).where(Project.id == body.project_id)
        )).scalar_one_or_none()
        if proj_target:
            target = min(max(float(proj_target), 30.0), 14400.0)

    if target:
        # Derive the clip budget from the runtime goal.
        import math
        max_clips = min(
            max(math.ceil(target / _ASSUMED_CLIP_SECONDS), 3),
            _MAX_CLIPS_HARD,
        )
    else:
        max_clips = min(max(body.max_clips, 1), _MAX_CLIPS_HARD)

    if body.media_id:
        asset = (await db.execute(
            select(MediaAsset).where(MediaAsset.id == body.media_id)
        )).scalar_one_or_none()
        if not asset:
            raise HTTPException(status_code=404, detail="Media asset not found")

    media_ids = body.media_ids if body.media_ids else None
    clips = await _select_clips(
        prompt, max_clips, db,
        media_id=body.media_id,
        media_ids=None if body.media_id else media_ids,
        target_duration=target,
    )
    if not clips:
        raise HTTPException(
            status_code=404,
            detail=(
                "No moments in this video match that prompt — try different wording"
                if body.media_id
                else "No moments in the library match that prompt — try different wording"
            ),
        )

    r = ReelJob(
        id=str(uuid.uuid4()),
        prompt=prompt,
        media_id=body.media_id,
        project_id=body.project_id,
        target_duration_seconds=target,
        pace=body.pace,
        preset=body.preset,
        burn_captions=body.burn_captions,
        clips=clips,
        # Snapshot the pre-curation candidates so we can tell what the LLM
        # kept vs re-cut when this reel is rated and used as a reference.
        candidate_clips=clips,
        # Dry run starts as "selecting": the worker runs the full LLM curation
        # + pace pass and flips it to "draft" for the user to review.
        status="selecting" if body.dry_run else "pending",
        progress=0.0,
        created_at=datetime.utcnow(),
    )
    db.add(r)
    await touch_project(db, r.project_id)
    await db.commit()

    try:
        await enqueue_reel(r.id, select_only=body.dry_run)
    except Exception as exc:
        await db.rollback()
        r.status = "error"
        r.error_message = f"Failed to enqueue reel task: {exc}"
        r.finished_at = datetime.utcnow()
        db.add(r)
        await db.commit()
        raise HTTPException(status_code=503, detail="Queue unavailable — reel could not be started")
    return _to_out(r)


@router.get("/{id}", response_model=ReelJobOut)
async def get_reel(id: str, db: AsyncSession = Depends(get_db)):
    r = (await db.execute(select(ReelJob).where(ReelJob.id == id))).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Reel not found")
    await _backfill_thumbnails(r, db)
    return _to_out(r)


@router.post("/{id}/feedback", response_model=ReelJobOut)
async def rate_reel(id: str, body: ReelFeedbackIn, db: AsyncSession = Depends(get_db)):
    r = (await db.execute(select(ReelJob).where(ReelJob.id == id))).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Reel not found")
    if r.status != "success":
        raise HTTPException(status_code=409, detail="Only finished reels can be rated")
    r.rating = body.rating
    db.add(r)
    await db.commit()
    await db.refresh(r)
    return _to_out(r)


@router.post("/{id}/render", response_model=ReelJobOut, status_code=202)
async def render_reel(id: str, body: HighlightRenderIn | None = None,
                      db: AsyncSession = Depends(get_db)):
    """Render a draft reel, optionally with a user-curated clip list."""
    r = (await db.execute(select(ReelJob).where(ReelJob.id == id))).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Reel not found")
    if r.status in ("pending", "running"):
        raise HTTPException(status_code=409, detail="Reel is already rendering")

    if body and body.clips:
        import math
        curated = []
        existing = {(round(float(c.get("start_time", -1)), 2), round(float(c.get("end_time", -1)), 2), c.get("media_id")): c
                    for c in (r.clips or [])}
        for c in body.clips:
            s, e = float(c.start_time), float(c.end_time)
            if not (math.isfinite(s) and math.isfinite(e)) or s < 0 or e - s < 0.5:
                raise HTTPException(status_code=422, detail=f"Invalid clip window {c.start_time}–{c.end_time}")
            base = existing.get((round(s, 2), round(e, 2), c.media_id))
            curated.append(dict(base) if base else {
                "media_id": c.media_id,
                "filename": c.filename,
                "start_time": s,
                "end_time": e,
                "snippet": c.snippet,
                "thumbnail_url": c.thumbnail_url,
            })
        if not curated:
            raise HTTPException(status_code=422, detail="Clip list is empty")
        from ..source_availability import require_sources
        await require_sources(db, [c["media_id"] for c in curated])
        r.clips = curated

    else:
        from ..source_availability import require_sources
        await require_sources(db, [c["media_id"] for c in (r.clips or [])])

    r.status = "pending"
    r.progress = 0.0
    r.error_message = None
    r.finished_at = None
    db.add(r)
    await db.commit()

    try:
        # The clip list was reviewed and approved in the preview — render it
        # verbatim, without re-running LLM curation or pace splitting.
        await enqueue_reel(r.id, skip_curation=True)
    except Exception as exc:
        r.status = "error"
        r.error_message = f"Failed to enqueue reel task: {exc}"
        r.finished_at = datetime.utcnow()
        db.add(r)
        await db.commit()
        raise HTTPException(status_code=503, detail="Queue unavailable — reel could not be started")
    return _to_out(r)


@router.delete("/{id}", status_code=204)
async def delete_reel(id: str, db: AsyncSession = Depends(get_db)):
    r = (await db.execute(select(ReelJob).where(ReelJob.id == id))).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Reel not found")
    if r.output_path and os.path.exists(r.output_path):
        try:
            os.remove(r.output_path)
        except OSError:
            pass
    await db.delete(r)
    await db.commit()


@router.get("/{id}/download")
async def download_reel(id: str, request: Request, db: AsyncSession = Depends(get_db)):
    r = (await db.execute(select(ReelJob).where(ReelJob.id == id))).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail="Reel not found")
    if r.status != "success" or not r.output_path or not os.path.exists(r.output_path):
        raise HTTPException(status_code=404, detail="Reel output not available")

    # Byte-range support so the browser <video> player can seek.
    range_header = request.headers.get("range")
    if range_header:
        file_size = os.path.getsize(r.output_path)
        m = re.match(r"bytes=(\d*)-(\d*)$", range_header.strip())
        if m:
            start_s, end_s = m.groups()
            start = int(start_s) if start_s else 0
            end = int(end_s) if end_s else file_size - 1
            end = min(end, file_size - 1)
            if start <= end:
                length = end - start + 1

                def _iter(path: str, offset: int, remaining: int, chunk: int = 1024 * 1024):
                    with open(path, "rb") as f:
                        f.seek(offset)
                        while remaining > 0:
                            data = f.read(min(chunk, remaining))
                            if not data:
                                break
                            remaining -= len(data)
                            yield data

                return StreamingResponse(
                    _iter(r.output_path, start, length),
                    status_code=206,
                    media_type="video/mp4",
                    headers={
                        "Content-Range": f"bytes {start}-{end}/{file_size}",
                        "Accept-Ranges": "bytes",
                        "Content-Length": str(length),
                    },
                )

    safe = "".join(ch if ch.isalnum() else "_" for ch in r.prompt[:40]).strip("_") or "reel"
    return FileResponse(
        r.output_path,
        media_type="video/mp4",
        filename=f"reel_{safe}_{r.id[:8]}.mp4",
        headers={"Accept-Ranges": "bytes"},
    )
