"""Instagram trend monitoring: discovered accounts, opportunities, Studio hand-off.

The worker (tasks/ig_trends.py) discovers and validates accounts, snapshots
post engagement, and matches relevant posts to finished episodes. This router
reads those results and records editor decisions. Nothing is posted to
Instagram and no creator content is reused automatically: editors choose what
goes to Studio, and Studio works only with OBTV's own episodes.
"""
import os
import re
import uuid
from datetime import datetime
from types import SimpleNamespace

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import current_user
from ..database import get_db
from ..models import (
    IgTrendAccount, IgTrendPost, MediaAsset, ProcessingJob, Project, TrendOpportunity,
)
from ..schemas import (
    IgTrendAccountCounts, IgTrendAccountIn, IgTrendAccountOut, IgTrendAccountUpdate,
    IgTrendMatchOut, IgTrendOpportunityOut, IgTrendPostOut, IgTrendOpportunityUpdate, IgTrendRunOut,
    IgTrendStudioIn, IgTrendStudioOut, IgTrendsOut, ProcessingJobOut,
)

router = APIRouter(prefix="/trends/instagram", tags=["trends"])

_USERNAME_RE = re.compile(r"^(?!\.)[a-z0-9._]{1,30}(?<!\.)$")
_STATUS_SETS = {
    "active": ("new", "saved"),
    "new": ("new",),
    "saved": ("saved",),
    "sent": ("sent",),
    "dismissed": ("dismissed",),
}
_STATE_ORDER = {"rising": 0, "steady": 1, "measuring": 2, "cooling": 3, "older": 4}
_OTHER_POSTS_LIMIT = 1000
# Mirror of the worker's VIRAL_MIN_VIEWS: the Open view lists viral videos only.
_MIN_VIEWS = 250_000


def _viral():
    return (IgTrendPost.media_type == "VIDEO") & (IgTrendPost.views >= _MIN_VIEWS)


def _username(value: str) -> str:
    raw = value.strip()
    m = re.search(r"instagram\.com/([A-Za-z0-9._]+)", raw)
    if m:
        raw = m.group(1)
    name = raw.lstrip("@").strip("/").lower()
    if not _USERNAME_RE.match(name):
        raise HTTPException(status_code=422, detail="Not a valid Instagram username")
    return name


async def _attach_previews(db: AsyncSession, matches: list[IgTrendMatchOut]):
    """Moment previews from the matched passage's own scenes (never posters)."""
    if not matches:
        return
    from ..search_previews import attach_citation_previews
    rows = [SimpleNamespace(media_id=m.media_id, start_time=m.start_time,
                            end_time=m.end_time, thumbnail_url=None) for m in matches]
    await attach_citation_previews(db, rows)
    for m, row in zip(matches, rows):
        m.thumbnail_url = row.thumbnail_url


async def _serialize(db: AsyncSession, rows, aired_only: bool) -> list[IgTrendOpportunityOut]:
    if not rows:
        return []
    post_ids = [post.id for _, post, _ in rows]
    snap_counts = dict((await db.execute(text("""
        SELECT post_id, COUNT(*) FROM ig_trend_post_snapshots
        WHERE post_id = ANY(:ids) GROUP BY post_id
    """), {"ids": post_ids})).all())
    out = []
    all_matches: list[IgTrendMatchOut] = []
    for opp, post, account in rows:
        matches = []
        for m in opp.matches or []:
            try:
                match = IgTrendMatchOut(**{k: m.get(k) for k in IgTrendMatchOut.model_fields if k in m})
            except Exception:
                continue
            if aired_only and match.broadcast_status != "aired":
                continue
            matches.append(match)
        all_matches.extend(matches)
        out.append(IgTrendOpportunityOut(
            id=opp.id, status=opp.status, momentum_state=opp.momentum_state,
            momentum=opp.momentum, velocity_per_hour=opp.velocity_per_hour,
            baseline_per_hour=opp.baseline_per_hour, accelerating=opp.accelerating,
            snapshot_count=int(snap_counts.get(post.id, 0)),
            post_id=post.id, permalink=post.permalink, caption=post.caption,
            transcript=post.transcript, transcript_status=post.transcript_status,
            media_product_type=post.media_product_type, thumbnail_url=post.thumbnail_url,
            posted_at=post.posted_at, likes=post.likes, comments=post.comments, views=post.views,
            relevance=post.relevance, relevance_reason=post.relevance_reason, theme=post.theme,
            account_username=account.username, account_name=account.name,
            account_followers=account.followers, account_picture_url=account.profile_picture_url,
            matches=matches, matched_at=opp.matched_at, project_id=opp.project_id,
            updated_at=opp.updated_at,
        ))
    await _attach_previews(db, all_matches)
    return out


async def _other_posts(db: AsyncSession) -> list[IgTrendPostOut]:
    """Tracked accounts' posts without an opportunity, i.e. zero episode matches."""
    has_opp = select(TrendOpportunity.post_id).where(TrendOpportunity.post_id == IgTrendPost.id).exists()
    rows = (await db.execute(
        select(IgTrendPost, IgTrendAccount)
        .join(IgTrendAccount, IgTrendAccount.id == IgTrendPost.account_id)
        .where(IgTrendAccount.status == "tracked", ~has_opp, _viral())
        .order_by(IgTrendPost.posted_at.desc().nulls_last())
        .limit(_OTHER_POSTS_LIMIT)
    )).all()
    if not rows:
        return []
    snap_counts = dict((await db.execute(text("""
        SELECT post_id, COUNT(*) FROM ig_trend_post_snapshots
        WHERE post_id = ANY(:ids) GROUP BY post_id
    """), {"ids": [p.id for p, _ in rows]})).all())
    out = []
    for post, account in rows:
        if not (post.caption or "").strip() and not (post.transcript or "").strip():
            reason = "no_caption"
        elif post.relevance is None:
            reason = "pending"
        else:
            reason = "off_topic"
        out.append(IgTrendPostOut(
            post_id=post.id, unmatched_reason=reason,
            snapshot_count=int(snap_counts.get(post.id, 0)),
            permalink=post.permalink, caption=post.caption,
            transcript=post.transcript, transcript_status=post.transcript_status,
            media_product_type=post.media_product_type, thumbnail_url=post.thumbnail_url,
            posted_at=post.posted_at, likes=post.likes, comments=post.comments, views=post.views,
            relevance=post.relevance, relevance_reason=post.relevance_reason, theme=post.theme,
            account_username=account.username, account_name=account.name,
            account_followers=account.followers, account_picture_url=account.profile_picture_url,
        ))
    return out


def _opp_query():
    return (
        select(TrendOpportunity, IgTrendPost, IgTrendAccount)
        .join(IgTrendPost, IgTrendPost.id == TrendOpportunity.post_id)
        .join(IgTrendAccount, IgTrendAccount.id == IgTrendPost.account_id)
    )


async def _load_opportunity(db: AsyncSession, opp_id: str):
    row = (await db.execute(_opp_query().where(TrendOpportunity.id == opp_id))).first()
    if not row:
        raise HTTPException(status_code=404, detail="Opportunity not found")
    return row


@router.get("", response_model=IgTrendsOut)
async def get_instagram_trends(
    status: str = Query("active", pattern="^(active|new|saved|sent|dismissed)$"),
    aired_only: bool = Query(False),
    limit: int = Query(60, ge=1, le=1000),
    db: AsyncSession = Depends(get_db),
):
    counts = dict((await db.execute(
        select(IgTrendAccount.status, func.count()).group_by(IgTrendAccount.status)
    )).all())
    job = (await db.execute(
        select(ProcessingJob).where(ProcessingJob.job_type == "ig_trends")
        .order_by(ProcessingJob.created_at.desc()).limit(1)
    )).scalars().first()
    opp_filter = TrendOpportunity.status.in_(_STATUS_SETS[status])
    if status in ("active", "new"):
        # Saved posts stay visible; editors already chose them.
        opp_filter = opp_filter & ((TrendOpportunity.status == "saved") | _viral())
        # Excluded or rejected accounts disappear at once, not at the next worker run.
        opp_filter = opp_filter & (IgTrendAccount.status == "tracked")
    rows = (await db.execute(
        _opp_query().where(opp_filter)
        .order_by(IgTrendPost.posted_at.desc()).limit(1000)
    )).all()
    rows = sorted(rows, key=lambda r: (
        _STATE_ORDER.get(r[0].momentum_state, 9),
        -(r[0].momentum or 0.0),
        -(r[1].relevance or 0.0),
    ))[:limit]
    opportunities = await _serialize(db, rows, aired_only)
    return IgTrendsOut(
        instagram_configured=bool(os.getenv("META_ACCESS_TOKEN") and os.getenv("META_IG_USER_ID")),
        discovery_configured=bool(os.getenv("SEARXNG_URL")),
        llm_configured=bool((os.getenv("LLM_BASE_URL") or "").strip()),
        min_views=_MIN_VIEWS,
        accounts=IgTrendAccountCounts(**{k: int(v) for k, v in counts.items()
                                         if k in IgTrendAccountCounts.model_fields}),
        last_run=IgTrendRunOut(
            id=job.id, status=job.status, progress=job.progress,
            error_message=job.error_message, started_at=job.started_at,
            finished_at=job.finished_at, created_at=job.created_at,
            logs=[str(x) for x in (job.logs or [])][-12:],
        ) if job else None,
        opportunities=opportunities,
        other_posts=await _other_posts(db) if status == "active" else [],
    )


@router.get("/accounts", response_model=list[IgTrendAccountOut])
async def list_instagram_accounts(
    status: str | None = Query(None, pattern="^(candidate|tracked|rejected|unavailable|excluded)$"),
    db: AsyncSession = Depends(get_db),
):
    q = select(IgTrendAccount)
    if status:
        q = q.where(IgTrendAccount.status == status)
    q = q.order_by(IgTrendAccount.relevance.desc().nulls_last(), IgTrendAccount.first_seen_at.desc()).limit(500)
    return [IgTrendAccountOut.model_validate(a, from_attributes=True)
            for a in (await db.execute(q)).scalars().all()]


@router.post("/accounts", response_model=IgTrendAccountOut, status_code=201)
async def add_instagram_account(body: IgTrendAccountIn, request: Request,
                                db: AsyncSession = Depends(get_db)):
    user = current_user(request)
    name = _username(body.username)
    existing = (await db.execute(select(IgTrendAccount).where(IgTrendAccount.username == name))).scalars().first()
    if existing:
        if existing.status in ("excluded", "rejected", "unavailable"):
            existing.status = "candidate"
            existing.origin = "manual"
            existing.discovered_via = f"added by {user.username}"
            existing.last_error = None
            await db.commit()
            await db.refresh(existing)
        return IgTrendAccountOut.model_validate(existing, from_attributes=True)
    account = IgTrendAccount(id=str(uuid.uuid4()), username=name, status="candidate",
                             origin="manual", discovered_via=f"added by {user.username}",
                             first_seen_at=datetime.utcnow())
    db.add(account)
    await db.commit()
    await db.refresh(account)
    return IgTrendAccountOut.model_validate(account, from_attributes=True)


@router.patch("/accounts/{account_id}", response_model=IgTrendAccountOut)
async def update_instagram_account(account_id: str, body: IgTrendAccountUpdate,
                                   db: AsyncSession = Depends(get_db)):
    account = await db.get(IgTrendAccount, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")
    if body.status == "tracked" and not account.ig_user_id:
        raise HTTPException(status_code=409, detail="Account has not been verified on Instagram yet")
    account.status = body.status
    await db.commit()
    await db.refresh(account)
    return IgTrendAccountOut.model_validate(account, from_attributes=True)


@router.patch("/opportunities/{opp_id}", response_model=IgTrendOpportunityOut)
async def update_instagram_opportunity(opp_id: str, body: IgTrendOpportunityUpdate, request: Request,
                                       db: AsyncSession = Depends(get_db)):
    user = current_user(request)
    opp, _, _ = await _load_opportunity(db, opp_id)
    if opp.status == "sent":
        raise HTTPException(status_code=409, detail="Already sent to Studio")
    opp.status = body.status
    opp.updated_by = user.username
    opp.updated_at = datetime.utcnow()
    await db.commit()
    return (await _serialize(db, [await _load_opportunity(db, opp_id)], False))[0]


@router.post("/opportunities/{opp_id}/studio", response_model=IgTrendStudioOut, status_code=201)
async def send_instagram_opportunity_to_studio(opp_id: str, body: IgTrendStudioIn, request: Request,
                                               db: AsyncSession = Depends(get_db)):
    user = current_user(request)
    opp, post, account = await _load_opportunity(db, opp_id)
    if opp.status == "sent" and opp.project_id:
        existing = await db.get(Project, opp.project_id)
        if existing:
            return IgTrendStudioOut(project_id=existing.id,
                                    opportunity=(await _serialize(db, [(opp, post, account)], False))[0])
    matches = [m for m in (opp.matches or []) if isinstance(m, dict) and m.get("media_id")]
    if body.media_ids:
        wanted = set(body.media_ids)
        matches = [m for m in matches if m["media_id"] in wanted]
    if not matches:
        raise HTTPException(status_code=409, detail="No matched episodes to send")
    # Only episodes that still exist; never silently substitute another asset.
    ids = [m["media_id"] for m in matches]
    present = set((await db.execute(select(MediaAsset.id).where(MediaAsset.id.in_(ids)))).scalars().all())
    matches = [m for m in matches if m["media_id"] in present]
    if not matches:
        raise HTTPException(status_code=409, detail="Matched episodes are no longer in the library")

    theme = post.theme or (post.caption or "")[:80]
    lines = [
        f"Instagram trend from @{account.username}: {post.permalink or ''}".strip(),
        f"Theme: {theme}",
    ]
    if post.relevance_reason:
        lines.append(f"Why it fits: {post.relevance_reason}")
    if opp.momentum_state == "rising" and opp.velocity_per_hour is not None:
        lines.append(f"Momentum: rising, {opp.velocity_per_hour:.0f} views per hour at last measurement.")
    lines.append("")
    lines.append("Use OBTV's own episodes below; do not reuse the creator's post.")
    for m in matches:
        lines.append(f"- {m.get('title') or m['media_id']} "
                     f"{_ts(m['start_time'])}–{_ts(m['end_time'])}: \"{(m.get('text') or '')[:240]}\"")
    project = Project(
        id=str(uuid.uuid4()),
        name=f"IG trend: {theme}"[:120],
        description="\n".join(lines),
        media_ids=[m["media_id"] for m in matches],
        media_ranges={m["media_id"]: {"in": float(m["start_time"]), "out": float(m["end_time"])}
                      for m in matches if float(m["end_time"]) > float(m["start_time"]) >= 0},
        created_at=datetime.utcnow(),
    )
    db.add(project)
    opp.status = "sent"
    opp.project_id = project.id
    opp.updated_by = user.username
    opp.updated_at = datetime.utcnow()
    await db.commit()
    return IgTrendStudioOut(project_id=project.id,
                            opportunity=(await _serialize(db, [await _load_opportunity(db, opp_id)], False))[0])


def _ts(seconds) -> str:
    s = int(float(seconds or 0))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


@router.post("/refresh", response_model=ProcessingJobOut, status_code=202)
async def refresh_instagram_trends(db: AsyncSession = Depends(get_db)):
    active = select(ProcessingJob).where(
        ProcessingJob.job_type == "ig_trends",
        ProcessingJob.status.in_(("pending", "running")),
    )
    existing = (await db.execute(active)).scalars().first()
    if existing:
        return ProcessingJobOut.model_validate(existing)
    from .jobs import prune_finished_jobs
    await prune_finished_jobs(db, None, "ig_trends")
    job = ProcessingJob(media_id=None, job_type="ig_trends", status="pending", logs=[])
    db.add(job)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        existing = (await db.execute(active)).scalars().first()
        if existing:
            return ProcessingJobOut.model_validate(existing)
        raise HTTPException(status_code=409, detail="Instagram trend run already in progress")
    await db.refresh(job)
    from ..worker_client import enqueue_job
    await enqueue_job("ig_trends", None, job.id)
    return ProcessingJobOut.model_validate(job)
