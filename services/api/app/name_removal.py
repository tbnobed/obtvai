"""Remove name: a person goes back to Unidentified ("Person N") and the old
name stays on them only as a "legacy transcript guess" suggestion — never
applied, never used for matching. Same effect as the Duplicate names job's
remove-name step, also usable from Select mode and for a whole name group
("None of these are this person", which additionally rejects the name).

Every removal is recorded per batch so it can be undone (whole batch, or
one person from their page). A rejected name stops identification from
giving that name (or an approved spelling of it) to anyone from a
transcript; it is kept as a legacy suggestion instead.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from .identity_rules import is_machine_label, normalize_name

LEGACY_HINT = "legacy_transcript_guess"


def is_protected(p) -> bool:
    """Named or confirmed by hand: the UI warns before removing these."""
    return p.name_source == "manual" or bool(p.anchor)


def has_removable_name(p) -> bool:
    return p.name_source is not None and not is_machine_label(p.display_name)


async def next_person_number(db: AsyncSession) -> int:
    n = (await db.execute(text(
        "SELECT max(substring(display_name from '^Person ([0-9]+)$')::bigint) FROM people "
        "WHERE display_name ~ '^Person [0-9]+$'"
    ))).scalar()
    total = (await db.execute(text("SELECT count(*) FROM people"))).scalar() or 0
    return int(max(n or 0, total)) + 1


async def remove_names(db: AsyncSession, people: list, *, actor_name: str | None, via: str,
                       batch_id: str | None = None) -> tuple[str, list[dict]]:
    """Caller holds the identify lock and has already decided which people
    qualify. Confirmed people lose the confirmation flag (they would stay in
    Named otherwise); their confirmed samples are kept so undo restores them."""
    from .models import PersonNameRemoval
    batch_id = batch_id or str(uuid.uuid4())
    number = await next_person_number(db)
    removed = []
    for p in people:
        old_name, old_source, old_anchor = p.display_name, p.name_source, bool(p.anchor)
        p.display_name, p.name_source = f"Person {number}", None
        p.name_hint, p.name_hint_source = old_name, LEGACY_HINT
        p.review_required = False
        p.anchor = False
        number += 1
        db.add(PersonNameRemoval(batch_id=batch_id, person_id=p.id, old_name=old_name,
                                 old_name_source=old_source, old_anchor=old_anchor,
                                 new_name=p.display_name, via=via, created_by=actor_name))
        removed.append({"id": p.id, "old_name": old_name, "new_name": p.display_name,
                        "was_manual": old_source == "manual", "was_confirmed": old_anchor})
    return batch_id, removed


def _still_removed(p, rec) -> bool:
    return (p is not None and p.display_name == rec.new_name and p.name_source is None
            and p.name_hint == rec.old_name and p.name_hint_source == LEGACY_HINT)


async def _restore(db, p, rec) -> None:
    p.display_name, p.name_source = rec.old_name, rec.old_name_source
    p.name_hint, p.name_hint_source = None, None
    if rec.old_anchor and p.anchor_samples:
        # Prints may have blended new clips while unconfirmed: rebuild the
        # fixed centroid from the confirmed samples only.
        from .people_maintenance import rebuild_anchor_centroid
        p.anchor = True
        await rebuild_anchor_centroid(db, p)


async def undo_batch(db: AsyncSession, batch_id: str) -> dict:
    """Give the names back to everyone in the batch who still carries the
    placeholder and legacy suggestion it gave them; lift a name rejection
    made by the same batch."""
    from .models import Person, PersonNameRemoval, PersonRejectedName
    recs = (await db.execute(select(PersonNameRemoval).where(
        PersonNameRemoval.batch_id == batch_id, PersonNameRemoval.undone_at.is_(None)))).scalars().all()
    restored, skipped = [], []
    for rec in recs:
        p = await db.get(Person, rec.person_id)
        if not _still_removed(p, rec):
            skipped.append({"id": rec.person_id, "reason": "renamed, merged or deleted since"})
            continue
        await _restore(db, p, rec)
        rec.undone_at = datetime.utcnow()
        restored.append({"id": p.id, "name": p.display_name})
    rejected = (await db.execute(select(PersonRejectedName).where(
        PersonRejectedName.batch_id == batch_id))).scalars().all()
    lifted = [r.name for r in rejected]
    for r in rejected:
        await db.delete(r)
    return {"restored": restored, "skipped": skipped, "rejections_lifted": lifted}


async def restore_person(db: AsyncSession, person_id: str) -> dict | None:
    """Undo the most recent removal for one person. Returns None when there
    is nothing to restore."""
    from .models import Person, PersonNameRemoval
    p = await db.get(Person, person_id)
    if p is None:
        return None
    rec = (await db.execute(select(PersonNameRemoval).where(
        PersonNameRemoval.person_id == person_id, PersonNameRemoval.undone_at.is_(None))
        .order_by(PersonNameRemoval.created_at.desc()).limit(1))).scalar_one_or_none()
    if rec is None or not _still_removed(p, rec):
        return None
    await _restore(db, p, rec)
    rec.undone_at = datetime.utcnow()
    return {"id": p.id, "name": p.display_name, "batch_id": rec.batch_id}


async def reject_name(db: AsyncSession, name: str, key: str, *, actor_name: str | None,
                      batch_id: str, report_id: str | None) -> None:
    from .models import PersonRejectedName
    existing = await db.get(PersonRejectedName, key)
    if existing:
        existing.name, existing.batch_id, existing.report_id = name, batch_id, report_id
        existing.rejected_by, existing.created_at = actor_name, datetime.utcnow()
    else:
        db.add(PersonRejectedName(name_key=key, name=name, batch_id=batch_id, report_id=report_id,
                                  rejected_by=actor_name))


def name_key(name: str) -> str:
    return normalize_name(name)
