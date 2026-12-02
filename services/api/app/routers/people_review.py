"""People control endpoints: bulk actions, confirmations, the "Same person?"
queue and the manual maintenance jobs (merge / cleanup / stats).

Registered before routers/people.py so /people/review/* and
/people/maintenance/* are not captured by /people/{id}.
"""
import asyncio
import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from .. import identify_relink as ir
from .. import name_removal as nr
from .. import people_maintenance as pm
from ..auth import current_user, require_admin
from ..database import AsyncSessionLocal, get_db
from ..identity_rules import (
    STATUS_ACTIVE, STATUS_ARCHIVED, STATUS_HELD, STATUS_REJECTED,
)
from ..models import IdentifyRelinkRun, PeopleMaintenanceReport, Person, PersonPairDecision
from ..schemas import (
    IdentifyRunIn, IdentifyRunListOut, IdentifyRunOut, ReanalyzePreviewOut,
    MaintenanceApplyIn, MaintenanceUndoIn, MaintenanceReportListOut, NameRemovalUndoOut, MaintenanceReportOut, MaintenanceReportSummaryOut,
    PeopleBulkIn, PeopleBulkOut, PersonBriefOut, PersonConfirmIn, ReviewGridItemOut, ReviewGridOut,
    SamePersonDecisionIn, SamePersonPairOut, SamePersonQueueOut,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/people", tags=["people"])

_STATUS_FOR_ACTION = {
    "archive": STATUS_ARCHIVED,
    "reject": STATUS_REJECTED,
    "restore": STATUS_ACTIVE,
    "release": STATUS_ACTIVE,
}


@router.post("/bulk", response_model=PeopleBulkOut)
async def bulk_people(body: PeopleBulkIn, request: Request, db: AsyncSession = Depends(get_db)):
    """Multi-select actions. archive = hide low-value people; reject = "Not a
    person"; restore = back to active; release = lift a runaway hold; merge =
    the user states all selected are the same person (into target)."""
    user = current_user(request)
    ids = list(dict.fromkeys(body.person_ids))
    await db.execute(text(pm.IDENTIFY_LOCK))
    skipped: list[str] = []
    changed = 0
    if body.action == "merge":
        if not body.target_person_id or body.target_person_id not in ids:
            raise HTTPException(status_code=422, detail="target_person_id must be one of the selected people")
        target = await db.get(Person, body.target_person_id)
        if not target:
            raise HTTPException(status_code=404, detail="Target person not found")
        for pid in ids:
            if pid == target.id:
                continue
            src = await db.get(Person, pid)
            if not src:
                skipped.append(pid)
                continue
            await pm.merge_into(db, target, src, actor=user, via="bulk merge")
            changed += 1
    elif body.action == "unname":
        targets, names = [], []
        for pid in ids:
            p = await db.get(Person, pid)
            if (not p or p.status not in (STATUS_ACTIVE, STATUS_HELD) or not nr.has_removable_name(p)
                    or (nr.is_protected(p) and not body.confirm_protected)):
                skipped.append(pid)
                continue
            targets.append(p)
        if targets:
            batch_id, removed = await nr.remove_names(db, targets, actor_name=pm._actor_name(user),
                                                      via="select mode")
            changed = len(removed)
            pm._audit(db, user, "/people/bulk/unname", {
                "action": "remove_name", "batch_id": batch_id, "count": changed, "people": removed[:200],
                "undo": f"POST /api/people/name-removals/{batch_id}/undo, or Restore name on each person's page",
            })
            await db.commit()
            return PeopleBulkOut(action=body.action, changed=changed, skipped=skipped, batch_id=batch_id)
    else:
        status = _STATUS_FOR_ACTION[body.action]
        names = []
        for pid in ids:
            p = await db.get(Person, pid)
            if not p:
                skipped.append(pid)
                continue
            if body.action == "release" and p.status != STATUS_HELD:
                skipped.append(pid)
                continue
            if await pm.set_status(db, p, status):
                changed += 1
                names.append(p.display_name)
        if changed:
            pm._audit(db, user, f"/people/bulk/{body.action}", {
                "action": body.action, "count": changed, "people": names[:50],
                "undo": "Restore from People → Archived" if status != STATUS_ACTIVE else None,
            })
    await db.commit()
    return PeopleBulkOut(action=body.action, changed=changed, skipped=skipped)


@router.post("/name-removals/{batch_id}/undo", response_model=NameRemovalUndoOut)
async def undo_name_removal(batch_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    """Give back every name a Remove name batch took, and lift the name
    rejection it made. People renamed, merged or deleted since are skipped."""
    user = current_user(request)
    await db.execute(text(pm.IDENTIFY_LOCK))
    out = await nr.undo_batch(db, batch_id)
    if not out["restored"] and not out["skipped"] and not out["rejections_lifted"]:
        raise HTTPException(status_code=404, detail="Nothing to undo for this batch")
    pm._audit(db, user, f"/people/name-removals/{batch_id}/undo", {"action": "undo_remove_name", **out})
    await db.commit()
    return NameRemovalUndoOut(restored=len(out["restored"]), skipped=len(out["skipped"]),
                              rejections_lifted=out["rejections_lifted"])


@router.post("/{id}/restore-name", response_model=NameRemovalUndoOut)
async def restore_name(id: str, request: Request, db: AsyncSession = Depends(get_db)):
    """Undo the latest Remove name for one person."""
    user = current_user(request)
    await db.execute(text(pm.IDENTIFY_LOCK))
    out = await nr.restore_person(db, id)
    if out is None:
        raise HTTPException(status_code=409, detail="No removed name to restore (renamed since, or never removed)")
    pm._audit(db, user, f"/people/{id}/restore-name", {"action": "undo_remove_name", "people": [out]})
    await db.commit()
    return NameRemovalUndoOut(restored=1, skipped=0)


@router.get("/{id}/review-grid", response_model=ReviewGridOut)
async def review_grid(id: str, db: AsyncSession = Depends(get_db)):
    """This person's faces for "Review and confirm", farthest from the centre
    of their faces first so outliers are on top."""
    import numpy as np
    from ..models import FaceCluster, MediaAsset, PersonAppearance
    person = await db.get(Person, id)
    if not person:
        raise HTTPException(status_code=404, detail="Person not found")
    rows = (await db.execute(
        select(PersonAppearance, FaceCluster.embedding, FaceCluster.thumbnail_url, MediaAsset.filename)
        .outerjoin(FaceCluster, FaceCluster.cluster_id == PersonAppearance.face_cluster_id)
        .join(MediaAsset, MediaAsset.id == PersonAppearance.media_id)
        .where(PersonAppearance.person_id == id)
    )).all()
    confirmed = {pm._sample_key(s)[1:] for s in (person.anchor_samples or [])}
    faces = [(a, emb, thumb, fn) for a, emb, thumb, fn in rows if a.face_cluster_id]
    voice_only = sum(1 for a, *_ in rows if not a.face_cluster_id)
    vecs = [np.asarray(e, dtype=np.float32) for _, e, _, _ in faces if e]
    dim = max({len(v) for v in vecs}, key=lambda d: sum(len(v) == d for v in vecs)) if vecs else 0
    centre = None
    if vecs:
        m = np.stack([v / (np.linalg.norm(v) or 1.0) for v in vecs if len(v) == dim])
        c = m.mean(axis=0)
        centre = c / (np.linalg.norm(c) or 1.0)
    items = []
    for a, emb, thumb, fn in faces:
        dist = None
        if centre is not None and emb and len(emb) == dim:
            v = np.asarray(emb, dtype=np.float32)
            dist = round(1.0 - float(np.dot(centre, v / (np.linalg.norm(v) or 1.0))), 4)
        items.append(ReviewGridItemOut(
            appearance_id=a.id, media_id=a.media_id, media_filename=fn, speaker_label=a.speaker_label,
            face_cluster_id=a.face_cluster_id, thumbnail_url=thumb, speaking_seconds=a.speaking_seconds,
            confirmed=(a.media_id, a.speaker_label, a.face_cluster_id) in confirmed, distance=dist,
        ))
    items.sort(key=lambda i: (i.distance is None, -(i.distance or 0.0)))
    return ReviewGridOut(person_id=id, items=items, voice_only_count=voice_only)


@router.post("/{id}/review-prompted", status_code=204)
async def review_prompted(id: str, db: AsyncSession = Depends(get_db)):
    """Record that the review grid was shown, so it opens automatically only
    on the first visit to a named person's page."""
    person = await db.get(Person, id)
    if not person:
        raise HTTPException(status_code=404, detail="Person not found")
    if person.review_prompted_at is None:
        person.review_prompted_at = datetime.utcnow()
        await db.commit()


@router.post("/{id}/confirm")
async def confirm_person(id: str, body: PersonConfirmIn, request: Request, db: AsyncSession = Depends(get_db)):
    """Mark clips as confirmed samples of this person (the faces left selected
    in the review grid). The person becomes an anchor: its prints are rebuilt
    only from confirmed samples and identification never blends new clips
    into them. Faces in `remove` (deselected) are taken off this person."""
    from ..models import PersonAppearance
    user = current_user(request)
    await db.execute(text(pm.IDENTIFY_LOCK))
    person = await db.get(Person, id)
    if not person:
        raise HTTPException(status_code=404, detail="Person not found")
    current = await pm.current_samples(db, id)
    have = {(c["media_id"], c["speaker_label"], c["face_cluster_id"]) for c in current}
    if body.all_current:
        samples = current
    else:
        samples = []
        for s in body.samples:
            key = (s.media_id, s.speaker_label, s.face_cluster_id)
            if key not in have:
                raise HTTPException(status_code=404, detail=f"Clip {s.media_id} is not on this person")
            samples.append(s.model_dump())
    removed = []
    for r in body.remove:
        if not r.face_cluster_id:
            raise HTTPException(status_code=422, detail="Only faces can be removed here")
        app_row = (await db.execute(select(PersonAppearance).where(
            PersonAppearance.person_id == id, PersonAppearance.media_id == r.media_id,
            PersonAppearance.face_cluster_id == r.face_cluster_id,
        ))).scalars().first()
        if not app_row:
            raise HTTPException(status_code=404, detail=f"Face in {r.media_id} is not on this person")
        if app_row.speaker_label:
            app_row.face_cluster_id = None
        else:
            await db.delete(app_row)
        removed.append({"media_id": r.media_id, "speaker_label": app_row.speaker_label,
                        "face_cluster_id": r.face_cluster_id})
    if not samples and not removed:
        raise HTTPException(status_code=422, detail="No clips to confirm")
    if removed and person.anchor_samples:
        gone = {("clip", r["media_id"], r["speaker_label"], r["face_cluster_id"]) for r in removed}
        person.anchor_samples = [s for s in person.anchor_samples if pm._sample_key(s) not in gone]
        person.anchor = bool(person.anchor_samples)
        if person.anchor and not samples:
            await pm.rebuild_anchor_centroid(db, person)
    added = await pm.confirm_samples(db, person, samples, actor=user, via="confirm") if samples else 0
    if person.review_prompted_at is None:
        person.review_prompted_at = datetime.utcnow()
    pm._audit(db, user, f"/people/{id}/confirm", {
        "action": "confirm", "person": {"id": id, "name": person.display_name}, "added": added,
        "faces_removed": removed[:500],
    })
    await db.commit()
    return {"person_id": id, "added": added, "removed": len(removed),
            "confirmed_sample_count": len(person.anchor_samples or [])}


@router.delete("/{id}/confirm")
async def unconfirm_person(id: str, request: Request, media_id: str = Query(...),
                           speaker_label: str | None = Query(None), face_cluster_id: str | None = Query(None),
                           db: AsyncSession = Depends(get_db)):
    """Remove one confirmed clip sample (mistaken confirmation)."""
    user = current_user(request)
    await db.execute(text(pm.IDENTIFY_LOCK))
    person = await db.get(Person, id)
    if not person:
        raise HTTPException(status_code=404, detail="Person not found")
    key = ("clip", media_id, speaker_label, face_cluster_id)
    kept = [s for s in (person.anchor_samples or []) if pm._sample_key(s) != key]
    if len(kept) == len(person.anchor_samples or []):
        raise HTTPException(status_code=404, detail="That clip is not a confirmed sample")
    person.anchor_samples = kept
    person.anchor = bool(kept)
    if kept:
        await pm.rebuild_anchor_centroid(db, person)
    pm._audit(db, user, f"/people/{id}/unconfirm", {"action": "unconfirm", "media_id": media_id})
    await db.commit()
    return {"person_id": id, "confirmed_sample_count": len(kept)}


# ── "Same person?" queue ─────────────────────────────────────────────────────

async def _latest_merge_report(db: AsyncSession):
    return (await db.execute(
        select(PeopleMaintenanceReport)
        .where(PeopleMaintenanceReport.kind == "merge")
        .order_by(PeopleMaintenanceReport.created_at.desc()).limit(1)
    )).scalar_one_or_none()


async def _brief(db: AsyncSession, p: Person) -> PersonBriefOut:
    from sqlalchemy import func
    from ..models import PersonAppearance
    row = (await db.execute(
        select(func.count(func.distinct(PersonAppearance.media_id)),
               func.coalesce(func.sum(PersonAppearance.speaking_seconds), 0))
        .where(PersonAppearance.person_id == p.id)
    )).one()
    return PersonBriefOut(
        id=p.id, display_name=p.display_name, name_source=p.name_source, thumbnail_url=p.thumbnail_url,
        asset_count=int(row[0] or 0), total_speaking_seconds=float(row[1] or 0),
        status=p.status or STATUS_ACTIVE, anchor=bool(p.anchor),
    )


@router.get("/review/same-person", response_model=SamePersonQueueOut)
async def same_person_queue(limit: int = Query(20, ge=1, le=100), db: AsyncSession = Depends(get_db)):
    """Pairs from the latest merge dry run that nobody has answered yet,
    highest confidence first. Empty until an admin runs a merge dry run."""
    report = await _latest_merge_report(db)
    # Voice-only same-name people queued by applied Duplicate names reports
    # come first: nothing else decides them, and they never merge on their own.
    dup_rows = (await db.execute(
        select(PeopleMaintenanceReport)
        .where(PeopleMaintenanceReport.kind == "duplicate-names", PeopleMaintenanceReport.result.is_not(None))
        .order_by(PeopleMaintenanceReport.created_at.desc()).limit(20)
    )).scalars().all()
    proposals, seen = [], set()
    for r in dup_rows:
        for q in (r.result or {}).get("queued_pairs") or []:
            key = frozenset((q["a"], q["b"]))
            if key in seen:
                continue
            seen.add(key)
            proposals.append({"target": {"id": q["a"]}, "source": {"id": q["b"]}, "confidence": 0.0,
                              "confidence_label": "your call",
                              "reason": "Same name, voice only — no face to compare"})
    proposals += [p for p in ((report.report or {}).get("proposals", []) if report else [])
                  if frozenset((p["target"]["id"], p["source"]["id"])) not in seen]
    if not proposals:
        return SamePersonQueueOut(items=[], report_id=report.id if report else None,
                                  report_created_at=report.created_at if report else None)
    decided = {frozenset((a, b)) for a, b in (await db.execute(
        select(PersonPairDecision.person_a, PersonPairDecision.person_b))).all()}
    items: list[SamePersonPairOut] = []
    for prop in proposals:
        a_id, b_id = prop["target"]["id"], prop["source"]["id"]
        if frozenset((a_id, b_id)) in decided:
            continue
        a, b = await db.get(Person, a_id), await db.get(Person, b_id)
        if not a or not b or a.status in (STATUS_ARCHIVED, STATUS_REJECTED) or b.status in (STATUS_ARCHIVED, STATUS_REJECTED):
            continue
        items.append(SamePersonPairOut(
            a=await _brief(db, a), b=await _brief(db, b),
            confidence=prop["confidence"], confidence_label=prop["confidence_label"], reason=prop["reason"],
            face_similarity=prop.get("face_similarity"), voice_similarity=prop.get("voice_similarity"),
        ))
        if len(items) >= limit:
            break
    src = report or dup_rows[0]
    return SamePersonQueueOut(items=items, report_id=src.id, report_created_at=src.created_at)


@router.post("/review/same-person")
async def same_person_decide(body: SamePersonDecisionIn, request: Request, db: AsyncSession = Depends(get_db)):
    """Answer a "Same person?" pair. Yes merges (clips become confirmed
    samples, reversible with unmerge); No is remembered so the pair is never
    proposed again."""
    user = current_user(request)
    if body.person_a == body.person_b:
        raise HTTPException(status_code=422, detail="Pick two different people")
    await db.execute(text(pm.IDENTIFY_LOCK))
    a, b = await db.get(Person, body.person_a), await db.get(Person, body.person_b)
    if not a or not b:
        raise HTTPException(status_code=404, detail="One of these people no longer exists")
    db.add(PersonPairDecision(person_a=a.id, person_b=b.id, decision="same" if body.same else "different",
                              decided_by=user.username))
    merged_into = None
    if body.same:
        keep = body.keep or a.id
        if keep not in (a.id, b.id):
            raise HTTPException(status_code=422, detail="keep must be one of the pair")
        target, source = (a, b) if keep == a.id else (b, a)
        await pm.merge_into(db, target, source, actor=user, via="same-person review", confirmed=True)
        merged_into = target.id
    else:
        pm._audit(db, user, "/people/review/same-person", {
            "action": "not_same", "a": {"id": a.id, "name": a.display_name},
            "b": {"id": b.id, "name": b.display_name},
        })
    await db.commit()
    return {"merged_into": merged_into}


# ── maintenance jobs (manual only) ───────────────────────────────────────────

_stats_task: dict = {"running": False, "started_at": None, "result": None, "error": None, "log": []}


def _summary(r: PeopleMaintenanceReport) -> MaintenanceReportSummaryOut:
    return MaintenanceReportSummaryOut(
        id=r.id, kind=r.kind, status=r.status, created_at=r.created_at, created_by=r.created_by,
        applied_at=r.applied_at, applied_by=r.applied_by, counts=(r.report or {}).get("counts") or {},
    )


@router.get("/maintenance/reports", response_model=MaintenanceReportListOut)
async def list_reports(request: Request, db: AsyncSession = Depends(get_db)):
    require_admin(request)
    rows = (await db.execute(
        select(PeopleMaintenanceReport).order_by(PeopleMaintenanceReport.created_at.desc()).limit(30)
    )).scalars().all()
    return MaintenanceReportListOut(items=[_summary(r) for r in rows])


@router.get("/maintenance/reports/{report_id}", response_model=MaintenanceReportOut)
async def get_report(report_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    require_admin(request)
    r = await db.get(PeopleMaintenanceReport, report_id)
    if not r:
        raise HTTPException(status_code=404, detail="Report not found")
    return MaintenanceReportOut(**_summary(r).model_dump(), params=r.params, report=r.report, result=r.result)


@router.post("/maintenance/{kind}/dry-run", response_model=MaintenanceReportSummaryOut, status_code=201)
async def dry_run(kind: str, request: Request, db: AsyncSession = Depends(get_db),
                  sharpness_threshold: float | None = Query(None, gt=0, le=100000)):
    """Build a report of what the job WOULD do. Changes nothing.
    sharpness_threshold: Low-evidence people only (default 100)."""
    user = require_admin(request)
    if kind not in ("merge", "cleanup", "face-names", "duplicate-names"):
        raise HTTPException(status_code=404, detail="Unknown maintenance job")
    row = await pm.create_report(db, kind, actor=user, sharpness_threshold=sharpness_threshold)
    return _summary(row)


@router.post("/maintenance/reports/{report_id}/apply")
async def apply(report_id: str, body: MaintenanceApplyIn, request: Request, db: AsyncSession = Depends(get_db)):
    """Apply a reviewed report. Requires repeating the report id."""
    user = require_admin(request)
    r = await db.get(PeopleMaintenanceReport, report_id, with_for_update=True)
    if not r:
        raise HTTPException(status_code=404, detail="Report not found")
    try:
        return await pm.apply_report(db, r, confirm_id=body.confirm_report_id, item_ids=body.item_ids, actor=user)
    except pm.ApplyError as e:
        await db.rollback()
        raise HTTPException(status_code=409, detail=str(e))


@router.post("/maintenance/reports/{report_id}/undo")
async def undo_section(report_id: str, body: MaintenanceUndoIn, request: Request, db: AsyncSession = Depends(get_db)):
    """Undo one applied section of a Low-evidence people report."""
    user = require_admin(request)
    r = await db.get(PeopleMaintenanceReport, report_id, with_for_update=True)
    if not r:
        raise HTTPException(status_code=404, detail="Report not found")
    try:
        return await pm.undo_report_section(db, r, body.section, actor=user)
    except pm.ApplyError as e:
        await db.rollback()
        raise HTTPException(status_code=409, detail=str(e))


@router.get("/maintenance/stats")
async def stats_status(request: Request):
    require_admin(request)
    return {k: v for k, v in _stats_task.items() if k != "log"} | {"log": _stats_task["log"][-20:]}


@router.post("/maintenance/stats", status_code=202)
async def run_stats(request: Request, portraits: bool = Query(True)):
    """Recompute evidence scores (and sharpest-face portraits). Manual only."""
    user = require_admin(request)
    if _stats_task["running"]:
        raise HTTPException(status_code=409, detail="Already running")
    _stats_task.update(running=True, started_at=datetime.utcnow(), result=None, error=None, log=[])

    async def run():
        try:
            async with AsyncSessionLocal() as db:
                _stats_task["result"] = await pm.refresh_stats(
                    db, portraits=portraits, log=_stats_task["log"].append)
                pm._audit(db, user, "/people/maintenance/stats", {"action": "stats", **_stats_task["result"]})
                await db.commit()
        except Exception as e:  # noqa: BLE001 — surfaced via GET
            logger.exception("people stats refresh failed")
            _stats_task["error"] = f"{type(e).__name__}: {e}"
        finally:
            _stats_task["running"] = False
    task = asyncio.get_running_loop().create_task(run())
    _stats_task["_task"] = task
    return {"started": True}


# ── identify-only runs (manual only) ─────────────────────────────────────────

async def _run_out(db: AsyncSession, run: IdentifyRelinkRun, with_report: bool) -> IdentifyRunOut:
    return IdentifyRunOut(
        id=run.id, scope_kind=run.scope_kind, scope=run.scope or {}, status=run.status, total=run.total,
        created_by=run.created_by, created_at=run.created_at, paused_at=run.paused_at,
        finished_at=run.finished_at, counts=await ir.counts(db, run.id),
        report=await ir.report(db, run) if with_report else None,
    )


@router.get("/maintenance/identify-runs", response_model=IdentifyRunListOut)
async def list_identify_runs(request: Request, db: AsyncSession = Depends(get_db)):
    require_admin(request)
    runs = (await db.execute(select(IdentifyRelinkRun).order_by(IdentifyRelinkRun.created_at.desc()).limit(10))).scalars().all()
    return IdentifyRunListOut(items=[await _run_out(db, r, False) for r in runs])


@router.post("/maintenance/identify-runs", response_model=IdentifyRunOut, status_code=201)
async def start_identify_run(body: IdentifyRunIn, request: Request, db: AsyncSession = Depends(get_db)):
    """Start an identify-only run: re-link voices and faces from lip-sync
    results on the people already attached to each asset in scope. Never
    creates, deletes, renames, unnames or merges anyone."""
    user = require_admin(request)
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext('obtv_identify_relink_runs'))"))
    try:
        run = await ir.create_run(db, body.scope, body.media_ids, body.person_id, pm._actor_name(user),
                                  second_pass=body.second_pass)
    except ir.ScopeError as e:
        await db.rollback()
        raise HTTPException(status_code=409 if "not finished" in str(e) else 422, detail=str(e))
    pm._audit(db, user, "/people/maintenance/identify-runs", {
        "action": "identify-only run started", "run_id": run.id, "scope": run.scope_kind,
        **{k: v for k, v in (run.scope or {}).items() if k != "media_ids"},
        "media_ids": (run.scope or {}).get("media_ids", [])[:50], "assets": run.total,
    })
    await db.commit()
    return await _run_out(db, run, False)


@router.get("/maintenance/identify-runs/{run_id}", response_model=IdentifyRunOut)
async def get_identify_run(run_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    require_admin(request)
    run = await db.get(IdentifyRelinkRun, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    return await _run_out(db, run, True)


async def _pause_resume(run_id: str, request: Request, db: AsyncSession, paused: bool) -> IdentifyRunOut:
    user = require_admin(request)
    run = await db.get(IdentifyRelinkRun, run_id, with_for_update=True)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    try:
        await ir.set_paused(db, run, paused)
    except ir.ScopeError as e:
        await db.rollback()
        raise HTTPException(status_code=409, detail=str(e))
    pm._audit(db, user, f"/people/maintenance/identify-runs/{run_id}/{'pause' if paused else 'resume'}",
              {"action": "identify-only run " + ("paused" if paused else "resumed"), "run_id": run_id})
    await db.commit()
    return await _run_out(db, run, False)


@router.post("/maintenance/identify-runs/{run_id}/pause", response_model=IdentifyRunOut)
async def pause_identify_run(run_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    """Stop sending assets. Assets already on the worker queue still finish."""
    return await _pause_resume(run_id, request, db, True)


@router.post("/maintenance/identify-runs/{run_id}/resume", response_model=IdentifyRunOut)
async def resume_identify_run(run_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    return await _pause_resume(run_id, request, db, False)


@router.post("/maintenance/identify-runs/{run_id}/undo", response_model=IdentifyRunOut)
async def undo_identify_run(run_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    """Restore the clips this run changed, asset by asset. Clips changed since
    the run are left as they are and listed; a Person N the second pass
    created is deleted only if nobody touched it."""
    user = require_admin(request)
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext('obtv_identify_relink_runs'))"))
    run = await db.get(IdentifyRelinkRun, run_id, with_for_update=True)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    try:
        await ir.start_undo(db, run)
    except ir.ScopeError as e:
        await db.rollback()
        raise HTTPException(status_code=409, detail=str(e))
    pm._audit(db, user, f"/people/maintenance/identify-runs/{run_id}/undo",
              {"action": "identify-only run undo started", "run_id": run_id})
    await db.commit()
    return await _run_out(db, run, False)


@router.get("/maintenance/reanalyze-preview", response_model=ReanalyzePreviewOut)
async def reanalyze_preview(request: Request, db: AsyncSession = Depends(get_db)):
    """What Re-analyze Library would do right now: the people it deletes
    (same rule as POST /people/reanalyze) and the assets it queues."""
    require_admin(request)
    people = (await db.execute(text("""
        SELECT count(*) FROM people
        WHERE (name_source IS NULL OR name_source != 'manual')
          AND anchor IS FALSE AND status IN (:active, :held)
    """), {"active": STATUS_ACTIVE, "held": STATUS_HELD})).scalar() or 0
    assets = (await db.execute(text("""
        SELECT count(*) FROM media_assets m
        WHERE m.status = 'ready' AND NOT EXISTS (
            SELECT 1 FROM processing_jobs j WHERE j.media_id = m.id
              AND j.job_type IN ('diarize', 'scene_detect', 'face_detect', 'identify')
              AND j.status IN ('pending', 'running'))
    """))).scalar() or 0
    return ReanalyzePreviewOut(people_to_delete=int(people), assets=int(assets))
