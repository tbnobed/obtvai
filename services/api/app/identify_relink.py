"""Identify-only runs (People → Maintenance).

A run re-links voices and faces from lip-sync results on the people already
attached to each asset in its scope. The worker task
(tasks.identify.relink_people) does the per-asset work; this module creates
runs, feeds a few assets at a time to the worker queue at low priority, and
builds the run report. Every change is saved per asset so a run can be
undone (tasks.identify.undo_relink restores the clips; finish_undo below
deletes a Person N the optional second pass created only if nobody touched
it). Nothing else here creates, deletes, renames, unnames or merges people.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timedelta

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from .models import IdentifyRelinkChange, IdentifyRelinkItem, IdentifyRelinkRun, Person

logger = logging.getLogger(__name__)

IN_FLIGHT = 4                       # assets on the worker queue at once (keeps pause prompt)
REQUEUE_AFTER = timedelta(minutes=20)
MAX_ATTEMPTS = 3
TICK_SECONDS = 5
TASK_NAME = "tasks.identify.relink_people"
UNDO_TASK_NAME = "tasks.identify.undo_relink"
TASK_QUEUE = "llm"
ACTIVE = ("running", "paused", "undoing")
# Item statuses: forward pass, then (after Undo run) the undo pass.
FORWARD = {"pending": "pending", "queued": "queued", "error": "error"}
UNDO = {"pending": "undo_pending", "queued": "undo_queued", "error": "undo_error"}
FORWARD_DONE = ("done", "undo_pending", "undo_queued", "undone", "undo_error")


class ScopeError(ValueError):
    pass


async def resolve_scope(db: AsyncSession, kind: str, media_ids: list[str] | None,
                        person_id: str | None) -> tuple[list[str], dict]:
    if kind == "assets":
        ids = list(dict.fromkeys(m.strip() for m in (media_ids or []) if m and m.strip()))
        if not ids:
            raise ScopeError("List at least one asset ID")
        found = set((await db.execute(text(
            "SELECT id FROM media_assets WHERE id = ANY(:ids)"), {"ids": ids})).scalars().all())
        missing = [m for m in ids if m not in found]
        if missing:
            raise ScopeError(f"Unknown asset IDs: {', '.join(missing[:10])}")
        return ids, {"media_ids": ids}
    if kind == "person":
        p = await db.get(Person, person_id) if person_id else None
        if p is None:
            raise ScopeError("Person not found")
        ids = list((await db.execute(text("""
            SELECT a.media_id FROM person_appearances a JOIN media_assets m ON m.id = a.media_id
            WHERE a.person_id = :pid GROUP BY a.media_id ORDER BY min(m.created_at), a.media_id
        """), {"pid": p.id})).scalars().all())
        if not ids:
            raise ScopeError(f"{p.display_name} is not in any asset")
        return ids, {"person_id": p.id, "person_name": p.display_name}
    if kind == "library":
        ids = list((await db.execute(text("""
            SELECT a.media_id FROM person_appearances a JOIN media_assets m ON m.id = a.media_id
            GROUP BY a.media_id ORDER BY min(m.created_at), a.media_id
        """))).scalars().all())
        if not ids:
            raise ScopeError("No assets have people attached")
        return ids, {}
    raise ScopeError("Scope must be assets, person or library")


async def create_run(db: AsyncSession, kind: str, media_ids, person_id, actor_name: str | None,
                     second_pass: bool = False) -> IdentifyRelinkRun:
    active = (await db.execute(select(IdentifyRelinkRun.id).where(
        IdentifyRelinkRun.status.in_(ACTIVE)))).scalars().first()
    if active:
        raise ScopeError("Another identify-only run is not finished. Resume it or wait for it to complete.")
    ids, scope = await resolve_scope(db, kind, media_ids, person_id)
    scope["second_pass"] = bool(second_pass)
    run = IdentifyRelinkRun(id=str(uuid.uuid4()), scope_kind=kind, scope=scope, status="running",
                            total=len(ids), created_by=actor_name, created_at=datetime.utcnow())
    db.add(run)
    await db.flush()
    db.add_all([IdentifyRelinkItem(id=str(uuid.uuid4()), run_id=run.id, media_id=m, position=i)
                for i, m in enumerate(ids)])
    return run


async def counts(db: AsyncSession, run_id: str) -> dict:
    rows = (await db.execute(select(IdentifyRelinkItem.status, func.count()).where(
        IdentifyRelinkItem.run_id == run_id).group_by(IdentifyRelinkItem.status))).all()
    c = {s: int(n) for s, n in rows}
    return {k: c.get(k, 0) for k in ("pending", "queued", "done", "skipped", "error",
                                     "undo_pending", "undo_queued", "undone", "undo_error")}


SECOND_KEYS = ("attached_voices", "attached_faces", "new_people", "voice_disagreed", "skipped")
LIST_KEYS = ("linked", "made_off_camera", "detached_faces", "folded_face_rows", "conflicts", "kept_confirmed")


async def report(db: AsyncSession, run: IdentifyRelinkRun, *, item_limit: int = 300) -> dict:
    """Totals across finished assets plus people now left with no clips.
    The no-clips list is computed now, so it reflects the current library."""
    items = (await db.execute(select(IdentifyRelinkItem).where(
        IdentifyRelinkItem.run_id == run.id).order_by(IdentifyRelinkItem.position))).scalars().all()
    totals = {k: 0 for k in ("changed_assets", "changed_rows", "linked", "made_off_camera", "detached_faces",
                             "folded_face_rows", "kept_confirmed", "conflicts", "speakers_without_person",
                             "ambiguous_speakers")}
    second_totals = {k: 0 for k in SECOND_KEYS}
    affected: set[str] = set()
    skipped_reasons: dict[str, int] = {}
    changed, errors = [], []
    for it in items:
        r = it.result or {}
        if it.status == "skipped":
            reason = r.get("reason") or "skipped"
            skipped_reasons[reason] = skipped_reasons.get(reason, 0) + 1
        elif it.status in ("error", "undo_error"):
            errors.append({"media_id": it.media_id, "error": it.error})
        if it.status not in FORWARD_DONE:
            continue
        for k in totals:
            if k == "changed_assets":
                continue
            v = r.get(k)
            totals[k] += v if isinstance(v, int) else len(v or [])
        sp = r.get("second_pass") or {}
        for k in SECOND_KEYS:
            second_totals[k] += len(sp.get(k) or [])
        if r.get("changed_rows"):
            totals["changed_assets"] += 1
            changed.append({"media_id": it.media_id, **{k: r.get(k) for k in LIST_KEYS},
                            "second_pass": sp or None})
        affected.update(r.get("affected_people") or [])

    # Undo outcome, from the saved changes.
    undo = None
    if run.status in ("undoing", "undone"):
        rows = (await db.execute(select(IdentifyRelinkChange).where(
            IdentifyRelinkChange.run_id == run.id).order_by(IdentifyRelinkChange.media_id,
                                                             IdentifyRelinkChange.seq))).scalars().all()
        undo = {"restored": 0, "removed": 0, "skipped": [], "people_deleted": [], "people_kept": [],
                "pending": 0}
        for c in rows:
            u = c.undo or {}
            st = u.get("status")
            if c.kind == "person":
                if st == "deleted":
                    undo["people_deleted"].append({"id": c.person_id, "display_name": (c.after or {}).get("display_name")})
                elif st == "kept":
                    undo["people_kept"].append({"id": c.person_id, "reason": u.get("reason"),
                                                "display_name": (c.after or {}).get("display_name")})
                continue
            if st in ("restored", "removed"):
                undo[st] += 1
            elif st == "skipped":
                undo["skipped"].append({"media_id": c.media_id, "person_id": c.person_id,
                                        "kind": c.kind, "reason": u.get("reason")})
                if c.person_id:
                    affected.add(c.person_id)
            else:
                undo["pending"] += 1
        undo["skipped_truncated"] = max(0, len(undo["skipped"]) - item_limit)
        undo["skipped"] = undo["skipped"][:item_limit]

    titles = {}
    media = ({c["media_id"] for c in changed[:item_limit]} | {e["media_id"] for e in errors[:item_limit]}
             | {s["media_id"] for s in (undo or {}).get("skipped", [])})
    if media:
        titles = dict((await db.execute(text(
            "SELECT id, filename FROM media_assets WHERE id = ANY(:ids)"),
            {"ids": list(media)})).all())
    names: dict[str, str] = {}
    people_without_clips = []
    ref_people = set(affected)
    for c in changed[:item_limit]:
        for k in LIST_KEYS:
            ref_people.update(e.get("person_id") for e in (c[k] or []))
        for k in SECOND_KEYS:
            for e in ((c["second_pass"] or {}).get(k) or []):
                ref_people.update([e.get("person_id"), e.get("face_person_id")])
    ref_people.discard(None)
    if ref_people:
        rows = (await db.execute(text("""
            SELECT p.id, p.display_name, p.name_source, coalesce(p.status, 'active'), coalesce(p.anchor, FALSE),
                   (SELECT count(*) FROM person_appearances a WHERE a.person_id = p.id)
            FROM people p WHERE p.id = ANY(:ids)
        """), {"ids": list(ref_people)})).all()
        for pid, name, src, status, anchor, n in rows:
            names[pid] = name
            if int(n) == 0 and pid in affected:
                people_without_clips.append({"id": pid, "display_name": name, "name_source": src,
                                             "status": status, "anchor": bool(anchor)})
        people_without_clips.sort(key=lambda p: (p["name_source"] is None, p["display_name"]))

    def named(entries):
        return [{**e, "person_name": names.get(e.get("person_id")),
                 **({"face_person_name": names.get(e["face_person_id"])} if e.get("face_person_id") else {})}
                for e in (entries or [])]

    for c in changed:
        c["title"] = titles.get(c["media_id"])
        for k in LIST_KEYS:
            c[k] = named(c[k])
        if c["second_pass"]:
            c["second_pass"] = {k: named(c["second_pass"].get(k)) for k in SECOND_KEYS}
    for e in errors:
        e["title"] = titles.get(e["media_id"])
    if undo:
        for s_ in undo["skipped"]:
            s_["title"] = titles.get(s_["media_id"])
            s_["person_name"] = names.get(s_["person_id"])
    return {
        "second_pass_enabled": bool((run.scope or {}).get("second_pass")),
        "totals": totals,
        "second_pass_totals": second_totals,
        "skipped": skipped_reasons,
        "people_without_clips": people_without_clips,
        "changed_assets": changed[:item_limit],
        "changed_assets_truncated": max(0, len(changed) - item_limit),
        "errors": errors[:item_limit],
        "undo": undo,
    }


async def _publish(run: IdentifyRelinkRun, item_id: str, media_id: str, undo: bool) -> None:
    from .worker_client import BACKFILL_PRIORITY, _publish as publish
    kwargs = {"run_id": run.id, "item_id": item_id, "media_id": media_id}
    if not undo:
        kwargs["second_pass"] = bool((run.scope or {}).get("second_pass"))
    await publish(TASK_QUEUE, UNDO_TASK_NAME if undo else TASK_NAME, kwargs,
                  str(uuid.uuid4()), priority=BACKFILL_PRIORITY)


async def start_undo(db: AsyncSession, run: IdentifyRelinkRun) -> None:
    """Undo run: restore every asset's saved clips, newest asset first."""
    if run.status not in ("completed", "paused"):
        raise ScopeError(f"Only a completed or paused run can be undone (this one is {run.status})")
    other = (await db.execute(select(IdentifyRelinkRun.id).where(
        IdentifyRelinkRun.status.in_(ACTIVE), IdentifyRelinkRun.id != run.id))).scalars().first()
    if other:
        raise ScopeError("Another identify-only run is not finished")
    in_flight = (await db.execute(select(func.count()).where(
        IdentifyRelinkItem.run_id == run.id, IdentifyRelinkItem.status == "queued"))).scalar() or 0
    if in_flight:
        raise ScopeError(f"{in_flight} assets are still on the worker queue; try again when they finish")
    await db.execute(text("""
        UPDATE identify_relink_items SET status = 'undo_pending', attempts = 0, queued_at = NULL
        WHERE run_id = :run AND status = 'done'
          AND id IN (SELECT item_id FROM identify_relink_changes WHERE run_id = :run)
    """), {"run": run.id})
    run.status, run.paused_at, run.finished_at = "undoing", None, None


async def finish_undo(db: AsyncSession, run: IdentifyRelinkRun) -> None:
    """Delete each Person N the second pass created if nobody touched it
    (same name, name source, hint, status, confirmation, review flag and bio;
    never edited; no clips, voice samples, generations or Same-person
    answers). Others are kept. Each outcome is saved on its change row."""
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext('obtv_identify'))"))
    created = (await db.execute(select(IdentifyRelinkChange).where(
        IdentifyRelinkChange.run_id == run.id, IdentifyRelinkChange.kind == "person"))).scalars().all()
    deleted = 0
    for c in created:
        snap = c.after or {}
        row = (await db.execute(text("""
            SELECT display_name, name_source, name_hint, status, anchor, review_required, summary, updated_at,
                   (SELECT count(*) FROM person_appearances WHERE person_id = p.id),
                   (SELECT count(*) FROM voice_samples WHERE person_id = p.id)
                 + (SELECT count(*) FROM voice_generations WHERE person_id = p.id),
                   (SELECT count(*) FROM person_pair_decisions WHERE person_a = p.id OR person_b = p.id)
            FROM people p WHERE p.id = :pid
        """), {"pid": c.person_id})).fetchone()
        if row is None:
            c.undo = {"status": "kept", "reason": "no longer exists (merged or deleted since)"}
            continue
        keys = ("display_name", "name_source", "name_hint", "status", "anchor", "review_required", "summary",
                "updated_at")
        now = {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in zip(keys, row[:8])}
        changed = [k for k in keys if k in snap and now[k] != snap[k]]
        if not snap or "display_name" not in snap or "updated_at" not in snap:
            reason = "state at creation was not saved"
        elif changed:
            reason = "edited since the run (" + ", ".join(changed) + ")"
        elif row[8]:
            reason = f"has {row[8]} clips from other work"
        elif row[9]:
            reason = "has voice samples or generations"
        elif row[10]:
            reason = "has a Same-person answer"
        else:
            reason = None
        if reason:
            c.undo = {"status": "kept", "reason": reason}
            continue
        await db.execute(text("DELETE FROM people WHERE id = :pid"), {"pid": c.person_id})
        c.undo = {"status": "deleted"}
        deleted += 1
    run.status, run.finished_at = "undone", datetime.utcnow()
    from .people_maintenance import _audit
    c_ = await counts(db, run.id)
    _audit(db, run.created_by, f"/people/maintenance/identify-runs/{run.id}/undo", {
        "action": "identify-only run undone", "run_id": run.id, "people_deleted": deleted,
        "people_kept": len(created) - deleted, "undone_assets": c_["undone"], "undo_errors": c_["undo_error"],
    })


async def tick(db: AsyncSession) -> None:
    run = (await db.execute(select(IdentifyRelinkRun).where(IdentifyRelinkRun.status.in_(("running", "undoing")))
                            .order_by(IdentifyRelinkRun.created_at).limit(1))).scalars().first()
    if run is None:
        return
    undo = run.status == "undoing"
    st = UNDO if undo else FORWARD
    now = datetime.utcnow()
    # Items whose worker never reported back (worker restart, lost message).
    # The worker ignores items no longer queued, so sending again is safe.
    stale = (await db.execute(select(IdentifyRelinkItem).where(
        IdentifyRelinkItem.run_id == run.id, IdentifyRelinkItem.status == st["queued"],
        IdentifyRelinkItem.queued_at < now - REQUEUE_AFTER))).scalars().all()
    resend = []
    for it in stale:
        if it.attempts >= MAX_ATTEMPTS:
            it.status, it.error, it.finished_at = st["error"], "No result from the worker after 3 attempts", now
        else:
            it.attempts += 1
            it.queued_at = now
            resend.append(it)
    in_flight = (await db.execute(select(func.count()).where(
        IdentifyRelinkItem.run_id == run.id, IdentifyRelinkItem.status == st["queued"]))).scalar() or 0
    new = []
    # Undo goes one asset at a time, newest first, so a Person N matched on a
    # later asset is released before the asset that created it.
    limit = 1 if undo else IN_FLIGHT
    if in_flight < limit:
        order = IdentifyRelinkItem.position.desc() if undo else IdentifyRelinkItem.position
        new = (await db.execute(select(IdentifyRelinkItem).where(
            IdentifyRelinkItem.run_id == run.id, IdentifyRelinkItem.status == st["pending"])
            .order_by(order).limit(limit - in_flight))).scalars().all()
        for it in new:
            it.status, it.attempts, it.queued_at = st["queued"], it.attempts + 1, now
    if not new and not in_flight and not resend:
        left = (await db.execute(select(func.count()).where(
            IdentifyRelinkItem.run_id == run.id,
            IdentifyRelinkItem.status.in_((st["pending"], st["queued"]))))).scalar() or 0
        if not left:
            if undo:
                await finish_undo(db, run)
            else:
                run.status, run.finished_at = "completed", now
                from .people_maintenance import _audit
                c = await counts(db, run.id)
                _audit(db, run.created_by, f"/people/maintenance/identify-runs/{run.id}", {
                    "action": "identify-only run completed", "scope": run.scope_kind, **(run.scope or {}),
                    "assets": run.total, **c,
                })
    sends = [(it.id, it.media_id) for it in [*resend, *new]]
    await db.commit()
    for item_id, media_id in sends:
        try:
            await _publish(run, item_id, media_id, undo)
        except Exception:  # noqa: BLE001 — stays queued; re-sent after REQUEUE_AFTER
            logger.exception("identify-only run %s: publish failed for %s", run.id, media_id)


async def loop() -> None:
    from .database import AsyncSessionLocal
    while True:
        try:
            async with AsyncSessionLocal() as db:
                await tick(db)
        except Exception:  # noqa: BLE001 — never let the loop die
            logger.exception("identify-only run loop error")
        await asyncio.sleep(TICK_SECONDS)


async def set_paused(db: AsyncSession, run: IdentifyRelinkRun, paused: bool) -> None:
    if paused:
        if run.status != "running":
            raise ScopeError(f"Run is {run.status}")
        run.status, run.paused_at = "paused", datetime.utcnow()
    else:
        if run.status != "paused":
            raise ScopeError(f"Run is {run.status}")
        other = (await db.execute(select(IdentifyRelinkRun.id).where(
            IdentifyRelinkRun.status.in_(ACTIVE), IdentifyRelinkRun.id != run.id))).scalars().first()
        if other:
            raise ScopeError("Another identify-only run is not finished")
        run.status, run.paused_at = "running", None
