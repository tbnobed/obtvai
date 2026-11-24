import logging
import re
import time
import uuid
from datetime import datetime
from fastapi import APIRouter, Depends, Request, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc, func as sa_func, text, literal, or_
from ..database import get_db
from ..auth import current_user
from ..models import MediaAsset, TranscriptSegment, Scene, SearchHistory, Person, PersonAppearance, SavedSearch
from ..schemas import (
    SearchQuery, SearchResponse, SearchResultOut, SearchHistoryItemOut,
    ScriptMatchRequest, ScriptMatchLineOut, ScriptMatchResponse,
    ReanalyzeOut, SimilarMomentQuery, SavedSearchCreate, SavedSearchOut,
    EmotionFacetOut, EmotionMomentOut, EmotionMomentsOut,
    SentimentAssetOut, SentimentOverviewOut,
)
from ..config import settings
from ..search_relevance import DIRECT_TYPES, MIN_RELATED_SCORE, allows_related, has_literal, related_is_useful, word_pattern
from ..search_runtime import bounded_search
from ..search_previews import unusable_previews

router = APIRouter(prefix="/search", tags=["search"])
logger = logging.getLogger("obtv.search")

# Vision text->image cosine scores live in a much lower band than
# sentence-transformer text-text scores (~0.3-0.6). Sorting the merged list by
# raw score buries every visual hit below the transcript hits, so visual
# results never survive the top-N cut. Rescale vision scores into a comparable
# 0-1 band before merging. The band is model-family specific:
# - CLIP: matches land ~0.15-0.35
# - SigLIP/SigLIP-2 (sigmoid-trained, no softmax calibration): cosine sims are
#   lower overall — non-matches sit near 0, good matches ~0.05-0.25.
if "siglip" in settings.vision_model.lower():
    _CLIP_SCORE_FLOOR = 0.02
    _CLIP_SCORE_CEIL = 0.22
else:
    _CLIP_SCORE_FLOOR = 0.15
    _CLIP_SCORE_CEIL = 0.35
# Below this rescaled score a visual hit is essentially noise — the vision
# model assigns ~floor-level similarity to *everything*, including black
# frames, so weak hits must be dropped rather than shown.
_MIN_VISUAL_SCORE = 0.25
# Small/background objects ("soda can on the desk") legitimately score well
# below _MIN_VISUAL_SCORE — the object covers a tiny part of the frame. When
# the user *explicitly* asked for visual search and nothing clears the main
# bar, surface the best few hits above this lower noise floor rather than
# returning a hard zero.
_MIN_VISUAL_SCORE_RELAXED = 0.10
_RELAXED_VISUAL_LIMIT = 24
# First-pass cap on visual scenes from a single asset: broadcast footage has
# many near-identical shots, and without a cap one file's duplicates push
# every other asset's valid match past the result limit.
_MAX_VISUAL_PER_ASSET = 3


def _rescale_clip_score(score: float) -> float:
    span = _CLIP_SCORE_CEIL - _CLIP_SCORE_FLOOR
    return max(0.0, min(1.0, (score - _CLIP_SCORE_FLOOR) / span))


def _is_black_thumbnail(thumbnail_url: str | None) -> bool:
    """Query-time guard against black/uniform scenes that were embedded before
    the worker learned to skip them (legacy vectors persist in Qdrant)."""
    if not thumbnail_url:
        return False
    import os
    path = os.path.join(settings.thumbnails_dir, os.path.basename(thumbnail_url))
    if not os.path.exists(path):
        return False
    try:
        from PIL import Image
        import numpy as np
        with Image.open(path) as img:
            arr = np.asarray(img.convert("RGB").resize((64, 64)))
        return bool(arr.mean() < 10 or arr.std() < 5)
    except Exception:
        return False


def _search_asset_scope(body: SearchQuery):
    """SQL scope shared by all branches; never pass an empty ID set to Qdrant."""
    clauses = []
    if body.media_id is not None:
        clauses.append(MediaAsset.id == body.media_id)
    if body.media_ids is not None:
        clauses.append(MediaAsset.id.in_(body.media_ids))
    if body.editorial_role:
        clauses.append(sa_func.coalesce(MediaAsset.editorial_role, "unclassified") == body.editorial_role)
    if body.status:
        clauses.append(MediaAsset.status == body.status)
    if body.folder == "root":
        clauses.append(MediaAsset.folder_id.is_(None))
    elif body.folder:
        clauses.append(MediaAsset.folder_id == body.folder)
    if body.person:
        clauses.append(MediaAsset.id.in_(
            select(PersonAppearance.media_id).where(PersonAppearance.person_id == body.person)
        ))
    if body.topic and body.topic.strip():
        from ..topic_norm import normalize_topic_key
        clauses.append(text(
            "EXISTS (SELECT 1 FROM jsonb_array_elements_text(media_assets.topics) AS t(v) "
            "WHERE trim(regexp_replace(regexp_replace(lower(t.v), '[_-]+', ' ', 'g'), "
            "'\\s+', ' ', 'g')) = :topic_key)"
        ).bindparams(topic_key=normalize_topic_key(body.topic)))
    if body.media_type in ("images", "hide_images"):
        from ..media_filter import image_asset_condition
        from ..catalog_models import CatalogAsset
        image = image_asset_condition(MediaAsset, CatalogAsset)
        clauses.append(image if body.media_type == "images" else ~image)
    return clauses


def _literal_needle(value: str) -> str:
    """Escape LIKE metacharacters: search terms are literal substrings."""
    return "%" + value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


@router.post("", response_model=SearchResponse)
@bounded_search
async def semantic_search(body: SearchQuery, db: AsyncSession = Depends(get_db), request: Request = None):
    t0 = time.time()
    if body.workspace_id or body.collection_id:
        from .editorial import resolve_scope
        scoped_ids, _ = await resolve_scope(db, current_user(request), body.workspace_id, body.collection_id)
        if scoped_ids is not None:
            allowed = set(scoped_ids)
            body = body.model_copy(update={
                "media_ids": [id for id in body.media_ids if id in allowed] if body.media_ids is not None else scoped_ids,
            })
    results: list[SearchResultOut] = []
    scope = _search_asset_scope(body)
    limit = max(1, min(body.limit, 500))

    # Quoted queries ("israeli flag") mean the exact phrase: transcript
    # matching becomes a literal substring search, and the visual query is
    # embedded without the quote marks.
    phrase_m = re.match(r'^\s*["“\']\s*(.+?)\s*["”\']\s*$', body.query or "")
    exact_phrase = phrase_m.group(1) if phrase_m else None
    query_text = exact_phrase or body.query

    if body.media_ids == []:
        return await _finish_search(body, db, results, t0, limit)

    # Person-identity search: CLIP/SigLIP embeds the query as generic visual
    # concepts — it has no idea who a specific named person is. Identities live
    # in the People system, so when the query names a known person, surface
    # their identified appearances directly instead of relying on the vision
    # model to guess from pixels.
    person_media_ids: set[str] = set()
    q_norm = query_text.strip().lower()
    if q_norm and body.search_type in ("person", "combined"):
        people_q = await db.execute(select(Person).where(or_(
            sa_func.lower(Person.display_name) == q_norm,
            literal(q_norm).contains(sa_func.lower(Person.display_name)),
        )).limit(limit))
        matched = [
            p for p in people_q.scalars().all()
            if p.display_name and (
                p.display_name.lower() == q_norm or p.display_name.lower() in q_norm
            )
        ]
        for person in matched:
            app_q = await db.execute(
                select(PersonAppearance, MediaAsset)
                .join(MediaAsset, PersonAppearance.media_id == MediaAsset.id)
                .where(PersonAppearance.person_id == person.id, *scope)
                .limit(limit)
            )
            for appearance, asset in app_q.all():
                if asset.id in person_media_ids:
                    continue
                person_media_ids.add(asset.id)
                start = appearance.first_spoken_at or 0.0
                # Prefer a scene frame near where the person first appears
                # over the asset's generic poster thumbnail.
                scene_q = await db.execute(
                    select(Scene)
                    .where(Scene.media_id == asset.id, Scene.start_time <= start + 2.0)
                    .order_by(desc(Scene.start_time))
                    .limit(1)
                )
                scene = scene_q.scalar_one_or_none()
                thumb = None
                if scene and scene.thumbnail_url and scene.thumbnail_url not in await unusable_previews(
                    [scene.thumbnail_url], _is_black_thumbnail
                ):
                    thumb = scene.thumbnail_url
                mins = int((appearance.speaking_seconds or 0) // 60)
                snippet = f"{person.display_name} identified in this asset"
                if mins:
                    snippet += f" · speaks for {mins} min"
                results.append(SearchResultOut(
                    media_id=asset.id,
                    filename=asset.filename,
                    thumbnail_url=thumb or asset.thumbnail_url,
                    start_time=start,
                    end_time=start + (appearance.speaking_seconds or 0.0),
                    score=1.0,
                    match_type="person",
                    snippet=snippet,
                ))

    if body.search_type in ("filename", "combined") and query_text.strip():
        needle = _literal_needle(query_text.strip())
        cond = MediaAsset.filename.ilike(needle, escape="\\") | MediaAsset.original_path.ilike(needle, escape="\\")
        assets = (await db.execute(
            select(MediaAsset).where(*scope, cond)
            .order_by(MediaAsset.filename).limit(limit)
        )).scalars().all()
        for asset in assets:
            results.append(SearchResultOut(
                media_id=asset.id, filename=asset.filename,
                thumbnail_url=asset.thumbnail_url, start_time=0.0,
                end_time=0.0, score=0.95, match_type="filename",
                snippet=(asset.original_path if asset.original_path
                         and query_text.strip().lower() not in asset.filename.lower()
                         and query_text.strip().lower() in asset.original_path.lower()
                         else asset.filename),
            ))

    if body.search_type in ("filename", "person"):
        return await _finish_search(body, db, results, t0, limit)

    # Exact transcript matches are SQL-only; embedding outages cannot suppress
    # them. They retain the same scope as vector hydration and fallback.
    literal_segments = set()
    if query_text.strip() and body.search_type in ("transcript", "combined"):
        condition = (
            TranscriptSegment.text.ilike(_literal_needle(exact_phrase), escape="\\")
            if exact_phrase else TranscriptSegment.text.op("~*")(word_pattern(query_text))
        )
        q = select(TranscriptSegment, MediaAsset).join(
            MediaAsset, TranscriptSegment.media_id == MediaAsset.id
        ).where(condition, *scope)
        q = q.order_by(MediaAsset.filename, TranscriptSegment.start_time).limit(limit)
        for seg, asset in (await db.execute(q)).all():
            literal_segments.add(seg.id)
            results.append(SearchResultOut(
                media_id=asset.id,
                filename=asset.filename,
                thumbnail_url=asset.thumbnail_url,
                start_time=seg.start_time,
                end_time=seg.end_time,
                score=1.0,
                match_type="transcript",
                snippet=seg.text,
            ))

    try:
        from ..services.embedding import get_text_embedding, get_clip_text_embedding
        from ..services.qdrant_client import search_vectors

        if not exact_phrase and allows_related(query_text) and body.search_type in ("transcript", "combined"):
            query_embedding = await get_text_embedding(query_text)
            transcript_hits = await search_vectors(
                collection="transcripts",
                vector=query_embedding,
                limit=limit,
                media_id=body.media_id,
                media_ids=body.media_ids,
            )
            for hit in transcript_hits:
                seg_id = hit.payload.get("segment_id")
                if seg_id in literal_segments or hit.score < MIN_RELATED_SCORE:
                    continue
                seg_q = await db.execute(
                    select(TranscriptSegment, MediaAsset)
                    .join(MediaAsset, TranscriptSegment.media_id == MediaAsset.id)
                    .where(TranscriptSegment.id == seg_id, *scope)
                )
                row = seg_q.first()
                if row:
                    seg, asset = row
                    if not related_is_useful(hit.score, seg.text):
                        continue
                    direct = has_literal(seg.text, query_text)
                    results.append(SearchResultOut(
                        media_id=asset.id,
                        filename=asset.filename,
                        thumbnail_url=asset.thumbnail_url,
                        start_time=seg.start_time,
                        end_time=seg.end_time,
                        score=1.0 if direct else min(hit.score, 0.89),
                        match_type="transcript" if direct else "transcript_related",
                        snippet=seg.text,
                    ))

        if body.search_type in ("visual", "combined"):
            # Visual search must query in CLIP space, not sentence-transformer space.
            # CLIP was trained on captioned photos — "a photo of a watch" retrieves
            # far better than the bare word "watch".
            # Prompt ensembling: a single caption template biases retrieval
            # toward one framing of the concept (close-up product shots).
            # Embedding several phrasings and keeping each scene's best score
            # catches the same object in context — held, on a podium, in the
            # background — which a lone "a photo of X" query misses.
            prompts = [
                f"a photo of {query_text}",
                f"a close-up photo of a {query_text}",
                f"a photo of a person with a {query_text}",
                f"a scene showing {query_text}",
            ]
            fetch_limit = min(max(limit * 5, 50), 1000)
            # Fetch well past the requested limit: broadcast footage is full of
            # near-duplicate scenes (e.g. 20 shots of the same flags), and a
            # shallow fetch lets one asset crowd every other match out of the
            # candidate pool before diversity capping can help.
            best_hits: dict = {}
            for prompt in prompts:
                clip_query_embedding = await get_clip_text_embedding(prompt)
                for hit in await search_vectors(
                    collection="scenes",
                    vector=clip_query_embedding,
                    limit=fetch_limit,
                    media_id=body.media_id,
                    media_ids=body.media_ids,
                ):
                    sid = hit.payload.get("scene_id")
                    prev = best_hits.get(sid)
                    if prev is None or hit.score > prev.score:
                        best_hits[sid] = hit
            visual_hits = sorted(best_hits.values(), key=lambda h: h.score, reverse=True)[:500]
            # Bulk-load every candidate scene in ONE query. The previous
            # per-hit SELECT ran sequentially for every hit (up to 4 prompts
            # x 1000 hits after dense frame sampling) and dominated search
            # latency.
            scene_ids = [h.payload.get("scene_id") for h in visual_hits if h.payload.get("scene_id")]
            scenes_by_id: dict = {}
            if scene_ids:
                rows_bulk = (await db.execute(
                    select(Scene, MediaAsset)
                    .join(MediaAsset, Scene.media_id == MediaAsset.id)
                    .where(Scene.id.in_(scene_ids), *scope)
                )).all()
                scenes_by_id = {sc.id: (sc, ma) for sc, ma in rows_bulk}
            bad_previews = await unusable_previews(
                [scenes_by_id[h.payload.get("scene_id")][0].thumbnail_url
                 for h in visual_hits if h.payload.get("scene_id") in scenes_by_id],
                _is_black_thumbnail,
            )
            visual_candidates: list[tuple[float, SearchResultOut]] = []
            for hit in visual_hits:
                scene_id = hit.payload.get("scene_id")
                row = scenes_by_id.get(scene_id)
                if row:
                    scene, asset = row
                    rescaled = _rescale_clip_score(hit.score)
                    # Single-asset searches keep even weak candidates: the
                    # pool is tiny and the user explicitly asked about THIS
                    # file, so a best-effort ranked list beats "0 results"
                    # (small objects like a mic score well below the floor).
                    floor = 0.02 if body.media_id else _MIN_VISUAL_SCORE_RELAXED
                    if rescaled < floor:
                        continue
                    if scene.thumbnail_url and scene.thumbnail_url in bad_previews:
                        continue
                    # Densely-sampled frame vectors carry the exact frame time —
                    # point the result at that moment instead of the whole scene.
                    ft = hit.payload.get("frame_time")
                    r_start = max(scene.start_time, float(ft) - 2.0) if ft is not None else scene.start_time
                    r_end = min(scene.end_time, float(ft) + 3.0) if ft is not None else scene.end_time
                    visual_candidates.append((rescaled, SearchResultOut(
                        media_id=asset.id,
                        filename=asset.filename,
                        thumbnail_url=scene.thumbnail_url or asset.thumbnail_url,
                        start_time=r_start,
                        end_time=max(r_end, r_start + 1.0),
                        score=rescaled,
                        match_type="visual",
                        snippet=scene.description,
                    )))
            # Diversity cap: at most _MAX_VISUAL_PER_ASSET scenes per asset in
            # the first pass, so 20 near-identical shots from one file don't
            # bury a valid match from another (fill remaining slots afterwards).
            visual_candidates.sort(key=lambda t: t[0], reverse=True)
            per_asset: dict[str, int] = {}
            capped: list[tuple[float, SearchResultOut]] = []
            overflow: list[tuple[float, SearchResultOut]] = []
            for s, r in visual_candidates:
                n = per_asset.get(r.media_id, 0)
                if n < _MAX_VISUAL_PER_ASSET:
                    per_asset[r.media_id] = n + 1
                    capped.append((s, r))
                else:
                    overflow.append((s, r))
            confident = [r for s, r in capped if s >= _MIN_VISUAL_SCORE]
            if confident:
                if len(confident) < limit:
                    confident.extend(
                        r for s, r in overflow if s >= _MIN_VISUAL_SCORE
                    )
                results.extend(confident[: limit])
            elif (body.search_type == "visual" or body.media_id) and visual_candidates:
                # Explicit visual search: best-effort weak matches beat a
                # hard "0 results" (small objects score below the main bar).
                visual_candidates.sort(key=lambda t: t[0], reverse=True)
                results.extend(r for _, r in visual_candidates[:min(limit, _RELAXED_VISUAL_LIMIT)])

    except HTTPException:
        raise
    except TimeoutError:
        raise
    except Exception:
        import logging
        logging.getLogger("obtv.search").exception(
            "Vector search failed for query %r — falling back to text search", body.query
        )

    return await _finish_search(body, db, results, t0, limit)


async def _finish_search(body, db, results, t0, limit):
    results.sort(key=lambda r: (r.match_type in DIRECT_TYPES, r.score), reverse=True)
    if body.search_type == "combined":
        # Guarantee visual representation: even after rescaling, a wall of
        # transcript hits must not push every visual match past the cut.
        visual = [r for r in results if r.match_type == "visual"]
        others = [r for r in results if r.match_type not in ("visual", "filename")]
        direct = [r for r in results if r.match_type in DIRECT_TYPES]
        remaining = max(0, limit - len(direct))
        reserve = min(len(visual), remaining, max(3, limit // 4))
        related = [r for r in others if r.match_type not in DIRECT_TYPES]
        kept = direct[:limit] + visual[:reserve] + related[:max(0, remaining - reserve)]
        # Anything left competes for remaining slots on score alone.
        leftover = [r for r in results if r not in kept]
        kept += leftover[: limit - len(kept)]
        results = sorted(kept, key=lambda r: (r.match_type in DIRECT_TYPES, r.score), reverse=True)
    else:
        results = results[: limit]

    from ..search_previews import attach_moment_previews
    await attach_moment_previews(db, results, _is_black_thumbnail)
    hist = SearchHistory(
        id=str(uuid.uuid4()),
        query=body.query,
        result_count=len(results),
        searched_at=datetime.utcnow(),
    )
    db.add(hist)
    await db.commit()

    took_ms = (time.time() - t0) * 1000
    return SearchResponse(results=results, query=body.query, took_ms=took_ms)


@router.post("/reindex", response_model=ReanalyzeOut, status_code=202)
async def reindex_library(db: AsyncSession = Depends(get_db)):
    """Rebuild search indexes across the whole library after an embedding /
    vision model change: re-runs visual_embed (scene vectors) and index
    (transcript vectors) on every ready asset. Old-dimension Qdrant
    collections are auto-recreated by the workers."""
    from sqlalchemy import text as sa_text
    from ..models import ProcessingJob
    from .jobs import prune_finished_jobs
    from ..worker_client import enqueue_job

    # Serialize concurrent reindex requests: the lock is held until this
    # transaction commits, so a second caller waits and then sees the pending
    # jobs the first one created (its active-job check skips those assets).
    await db.execute(sa_text("SELECT pg_advisory_xact_lock(hashtext('obtv_reindex'))"))

    assets = (
        await db.execute(
            select(MediaAsset.id, MediaAsset.sprite_url).where(MediaAsset.status == "ready")
        )
    ).all()

    assets_queued = 0
    jobs_created = 0
    pending: list[tuple[str, str, str]] = []

    for media_id, sprite_url in assets:
        active = (
            await db.execute(
                select(ProcessingJob.id).where(
                    ProcessingJob.media_id == media_id,
                    ProcessingJob.job_type.in_(("visual_embed", "index", "sprite")),
                    ProcessingJob.status.in_(("pending", "running")),
                )
            )
        ).scalars().first()
        if active:
            continue

        has_scenes = (
            await db.execute(
                sa_text("SELECT 1 FROM scenes WHERE media_id = :mid LIMIT 1"),
                {"mid": media_id},
            )
        ).first()

        queued_any = False
        job_types = ["index"]
        # Sprite first: dense visual embedding crops frames from the sprite
        # sheet (falls back to slow per-frame ffmpeg seeks without it).
        if not sprite_url:
            job_types.insert(0, "sprite")
        if has_scenes:
            job_types.append("visual_embed")
        for job_type in job_types:
            await prune_finished_jobs(db, media_id, job_type)
            job = ProcessingJob(media_id=media_id, job_type=job_type, status="pending", logs=[])
            db.add(job)
            await db.flush()
            pending.append((job_type, media_id, job.id))
            jobs_created += 1
            queued_any = True
        if queued_any:
            assets_queued += 1

    await db.commit()

    for job_type, media_id, job_id in pending:
        await enqueue_job(job_type, media_id, job_id)

    return ReanalyzeOut(assets_queued=assets_queued, jobs_created=jobs_created)


async def _fallback_text_search(body: SearchQuery, db: AsyncSession) -> list[SearchResultOut]:
    phrase_m = re.match(r'^\s*["“\']\s*(.+?)\s*["”\']\s*$', body.query or "")
    query_text = phrase_m.group(1) if phrase_m else body.query
    q = select(TranscriptSegment, MediaAsset).join(
        MediaAsset, TranscriptSegment.media_id == MediaAsset.id
    ).where(
        TranscriptSegment.text.ilike(_literal_needle(query_text), escape="\\"), *_search_asset_scope(body)
    )
    q = q.limit(max(1, min(body.limit, 500)))
    rows = (await db.execute(q)).all()
    return [
        SearchResultOut(
            media_id=asset.id,
            filename=asset.filename,
            thumbnail_url=asset.thumbnail_url,
            start_time=seg.start_time,
            end_time=seg.end_time,
            score=0.5,
            match_type="transcript",
            snippet=seg.text,
        )
        for seg, asset in rows
    ]


_MAX_SCRIPT_LINES = 50


def _split_script(script: str) -> list[str]:
    """Split a script into matchable lines: non-empty lines, long ones kept whole."""
    lines = [ln.strip() for ln in script.splitlines()]
    return [ln for ln in lines if len(ln) >= 3][:_MAX_SCRIPT_LINES]


@router.post("/script-match", response_model=ScriptMatchResponse)
@bounded_search
async def script_match(body: ScriptMatchRequest, db: AsyncSession = Depends(get_db)):
    t0 = time.time()
    lines = _split_script(body.script)
    if not lines:
        return ScriptMatchResponse(lines=[], took_ms=0.0)
    per_line = min(max(body.matches_per_line, 1), 10)

    out_lines: list[ScriptMatchLineOut] = []
    embed_ok = True
    try:
        from ..services.embedding import get_text_embedding
        from ..services.qdrant_client import search_vectors
    except Exception:
        embed_ok = False

    for line in lines:
        matches: list[SearchResultOut] = []
        if embed_ok:
            try:
                vec = await get_text_embedding(line)
                hits = await search_vectors(
                    collection="transcripts",
                    vector=vec,
                    limit=per_line,
                    media_id=body.media_id,
                    media_ids=body.media_ids,
                )
                for hit in hits:
                    seg_id = hit.payload.get("segment_id")
                    row = (await db.execute(
                        select(TranscriptSegment, MediaAsset)
                        .join(MediaAsset, TranscriptSegment.media_id == MediaAsset.id)
                        .where(TranscriptSegment.id == seg_id)
                    )).first()
                    if row:
                        seg, asset = row
                        matches.append(SearchResultOut(
                            media_id=asset.id,
                            filename=asset.filename,
                            thumbnail_url=asset.thumbnail_url,
                            start_time=seg.start_time,
                            end_time=seg.end_time,
                            score=hit.score,
                            match_type="transcript",
                            snippet=seg.text,
                        ))
            except Exception:
                import logging
                logging.getLogger("obtv.search").exception(
                    "Script-match vector search failed for line %r", line[:80]
                )
        if not matches:
            fallback_query = SearchQuery(
                query=line, media_id=body.media_id, media_ids=body.media_ids,
                search_type="transcript", limit=per_line,
            )
            matches = await _fallback_text_search(fallback_query, db)
        out_lines.append(ScriptMatchLineOut(line=line, matches=matches))

    took_ms = (time.time() - t0) * 1000
    return ScriptMatchResponse(lines=out_lines, took_ms=took_ms)


@router.get("/history", response_model=list[SearchHistoryItemOut])
async def get_search_history(db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(SearchHistory).order_by(desc(SearchHistory.searched_at)).limit(50)
    )
    return [SearchHistoryItemOut.model_validate(h) for h in result.scalars().all()]


# ── Saved searches ────────────────────────────────────────────────────────────
# A saved search stores only the query; results are computed live each run, so
# the "collection" grows automatically as new assets are indexed.

@router.get("/saved", response_model=list[SavedSearchOut])
async def list_saved_searches(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(SavedSearch).order_by(desc(SavedSearch.created_at)))).scalars().all()
    return rows


@router.post("/saved", response_model=SavedSearchOut)
async def create_saved_search(body: SavedSearchCreate, db: AsyncSession = Depends(get_db)):
    row = SavedSearch(name=body.name.strip() or body.query, query=body.query, search_type=body.search_type)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


@router.delete("/saved/{saved_id}")
async def delete_saved_search(saved_id: str, db: AsyncSession = Depends(get_db)):
    row = await db.get(SavedSearch, saved_id)
    if row:
        await db.delete(row)
        await db.commit()
    return {"ok": True}


# ── Find moments like this ────────────────────────────────────────────────────

@router.get("/emotions", response_model=list[EmotionFacetOut])
async def list_emotion_facets(db: AsyncSession = Depends(get_db)):
    """Emotion labels present in the library with segment counts."""
    rows = (await db.execute(
        select(TranscriptSegment.emotion, sa_func.count(TranscriptSegment.id))
        .where(TranscriptSegment.emotion.isnot(None), TranscriptSegment.emotion != "neutral")
        .group_by(TranscriptSegment.emotion)
        .order_by(sa_func.count(TranscriptSegment.id).desc())
    )).all()
    return [EmotionFacetOut(emotion=r[0], count=r[1]) for r in rows]


@router.get("/sentiment/overview", response_model=SentimentOverviewOut)
async def sentiment_overview(db: AsyncSession = Depends(get_db)):
    """Aggregated sentiment & emotion picture of the whole library."""
    POS, NEG = 0.15, -0.15
    scored = TranscriptSegment.sentiment.isnot(None)

    totals = (await db.execute(
        select(
            sa_func.count(TranscriptSegment.id),
            sa_func.count(TranscriptSegment.id).filter(scored),
            sa_func.count(sa_func.distinct(TranscriptSegment.media_id)).filter(scored),
            sa_func.avg(TranscriptSegment.sentiment),
            sa_func.count(TranscriptSegment.id).filter(TranscriptSegment.sentiment > POS),
            sa_func.count(TranscriptSegment.id).filter(TranscriptSegment.sentiment < NEG),
        )
    )).one()
    total_segments, scored_segments, scored_assets, avg_sentiment, pos, neg = totals
    neutral = scored_segments - pos - neg

    emotion_rows = (await db.execute(
        select(TranscriptSegment.emotion, sa_func.count(TranscriptSegment.id))
        .where(TranscriptSegment.emotion.isnot(None), TranscriptSegment.emotion != "neutral")
        .group_by(TranscriptSegment.emotion)
        .order_by(sa_func.count(TranscriptSegment.id).desc())
    )).all()

    async def _top_assets(descending: bool) -> list[SentimentAssetOut]:
        avg_col = sa_func.avg(TranscriptSegment.sentiment).label("avg_s")
        stmt = (
            select(
                TranscriptSegment.media_id,
                MediaAsset.filename,
                MediaAsset.thumbnail_url,
                avg_col,
                sa_func.count(TranscriptSegment.id).label("n"),
            )
            .join(MediaAsset, MediaAsset.id == TranscriptSegment.media_id)
            .where(scored)
            .group_by(TranscriptSegment.media_id, MediaAsset.filename, MediaAsset.thumbnail_url)
            .having(sa_func.count(TranscriptSegment.id) >= 5)
            .order_by(avg_col.desc() if descending else avg_col.asc())
            .limit(5)
        )
        rows = (await db.execute(stmt)).all()
        rows = [r for r in rows if (r[3] > POS if descending else r[3] < NEG)]
        if not rows:
            return []
        # dominant non-neutral emotion per asset, one query for all of them
        ids = [r[0] for r in rows]
        emo_rows = (await db.execute(
            select(TranscriptSegment.media_id, TranscriptSegment.emotion,
                   sa_func.count(TranscriptSegment.id))
            .where(TranscriptSegment.media_id.in_(ids),
                   TranscriptSegment.emotion.isnot(None),
                   TranscriptSegment.emotion != "neutral")
            .group_by(TranscriptSegment.media_id, TranscriptSegment.emotion)
            .order_by(sa_func.count(TranscriptSegment.id).desc())
        )).all()
        dominant: dict[str, str] = {}
        for mid, emo, _cnt in emo_rows:
            dominant.setdefault(mid, emo)
        return [
            SentimentAssetOut(
                media_id=mid, filename=fn, thumbnail_url=thumb,
                avg_sentiment=float(avg_s), scored_segments=n,
                dominant_emotion=dominant.get(mid),
            )
            for mid, fn, thumb, avg_s, n in rows
        ]

    return SentimentOverviewOut(
        scored_segments=scored_segments,
        total_segments=total_segments,
        scored_assets=scored_assets,
        avg_sentiment=float(avg_sentiment) if avg_sentiment is not None else None,
        positive_count=pos,
        neutral_count=neutral,
        negative_count=neg,
        emotions=[EmotionFacetOut(emotion=r[0], count=r[1]) for r in emotion_rows],
        top_positive=await _top_assets(True),
        top_negative=await _top_assets(False),
    )


@router.get("/emotion-moments", response_model=EmotionMomentsOut)
async def list_emotion_moments(
    emotion: str,
    q: str | None = None,
    limit: int = 100,
    db: AsyncSession = Depends(get_db),
):
    """Strongest moments across the library carrying a given emotion,
    optionally narrowed by a keyword."""
    limit = max(1, min(limit, 300))
    stmt = (
        select(TranscriptSegment, MediaAsset.filename, MediaAsset.thumbnail_url)
        .join(MediaAsset, MediaAsset.id == TranscriptSegment.media_id)
        .where(TranscriptSegment.emotion == emotion.strip().lower())
        .order_by(sa_func.abs(sa_func.coalesce(TranscriptSegment.sentiment, 0)).desc())
        .limit(limit)
    )
    if q and q.strip():
        stmt = stmt.where(TranscriptSegment.text.ilike(f"%{q.strip()}%"))
    rows = (await db.execute(stmt)).all()
    return EmotionMomentsOut(items=[
        EmotionMomentOut(
            media_id=seg.media_id, filename=fn, thumbnail_url=thumb,
            start_time=seg.start_time, end_time=seg.end_time, text=seg.text,
            speaker=seg.speaker, sentiment=seg.sentiment, emotion=seg.emotion,
        )
        for seg, fn, thumb in rows
    ])


@router.post("/sentiment/backfill", response_model=ReanalyzeOut, status_code=202)
async def backfill_sentiment(db: AsyncSession = Depends(get_db)):
    """Queue a sentiment pass for every ready asset whose transcript has
    unscored segments (analyzed before sentiment existed)."""
    from ..worker_client import enqueue_job
    from ..models import ProcessingJob

    media_ids = (await db.execute(
        select(TranscriptSegment.media_id)
        .join(MediaAsset, MediaAsset.id == TranscriptSegment.media_id)
        .where(TranscriptSegment.sentiment.is_(None), TranscriptSegment.emotion.is_(None),
               MediaAsset.status == "ready")
        .group_by(TranscriptSegment.media_id)
    )).scalars().all()

    active = set((await db.execute(
        select(ProcessingJob.media_id).where(
            ProcessingJob.job_type == "sentiment",
            ProcessingJob.status.in_(["pending", "running"]),
        )
    )).scalars().all())

    # Commit all job rows BEFORE publishing to Celery: a fast worker picking
    # up the task must be able to see its ProcessingJob row, or every
    # update_job call silently affects zero rows.
    created: list[tuple[str, str]] = []
    for mid in media_ids:
        if mid in active:
            continue
        job = ProcessingJob(media_id=mid, job_type="sentiment", status="pending",
                            created_at=datetime.utcnow())
        db.add(job)
        await db.flush()
        created.append((mid, job.id))
    await db.commit()

    jobs = 0
    for mid, jid in created:
        try:
            await enqueue_job("sentiment", mid, jid)
            jobs += 1
        except Exception:  # noqa: BLE001
            # Leave the row pending; the stuck-job reaper / retry path picks
            # it up rather than silently losing the asset from the backfill.
            logger.exception("Failed to enqueue sentiment job %s for %s", jid, mid)
    return ReanalyzeOut(assets_queued=len(media_ids), jobs_created=jobs)


@router.post("/similar-moment", response_model=SearchResponse)
@bounded_search
async def similar_moment(body: SimilarMomentQuery, db: AsyncSession = Depends(get_db)):
    """Given a moment (media + playback time), find visually and verbally
    similar moments across the rest of the library. Visual: the stored SigLIP
    frame embedding nearest to the timestamp is used as the query vector
    (image-to-image search). Verbal: the transcript segment at the timestamp
    is re-embedded and searched against all transcripts."""
    start = time.time()
    from ..services.qdrant_client import search_vectors, scene_points

    results: list[SearchResultOut] = []
    per_asset: dict[str, int] = {}

    # ---- visual: nearest stored frame vector -> image-to-image search ----
    try:
        scene = (await db.execute(
            select(Scene).where(
                Scene.media_id == body.media_id,
                Scene.start_time <= body.time,
                Scene.end_time >= body.time,
            ).limit(1)
        )).scalars().first()
        if scene is None:
            scene = (await db.execute(
                select(Scene).where(Scene.media_id == body.media_id)
                .order_by(sa_func.abs(Scene.start_time - body.time)).limit(1)
            )).scalars().first()

        query_vec = None
        if scene is not None:
            pts = await scene_points("scenes", scene.id)
            best = None
            for pt in pts:
                ft = (pt.payload or {}).get("frame_time")
                anchor = ft if ft is not None else scene.start_time
                d = abs(float(anchor) - body.time)
                if pt.vector is not None and (best is None or d < best[0]):
                    best = (d, pt)
            if best is not None:
                query_vec = list(best[1].vector)

        if query_vec is not None:
            hits = await search_vectors("scenes", query_vec, limit=60)
            best_by_scene: dict[str, tuple[float, dict]] = {}
            for h in hits:
                payload = h.payload or {}
                sid = payload.get("scene_id")
                mid = payload.get("media_id")
                if not sid or mid == body.media_id:
                    continue
                if sid not in best_by_scene or h.score > best_by_scene[sid][0]:
                    best_by_scene[sid] = (h.score, payload)
            if best_by_scene:
                rows = (await db.execute(
                    select(Scene, MediaAsset).join(MediaAsset, MediaAsset.id == Scene.media_id)
                    .where(Scene.id.in_(list(best_by_scene.keys())))
                )).all()
                scored = []
                for sc, asset in rows:
                    score, payload = best_by_scene[sc.id]
                    ft = payload.get("frame_time")
                    if ft is not None:
                        st, en = max(0.0, float(ft) - 2.0), float(ft) + 3.0
                    else:
                        st, en = sc.start_time, sc.end_time
                    scored.append((score, SearchResultOut(
                        media_id=asset.id, filename=asset.filename,
                        thumbnail_url=sc.thumbnail_url or asset.thumbnail_url,
                        start_time=st, end_time=en,
                        score=round(min(1.0, max(0.0, float(score))), 3),
                        match_type="visual", snippet=sc.description,
                    )))
                scored.sort(key=lambda x: -x[0])
                for _, r in scored:
                    if per_asset.get(r.media_id, 0) >= 2:
                        continue
                    per_asset[r.media_id] = per_asset.get(r.media_id, 0) + 1
                    results.append(r)
                    if sum(1 for x in results if x.match_type == "visual") >= body.limit:
                        break
    except Exception:
        logger.exception("similar-moment visual search failed")

    # ---- verbal: transcript segment at t -> text similarity search ----
    try:
        seg = (await db.execute(
            select(TranscriptSegment).where(
                TranscriptSegment.media_id == body.media_id,
                TranscriptSegment.start_time <= body.time + 2,
                TranscriptSegment.end_time >= body.time - 2,
            ).order_by(TranscriptSegment.start_time).limit(1)
        )).scalars().first()
        if seg is not None and (seg.text or "").strip():
            from ..services.embedding import get_text_embedding
            vec = await get_text_embedding(seg.text)
            hits = await search_vectors("transcripts", vec, limit=40)
            seg_ids = [
                (h.payload or {}).get("segment_id") for h in hits
                if (h.payload or {}).get("media_id") != body.media_id
                and (h.payload or {}).get("segment_id") != seg.id
            ]
            seg_ids = [x for x in seg_ids if x]
            score_by_seg = {(h.payload or {}).get("segment_id"): h.score for h in hits}
            if seg_ids:
                rows = (await db.execute(
                    select(TranscriptSegment, MediaAsset)
                    .join(MediaAsset, MediaAsset.id == TranscriptSegment.media_id)
                    .where(TranscriptSegment.id.in_(seg_ids))
                )).all()
                spoken_per_asset: dict[str, int] = {}
                scored = []
                for ts, asset in rows:
                    scored.append((float(score_by_seg.get(ts.id, 0)), ts, asset))
                scored.sort(key=lambda x: -x[0])
                n = 0
                for score, ts, asset in scored:
                    if spoken_per_asset.get(asset.id, 0) >= 2:
                        continue
                    spoken_per_asset[asset.id] = spoken_per_asset.get(asset.id, 0) + 1
                    results.append(SearchResultOut(
                        media_id=asset.id, filename=asset.filename,
                        thumbnail_url=asset.thumbnail_url,
                        start_time=ts.start_time, end_time=ts.end_time,
                        score=round(min(1.0, max(0.0, score)), 3),
                        match_type="transcript",
                        snippet=(ts.text or "")[:220],
                    ))
                    n += 1
                    if n >= body.limit:
                        break
    except Exception:
        logger.exception("similar-moment transcript search failed")

    return SearchResponse(
        results=results, query=f"similar@{body.time:.1f}",
        took_ms=round((time.time() - start) * 1000, 1),
    )
