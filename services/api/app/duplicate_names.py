"""Duplicate names maintenance job (report first, apply per section).

Cleans up people named by the transcript-guess logic: several people carry
the same name (or an approved spelling variant of it) although only one of
them is the confirmed person. Every decision is made from FACES against the
confirmed person's confirmed face centroid — never from voice similarity.

Per non-confirmed member of a name group with exactly one confirmed person
(anchor with a confirmed face):
  merge   every clip has a face and every face matches (>= FACE_SIM)
  unname  every clip has a face and every face is clearly someone else
          (<= DUP_CLEARLY_NOT): name removed, kept as a legacy suggestion
  queue   voice-only (no face clips): goes to "Same person?" for the editor
  list    everything else (in-between faces, mixed clusters, people named or
          confirmed by hand, faces that cannot be compared) — no change
Merged clips are NOT confirmed and do not change the target's anchor.

Other sections: spelling variants (approved per group; approval records the
equivalence and then treats the group exactly like an exact-name group),
machine labels used as names, and every transcript-guessed name (bulk move
to "Not reviewed").
"""
from __future__ import annotations

import difflib
import re
from datetime import datetime

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from .identity_rules import STATUS_ACTIVE, STATUS_HELD, is_machine_label, normalize_name

FACE_SIM = 0.55
CLEARLY_NOT = 0.11
LEGACY_HINT = "legacy_transcript_guess"
VARIANT_RATIO = 0.85
VARIANT_LAST_RATIO = 0.8
MAX_THUMBS = 8

SECTIONS = ("merge", "unname", "queue", "machine", "legacy")


# ── pure helpers (unit-tested) ───────────────────────────────────────────────

def _unit(v):
    import numpy as np
    a = np.asarray(v, dtype=np.float32)
    n = float(np.linalg.norm(a))
    return a / n if n > 0 else None


def has_face_sample(samples) -> bool:
    return any(isinstance(s, dict) and (s.get("face_cluster_id") or s.get("kind") == "photo")
               for s in (samples or []))


def classify_member(person: dict, clips: list[dict], target_face) -> dict:
    """Decide what happens to one non-confirmed member. clips: one dict per
    appearance {appearance_id, face (list|None), has_cluster, speaker,
    thumbnail_url, media_title}."""
    out = {"action": "list", "reason": "", "face_clips": 0, "matching_clips": 0,
           "voice_only_clips": 0, "face_min": None, "face_max": None, "clips": []}
    if person["anchor"]:
        out["reason"] = "has confirmed clips"
        return out
    if person["name_source"] == "manual":
        out["reason"] = "named by hand"
        return out
    if not clips:
        out["reason"] = "no clips"
        return out
    t = _unit(target_face) if target_face else None
    sims, unverifiable = [], 0
    for c in clips:
        if not c["has_cluster"]:
            out["voice_only_clips"] += 1
            continue
        v = _unit(c["face"]) if c.get("face") else None
        if t is None or v is None or v.shape != t.shape:
            unverifiable += 1
            continue
        s = round(float(t @ v), 3)
        sims.append(s)
        if len(out["clips"]) < MAX_THUMBS:
            out["clips"].append({"thumbnail_url": c.get("thumbnail_url"), "media_title": c.get("media_title"),
                                 "face_similarity": s})
    out["face_clips"] = len(sims)
    out["matching_clips"] = sum(1 for s in sims if s >= FACE_SIM)
    if sims:
        out["face_min"], out["face_max"] = min(sims), max(sims)
    if unverifiable:
        out["reason"] = f"{unverifiable} face clip(s) cannot be compared"
    elif not sims:
        out["action"], out["reason"] = "queue", "voice only — no face to compare"
    elif out["voice_only_clips"]:
        out["reason"] = f"mixed: {len(sims)} face clip(s) and {out['voice_only_clips']} voice-only clip(s)"
    elif all(s >= FACE_SIM for s in sims):
        out["action"], out["reason"] = "merge", f"face matches in all {len(sims)} clip(s)"
    elif all(s <= CLEARLY_NOT for s in sims):
        out["action"], out["reason"] = "unname", f"face clearly someone else in all {len(sims)} clip(s)"
    elif any(s >= FACE_SIM for s in sims):
        out["reason"] = f"mixed: {out['matching_clips']} of {len(sims)} clips match"
    else:
        out["reason"] = "face similarity between 0.11 and 0.55"
    return out


def find_variant_groups(keys: list[str]) -> list[list[str]]:
    """Group near-identical normalized names (spelling variants)."""
    buckets: dict[tuple, list[str]] = {}
    for k in keys:
        toks = k.split()
        if len(toks) < 2:
            continue
        buckets.setdefault((toks[0][0], toks[-1][0], len(toks)), []).append(k)
    parent = {k: k for k in keys}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for members in buckets.values():
        members.sort()
        for i, a in enumerate(members):
            for b in members[i + 1:]:
                if abs(len(a) - len(b)) > 3:
                    continue
                if difflib.SequenceMatcher(None, a, b).ratio() < VARIANT_RATIO:
                    continue
                if difflib.SequenceMatcher(None, a.split()[-1], b.split()[-1]).ratio() < VARIANT_LAST_RATIO:
                    continue
                parent[find(a)] = find(b)
    comps: dict[str, list[str]] = {}
    for k in keys:
        comps.setdefault(find(k), []).append(k)
    return [sorted(c) for c in comps.values() if len(c) > 1]


def _brief(p: dict) -> dict:
    return {"id": p["id"], "display_name": p["name"], "name_source": p["name_source"],
            "thumbnail_url": p["thumbnail_url"], "asset_count": p["assets"],
            "total_speaking_seconds": round(p["speaking"], 1), "anchor": p["anchor"]}


def _pick_target(members: list[dict]) -> tuple[dict | None, str]:
    confirmed = [p for p in members if p["anchor"]]
    with_face = [p for p in confirmed if has_face_sample(p["anchor_samples"]) and p["face"]]
    if len(confirmed) > 1:
        return None, "several confirmed people share this name — decide by hand"
    if not with_face:
        if confirmed:
            return None, "the confirmed person has no confirmed face yet — use Review and confirm"
        return None, "nobody with this name is confirmed — confirm the real person, then run this again"
    return with_face[0], ""


def _member_entries(members, target, clips_by_person):
    out = []
    for p in members:
        if target and p["id"] == target["id"]:
            continue
        clips = clips_by_person.get(p["id"], [])
        if target is None:
            c = {"action": "list", "reason": "", "face_clips": 0, "matching_clips": 0, "voice_only_clips": 0,
                 "face_min": None, "face_max": None, "clips": []}
        else:
            c = classify_member(p, clips, target["face"])
        out.append({**_brief(p), **c, "name_key": normalize_name(p["name"]),
                    "appearance_ids": sorted(x["appearance_id"] for x in clips)})
    order = {"merge": 0, "unname": 1, "queue": 2, "list": 3}
    out.sort(key=lambda m: (order[m["action"]], -m["asset_count"]))
    return out


def compute_duplicate_names_report(people: list[dict], clips_by_person: dict[str, list[dict]],
                                   equivalences: dict[str, str]) -> dict:
    canon = lambda k: equivalences.get(k, k)  # noqa: E731
    named = [p for p in people if p["name_source"] is not None and not is_machine_label(p["name"])]
    by_key: dict[str, list[dict]] = {}
    for p in named:
        by_key.setdefault(canon(normalize_name(p["name"])), []).append(p)

    groups = []
    for key, members in by_key.items():
        if len(members) < 2:
            continue
        target, why = _pick_target(members)
        groups.append({
            "id": f"name:{key}", "name": (target or max(members, key=lambda p: p["assets"]))["name"],
            "spellings": sorted({p["name"] for p in members}),
            "target": _brief(target) if target else None, "target_reason": why,
            "members": _member_entries(members, target, clips_by_person),
        })
    groups.sort(key=lambda g: -len(g["members"]))

    variants = []
    for comp in find_variant_groups(sorted(by_key)):
        members = [p for k in comp for p in by_key[k]]
        target, why = _pick_target(members)
        tkey = canon(normalize_name(target["name"])) if target else None
        others = [p for p in members if target is None or canon(normalize_name(p["name"])) != tkey]
        variants.append({
            "id": "variant:" + "|".join(comp),
            "spellings": sorted({p["name"] for p in members}),
            "canonical_name": target["name"] if target else None,
            "target": _brief(target) if target else None, "target_reason": why,
            "approvable": target is not None,
            "members": _member_entries(others, target, clips_by_person),
        })
    variants.sort(key=lambda v: (not v["approvable"], -len(v["members"])))

    machine = [_brief(p) for p in people
               if p["name_source"] is not None and p["name_source"] != "manual" and not p["anchor"]
               and is_machine_label(p["name"]) and not re.match(r"(?i)^person ?\d+$", p["name"] or "")]
    legacy = [{"id": p["id"], "display_name": p["name"], "asset_count": p["assets"], "anchor": p["anchor"],
               "review_required": p["review_required"]}
              for p in people if p["name_source"] == "auto" and not is_machine_label(p["name"])]
    legacy.sort(key=lambda p: (p["display_name"].lower(), -p["asset_count"]))

    members = [m for g in groups for m in g["members"]]
    count = lambda a: sum(1 for m in members if m["action"] == a)  # noqa: E731
    return {
        "groups": groups, "variants": variants, "machine_labels": machine, "legacy": legacy,
        "counts": {
            "names": len(groups), "merge": count("merge"), "unname": count("unname"), "queue": count("queue"),
            "listed": count("list"), "variant_groups": len(variants),
            "variant_groups_approvable": sum(1 for v in variants if v["approvable"]),
            "machine_labels": len(machine), "legacy_names": len(legacy),
            "legacy_movable": sum(1 for p in legacy if not p["anchor"] and not p["review_required"]),
        },
        "note": "Merge, remove-name and queue decisions come only from faces compared with the confirmed "
                "person's confirmed face. Merged clips are not confirmed and never change the confirmed "
                "person's face or voice print; merges can be undone from the person's page. Removed names "
                "stay on the person as a suggestion marked \"legacy transcript guess\" — never applied, "
                "never used for matching. Nothing changes until you apply a section.",
    }


# ── database loading ─────────────────────────────────────────────────────────

async def load_equivalences(db: AsyncSession) -> dict[str, str]:
    from .models import PersonNameEquivalence
    rows = (await db.execute(select(PersonNameEquivalence.alias_key, PersonNameEquivalence.canonical_key))).all()
    return {a: c for a, c in rows}


async def load_clips(db: AsyncSession, person_ids: list[str]) -> dict[str, list[dict]]:
    from .models import FaceCluster, MediaAsset, PersonAppearance
    out: dict[str, list[dict]] = {}
    for start in range(0, len(person_ids), 1000):
        chunk = person_ids[start:start + 1000]
        rows = (await db.execute(
            select(PersonAppearance.id, PersonAppearance.person_id, PersonAppearance.speaker_label,
                   PersonAppearance.face_cluster_id, FaceCluster.embedding, FaceCluster.thumbnail_url,
                   MediaAsset.filename)
            .outerjoin(FaceCluster, FaceCluster.cluster_id == PersonAppearance.face_cluster_id)
            .join(MediaAsset, MediaAsset.id == PersonAppearance.media_id)
            .where(PersonAppearance.person_id.in_(chunk))
        )).all()
        for aid, pid, spk, cid, emb, thumb, title in rows:
            out.setdefault(pid, []).append({
                "appearance_id": aid, "face": emb, "has_cluster": bool(cid), "speaker": bool(spk),
                "thumbnail_url": thumb, "media_title": title,
            })
    return out


async def create(db: AsyncSession, people: list[dict]) -> dict:
    from fastapi.concurrency import run_in_threadpool
    equivalences = await load_equivalences(db)
    ids = [p["id"] for p in people if p["name_source"] is not None and not is_machine_label(p["name"])]
    clips = await load_clips(db, ids)
    return await run_in_threadpool(compute_duplicate_names_report, people, clips, equivalences)


# ── apply ────────────────────────────────────────────────────────────────────

async def _next_person_number(db: AsyncSession) -> int:
    n = (await db.execute(text(
        "SELECT max(substring(display_name from '^Person ([0-9]+)$')::bigint) FROM people "
        "WHERE display_name ~ '^Person [0-9]+$'"
    ))).scalar()
    total = (await db.execute(text("SELECT count(*) FROM people"))).scalar() or 0
    return int(max(n or 0, total)) + 1


async def apply(db: AsyncSession, row, item_ids: list[str] | None, *, actor, audit, merge_into) -> dict:
    """Apply selected items. item_ids: '<section>:<person id>', '<section>:*'
    or 'variant:<group id>'. Re-applying an item is a no-op. The report stays
    open so other sections can be applied later."""
    from .models import Person, PersonAppearance, PersonNameEquivalence
    report = row.report or {}
    prev = dict(row.result or {})
    done = set(prev.get("applied_ids") or [])
    wanted = list(item_ids or [])
    if not wanted:
        raise ValueError("Choose a section or group to apply")

    tasks: list[tuple[str, dict, dict | None]] = []   # (item id, member, target)
    variant_approvals = []
    by_section = {s: [] for s in SECTIONS}
    for g in report.get("groups", []):
        for m in g["members"]:
            if m["action"] in by_section:
                by_section[m["action"]].append((f"{m['action']}:{m['id']}", m, g.get("target")))
    for m in report.get("machine_labels", []):
        by_section["machine"].append((f"machine:{m['id']}", m, None))
    for m in report.get("legacy", []):
        by_section["legacy"].append((f"legacy:{m['id']}", m, None))
    variants = {v["id"]: v for v in report.get("variants", [])}
    groups = {g["id"]: g for g in report.get("groups", [])}
    rejections = []
    for w in wanted:
        sec, _, rest = w.partition(":")
        if sec == "reject":
            if rest not in groups:
                raise ValueError(f"Unknown name group {rest}")
            rejections.append(groups[rest])
            continue
        if sec == "variant":
            v = variants.get(w)
            if not v:
                raise ValueError(f"Unknown variant group {w}")
            if not v["approvable"]:
                raise ValueError(f"{', '.join(v['spellings'])}: no single confirmed person to keep")
            variant_approvals.append(v)
            for m in v["members"]:
                if m["action"] in ("merge", "unname", "queue"):
                    tasks.append((f"{w}#{m['action']}:{m['id']}", m, v["target"]))
            continue
        if sec not in by_section:
            raise ValueError(f"Unknown item {w}")
        tasks += [t for t in by_section[sec] if rest == "*" or t[0] == w]

    user = getattr(actor, "username", actor if isinstance(actor, str) else None)

    applied, skipped, queued, unnamed, equiv = [], [], [], [], []
    rejected_out = []
    for g in rejections:
        item = f"reject:{g['id']}"
        if item in done:
            continue
        from . import name_removal as nr
        people = []
        for m in g["members"]:
            if m["anchor"] or m["name_source"] != "auto":
                continue  # named or confirmed by hand: not touched
            p = await db.get(Person, m["id"])
            if (not p or p.status not in (STATUS_ACTIVE, STATUS_HELD) or p.anchor
                    or p.name_source != "auto" or p.display_name != m["display_name"]):
                skipped.append({"id": f"{item}:{m['id']}", "reason": "renamed, confirmed or removed since the report"})
                continue
            people.append(p)
        batch_id, removed = await nr.remove_names(db, people, actor_name=user, via=f"duplicate-names {row.id} none-of-these")
        key = g["id"].split(":", 1)[1]
        await nr.reject_name(db, g["name"], key, actor_name=user, batch_id=batch_id, report_id=row.id)
        unnamed += [{**r, "batch_id": batch_id} for r in removed]
        rejected_out.append({"group_id": g["id"], "name": g["name"], "batch_id": batch_id, "removed": len(removed)})
        applied.append(item)
        await db.flush()

    number = await _next_person_number(db)
    for v in variant_approvals:
        if v["id"] in done:
            continue
        target = await db.get(Person, v["target"]["id"])
        if not target or not target.anchor:
            skipped.append({"id": v["id"], "reason": "confirmed person changed since the report"})
            continue
        ckey = normalize_name(target.display_name)
        for spelling in v["spellings"]:
            key = normalize_name(spelling)
            if key == ckey:
                continue
            existing = await db.get(PersonNameEquivalence, key)
            if existing:
                existing.canonical_key, existing.canonical_name = ckey, target.display_name
                existing.approved_by, existing.report_id = user, row.id
            else:
                db.add(PersonNameEquivalence(alias_key=key, alias_name=spelling, canonical_key=ckey,
                                             canonical_name=target.display_name, approved_by=user,
                                             report_id=row.id))
            equiv.append({"alias": spelling, "canonical": target.display_name})
        applied.append(v["id"])

    for item_id, m, tgt in tasks:
        if item_id in done or item_id in applied:
            continue
        action = item_id.split("#")[-1].split(":")[0]
        p = await db.get(Person, m["id"])
        if not p or p.status not in (STATUS_ACTIVE, STATUS_HELD):
            skipped.append({"id": item_id, "reason": "person no longer active"})
            continue
        if action == "legacy":
            if p.anchor or p.name_source != "auto" or p.display_name != m["display_name"]:
                skipped.append({"id": item_id, "reason": "confirmed or renamed since the report"})
                continue
            p.review_required = True
            applied.append(item_id)
            continue
        if p.anchor or p.name_source != m["name_source"] or p.display_name != m["display_name"]:
            skipped.append({"id": item_id, "reason": "renamed or confirmed since the report"})
            continue
        if action == "machine":
            p.display_name, p.name_source = f"Person {number}", None
            number += 1
            applied.append(item_id)
            continue
        current = sorted(a for (a,) in (await db.execute(
            select(PersonAppearance.id).where(PersonAppearance.person_id == p.id))).all())
        if current != m["appearance_ids"]:
            skipped.append({"id": item_id, "reason": "clips changed since the report — run a new dry run"})
            continue
        if action == "unname":
            old = p.display_name
            p.display_name, p.name_source = f"Person {number}", None
            p.name_hint, p.name_hint_source = old, LEGACY_HINT
            p.review_required = False
            unnamed.append({"id": p.id, "old_name": old, "new_name": p.display_name})
            number += 1
            applied.append(item_id)
            continue
        target = await db.get(Person, tgt["id"]) if tgt else None
        if not target or not target.anchor or target.status not in (STATUS_ACTIVE, STATUS_HELD):
            skipped.append({"id": item_id, "reason": "confirmed person changed since the report"})
            continue
        if action == "queue":
            queued.append({"a": target.id, "b": p.id})
            applied.append(item_id)
        elif action == "merge":
            # confirmed=False: merged clips are not confirmed samples, and the
            # anchored target's prints are rebuilt only from its own samples.
            await merge_into(db, target, p, actor=actor, via=f"duplicate-names {row.id}",
                             confirmed=False, detail={"report_id": row.id, "reason": m["reason"]})
            applied.append(item_id)
        await db.flush()

    audit(db, actor, "/people/maintenance/duplicate-names/apply", {
        "action": "duplicate_names", "report_id": row.id, "items": wanted[:50], "applied": len(applied),
        "unnamed": unnamed[:500], "queued_for_review": len(queued), "equivalences": equiv,
        "rejected_names": rejected_out,
        "undo": "Unmerge from the person's page; removed names: "
                f"python -m app.people_maintenance duplicate-names --undo-unname {row.id}"
                + "".join(f"; None of these ({r['name']}): POST /api/people/name-removals/{r['batch_id']}/undo"
                          for r in rejected_out),
    })
    result = {
        "applied_ids": sorted(done | set(applied)),
        "applied": len(applied),
        "skipped": skipped,
        "queued_pairs": (prev.get("queued_pairs") or []) + queued,
        "unnamed": (prev.get("unnamed") or []) + unnamed,
        "equivalences": (prev.get("equivalences") or []) + equiv,
        "rejected_names": (prev.get("rejected_names") or []) + rejected_out,
    }
    row.result = result
    row.applied_at = datetime.utcnow()
    row.applied_by = user
    return {"applied": len(applied), "skipped": skipped, "queued_for_review": len(queued),
            "unnamed": len(unnamed), "equivalences": len(equiv), "rejected_names": rejected_out}


async def undo_unname(db: AsyncSession, row) -> int:
    """Give removed names back (as automatic names) to people that still carry
    the placeholder and legacy suggestion this report gave them."""
    from .models import Person
    n = 0
    for u in (row.result or {}).get("unnamed", []):
        p = await db.get(Person, u["id"])
        if p and p.display_name == u["new_name"] and p.name_hint_source == LEGACY_HINT and p.name_source is None:
            p.display_name, p.name_source = u["old_name"], "auto"
            p.name_hint, p.name_hint_source = None, None
            n += 1
    return n
