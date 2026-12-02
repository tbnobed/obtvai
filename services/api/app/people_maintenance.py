"""People control: anchors, merges, review queue and manual maintenance jobs.

Maintenance jobs (merge, cleanup, stats) NEVER run automatically — not on
deploy, not on startup. They are triggered by an admin from the People page
or via the CLI:

    python -m app.people_maintenance merge             # dry run → report id
    python -m app.people_maintenance merge --apply ID  # after reviewing
    python -m app.people_maintenance cleanup           # dry run → report id
    python -m app.people_maintenance cleanup --apply ID
    python -m app.people_maintenance face-names        # voice-named faces vs face anchors
    python -m app.people_maintenance face-names --apply ID
    python -m app.people_maintenance stats             # derived stats + portraits

Dry runs only write a report row. Applying requires the reviewed report's id
again (explicit confirmation); every merge is audit-logged and reversible
with unmerge; cleanup archives (never deletes) and keeps prints as rejected.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta

from sqlalchemy import func, select, text, update as sa_update
from sqlalchemy.ext.asyncio import AsyncSession

from .audit import add_audit_entry
from .identity_rules import (
    BLOCKING_STATUSES, STATUS_ACTIVE, STATUS_ARCHIVED, STATUS_HELD,
    is_low_evidence, is_machine_label, normalize_name, quality_score,
)
from .models import (
    FaceCluster, MediaAsset, PeopleMaintenanceReport, Person, PersonAppearance,
    PersonPairDecision, VoiceSample,
)

logger = logging.getLogger(__name__)

IDENTIFY_LOCK = "SELECT pg_advisory_xact_lock(hashtext('obtv_identify'))"

# Same thresholds/vetoes as the identify worker.
VOICE_SIM = 0.75
FACE_SIM = 0.55
FACE_VETO = 0.15
VOICE_VETO = 0.20
# Unnamed → named proposals need a clearly stronger match than ingest uses.
PROPOSE_VOICE_SIM = 0.82
PROPOSE_FACE_SIM = 0.65
REPORT_MAX_AGE = timedelta(days=7)
# Removed transcript-guess names kept as suggestions (Duplicate names job).
LEGACY_HINT = "legacy_transcript_guess"


# ── small helpers ────────────────────────────────────────────────────────────

def _avg_norm(vectors: list) -> list | None:
    vecs = [v for v in vectors if v]
    if not vecs:
        return None
    dim = len(vecs[0])
    vecs = [v for v in vecs if len(v) == dim]
    avg = [sum(col) / len(vecs) for col in zip(*vecs)]
    norm = sum(v * v for v in avg) ** 0.5
    if norm <= 0:
        return None
    return [v / norm for v in avg]


def _blend(a, b):
    if not a:
        return b
    if not b or len(a) != len(b):
        return a
    merged = [(x + y) / 2.0 for x, y in zip(a, b)]
    norm = sum(v * v for v in merged) ** 0.5
    return a if norm <= 0 else [v / norm for v in merged]


def is_real_name(person: Person) -> bool:
    return person.name_source is not None and not is_machine_label(person.display_name)


def confidence_label(c: float) -> str:
    return "high" if c >= 0.5 else "medium" if c >= 0.25 else "low"


def _sample_key(s: dict) -> tuple:
    return (s.get("kind") or "clip", s.get("media_id"), s.get("speaker_label"), s.get("face_cluster_id"))


def _actor_name(actor) -> str | None:
    return actor if isinstance(actor, str) else getattr(actor, "username", None)


def _audit(db, actor, path: str, detail: dict) -> None:
    add_audit_entry(
        db, actor=None if isinstance(actor, str) else actor, username=_actor_name(actor),
        method="POST", path=path, detail=json.dumps(detail, default=str),
    )


# ── anchors ──────────────────────────────────────────────────────────────────

async def rebuild_anchor_centroid(db: AsyncSession, person: Person) -> None:
    """An anchor's prints are a fixed centroid built ONLY from its confirmed
    samples (clips the user confirmed + enrollment photos). Identification
    never blends new clips into it."""
    samples = list(person.anchor_samples or [])
    media_ids = {s["media_id"] for s in samples if s.get("media_id") and s.get("speaker_label")}
    cluster_ids = [s["face_cluster_id"] for s in samples if s.get("face_cluster_id")]
    assets = {}
    if media_ids:
        assets = {m.id: m for m in (await db.execute(
            select(MediaAsset).where(MediaAsset.id.in_(media_ids)))).scalars()}
    clusters = {}
    if cluster_ids:
        clusters = {c.cluster_id: c for c in (await db.execute(
            select(FaceCluster).where(FaceCluster.cluster_id.in_(cluster_ids)))).scalars()}
    voices, faces = [], []
    for s in samples:
        if s.get("kind") == "photo" and s.get("face_embedding"):
            faces.append(s["face_embedding"])
            continue
        if s.get("speaker_label"):
            a = assets.get(s.get("media_id"))
            emb = (a.speaker_embeddings or {}).get(s["speaker_label"]) if a else None
            if emb:
                voices.append(emb)
        if s.get("face_cluster_id"):
            c = clusters.get(s["face_cluster_id"])
            if c and c.embedding:
                faces.append(c.embedding)
    v, f = _avg_norm(voices), _avg_norm(faces)
    # Keep the existing print for a modality with no confirmed samples (e.g.
    # a confirmed face-only person keeps its voice print unset/unchanged).
    if v:
        person.voice_embedding = v
    if f:
        person.face_embedding = f


async def confirm_samples(db: AsyncSession, person: Person, samples: list[dict], *, actor, via: str) -> int:
    """Add confirmed samples, make the person an anchor and rebuild its
    centroid. Returns how many new samples were added."""
    now = datetime.utcnow().isoformat()
    existing = list(person.anchor_samples or [])
    keys = {_sample_key(s) for s in existing}
    added = 0
    for s in samples:
        s = {k: v for k, v in s.items() if v is not None}
        s.setdefault("kind", "clip")
        if _sample_key(s) in keys:
            continue
        s.update({"confirmed_by": _actor_name(actor), "confirmed_at": now, "via": via})
        existing.append(s)
        keys.add(_sample_key(s))
        added += 1
    person.anchor_samples = existing
    person.anchor = bool(existing)
    if person.anchor:
        person.review_required = False
    if person.status in (STATUS_HELD,):
        person.status = STATUS_ACTIVE
        person.held_reason = None
        person.status_changed_at = datetime.utcnow()
    await rebuild_anchor_centroid(db, person)
    return added


async def current_samples(db: AsyncSession, person_id: str) -> list[dict]:
    apps = (await db.execute(select(PersonAppearance).where(PersonAppearance.person_id == person_id))).scalars()
    return [
        {"media_id": a.media_id, "speaker_label": a.speaker_label, "face_cluster_id": a.face_cluster_id}
        for a in apps
    ]


# ── merge / unmerge ──────────────────────────────────────────────────────────

async def merge_into(db: AsyncSession, target: Person, source: Person, *, actor, via: str,
                     confirmed: bool = False, detail: dict | None = None) -> None:
    """Move every appearance of `source` onto `target` and delete `source`.
    Caller holds the identify advisory lock and commits. Each moved
    appearance remembers its original owner (merged_from) so unmerge can
    restore it, including anchor state. `confirmed` = the user said these are
    the same person, so the source's clips become confirmed samples."""
    source_info = {
        "person_id": source.id,
        "display_name": source.display_name,
        "name_source": source.name_source,
        "status": source.status,
        "anchor": bool(source.anchor),
        "anchor_samples": source.anchor_samples or [],
        "name_hint": source.name_hint,
    }
    moved = await current_samples(db, source.id)
    await db.execute(
        sa_update(PersonAppearance)
        .where(PersonAppearance.person_id == source.id, PersonAppearance.merged_from.is_(None))
        .values(merged_from=source_info)
    )
    await db.execute(
        sa_update(PersonAppearance).where(PersonAppearance.person_id == source.id).values(person_id=target.id)
    )
    await db.execute(
        sa_update(VoiceSample).where(VoiceSample.person_id == source.id).values(person_id=target.id)
    )
    if not target.thumbnail_url and source.thumbnail_url:
        target.thumbnail_url = source.thumbnail_url

    inherit = list(source.anchor_samples or [])
    if confirmed:
        inherit += moved
    if target.anchor or inherit:
        if inherit:
            await confirm_samples(db, target, inherit, actor=actor, via=via)
        else:
            await rebuild_anchor_centroid(db, target)
    else:
        target.face_embedding = _blend(target.face_embedding, source.face_embedding)
        target.voice_embedding = _blend(target.voice_embedding, source.voice_embedding)
    await db.delete(source)
    await db.flush()
    _audit(db, actor, f"/people/{target.id}/merge", {
        "action": "merge", "via": via, "target": {"id": target.id, "name": target.display_name},
        "source": {"id": source_info["person_id"], "name": source_info["display_name"]},
        "clips_moved": len(moved), "confirmed": confirmed,
        "undo": f"Unmerge '{source_info['display_name']}' from {target.display_name}'s page",
        **(detail or {}),
    })


async def identity_from_appearances(apps, db: AsyncSession):
    media_ids = {a.media_id for a in apps}
    assets = {}
    if media_ids:
        assets = {m.id: m for m in (await db.execute(
            select(MediaAsset).where(MediaAsset.id.in_(media_ids)))).scalars()}
    cluster_ids = [a.face_cluster_id for a in apps if a.face_cluster_id]
    clusters = {}
    if cluster_ids:
        clusters = {c.cluster_id: c for c in (await db.execute(
            select(FaceCluster).where(FaceCluster.cluster_id.in_(cluster_ids)))).scalars()}
    voice_embs, face_embs, thumb = [], [], None
    for a in apps:
        if a.speaker_label:
            asset = assets.get(a.media_id)
            emb = (asset.speaker_embeddings or {}).get(a.speaker_label) if asset else None
            if emb:
                voice_embs.append(emb)
        if a.face_cluster_id:
            c = clusters.get(a.face_cluster_id)
            if c:
                if c.embedding:
                    face_embs.append(c.embedding)
                if not thumb and c.thumbnail_url:
                    thumb = c.thumbnail_url
    return _avg_norm(voice_embs), _avg_norm(face_embs), thumb


async def unmerge(db: AsyncSession, person: Person, merged_from_person_id: str, *, actor) -> Person | None:
    """Undo a merge. Caller holds the identify lock and commits."""
    apps = (await db.execute(
        select(PersonAppearance).where(
            PersonAppearance.person_id == person.id,
            PersonAppearance.merged_from["person_id"].astext == merged_from_person_id,
        )
    )).scalars().all()
    if not apps:
        return None
    info = apps[0].merged_from or {}
    voice_emb, face_emb, thumb = await identity_from_appearances(apps, db)
    restored = Person(
        display_name=info.get("display_name") or "Restored person",
        name_source=info.get("name_source"),
        status=info.get("status") or STATUS_ACTIVE,
        name_hint=info.get("name_hint"),
        thumbnail_url=thumb,
        voice_embedding=voice_emb,
        face_embedding=face_emb,
    )
    db.add(restored)
    await db.flush()
    moved_keys = set()
    for a in apps:
        a.person_id = restored.id
        a.merged_from = None
        moved_keys.add(("clip", a.media_id, a.speaker_label, a.face_cluster_id))
    restored_samples = list(info.get("anchor_samples") or [])
    if info.get("anchor") and restored_samples:
        restored.anchor_samples = restored_samples
        restored.anchor = True
        await rebuild_anchor_centroid(db, restored)

    # Remove the moved clips (and the source's own anchor samples) from the
    # target's confirmed samples, then rebuild the target's prints.
    drop = moved_keys | {_sample_key(s) for s in restored_samples}
    if person.anchor:
        person.anchor_samples = [s for s in (person.anchor_samples or []) if _sample_key(s) not in drop]
        person.anchor = bool(person.anchor_samples)
    if person.anchor:
        await rebuild_anchor_centroid(db, person)
    else:
        remaining = (await db.execute(
            select(PersonAppearance).where(PersonAppearance.person_id == person.id))).scalars().all()
        if remaining:
            t_voice, t_face, _ = await identity_from_appearances(remaining, db)
            if t_voice:
                person.voice_embedding = t_voice
            if t_face:
                person.face_embedding = t_face
    await db.flush()
    _audit(db, actor, f"/people/{person.id}/unmerge", {
        "action": "unmerge", "from": {"id": person.id, "name": person.display_name},
        "restored": {"id": restored.id, "name": restored.display_name}, "clips_moved": len(apps),
    })
    return restored


# ── status changes ───────────────────────────────────────────────────────────

async def set_status(db: AsyncSession, person: Person, status: str) -> bool:
    if person.status == status and (status != STATUS_ACTIVE or not person.held_reason):
        return False
    person.status = status
    person.status_changed_at = datetime.utcnow()
    if status != STATUS_HELD:
        person.held_reason = None
    return True


# ── library data for reports ─────────────────────────────────────────────────

async def _load_people(db: AsyncSession, statuses=(STATUS_ACTIVE, STATUS_HELD)):
    stats = (
        select(
            PersonAppearance.person_id,
            func.count(func.distinct(PersonAppearance.media_id)).label("assets"),
            func.coalesce(func.sum(PersonAppearance.speaking_seconds), 0).label("speaking"),
        ).group_by(PersonAppearance.person_id)
    ).subquery()
    rows = (await db.execute(
        select(
            Person.id, Person.display_name, Person.name_source, Person.status, Person.anchor,
            Person.thumbnail_url, Person.face_embedding, Person.voice_embedding, Person.name_hint,
            Person.quality_score, Person.on_screen_seconds, Person.face_genericness,
            func.coalesce(stats.c.assets, 0), func.coalesce(stats.c.speaking, 0),
            Person.name_hint_source, Person.anchor_samples, Person.review_required,
        ).outerjoin(stats, stats.c.person_id == Person.id).where(Person.status.in_(statuses))
    )).all()
    out = []
    for r in rows:
        out.append({
            "id": r[0], "name": r[1], "name_source": r[2], "status": r[3], "anchor": bool(r[4]),
            "thumbnail_url": r[5], "face": r[6], "voice": r[7], "name_hint": r[8],
            "quality_score": r[9], "on_screen_seconds": r[10], "face_genericness": r[11],
            "assets": int(r[12] or 0), "speaking": float(r[13] or 0),
            "name_hint_source": r[14], "anchor_samples": r[15] or [], "review_required": bool(r[16]),
        })
    return out


def brief(p: dict) -> dict:
    return {
        "id": p["id"], "display_name": p["name"], "name_source": p["name_source"],
        "thumbnail_url": p["thumbnail_url"], "asset_count": p["assets"],
        "total_speaking_seconds": round(p["speaking"], 1), "status": p["status"], "anchor": p["anchor"],
    }


async def _different_pairs(db: AsyncSession) -> set[frozenset]:
    rows = (await db.execute(select(PersonPairDecision.person_a, PersonPairDecision.person_b)
                             .where(PersonPairDecision.decision == "different"))).all()
    return {frozenset((a, b)) for a, b in rows}


def _matrix(vectors):
    import numpy as np
    dims = {}
    for v in vectors:
        if v:
            dims[len(v)] = dims.get(len(v), 0) + 1
    dim = max(dims, key=dims.get) if dims else 0
    m = np.zeros((len(vectors), max(dim, 1)), dtype=np.float32)
    has = np.zeros(len(vectors), dtype=bool)
    for i, v in enumerate(vectors):
        if v and len(v) == dim:
            a = np.asarray(v, dtype=np.float32)
            n = float(np.linalg.norm(a))
            if n > 0:
                m[i] = a / n
                has[i] = True
    return m, has


def _pair_evidence(fa, fb, hf_a, hf_b, va, vb, hv_a, hv_b):
    """Return (agrees, confidence, face_sim, voice_sim) using ingest rules."""
    import numpy as np
    fs = float(np.dot(fa, fb)) if hf_a and hf_b else None
    vs = float(np.dot(va, vb)) if hv_a and hv_b else None
    agrees, conf = False, 0.0
    if vs is not None and vs >= VOICE_SIM and not (fs is not None and fs < FACE_VETO):
        agrees, conf = True, max(conf, (vs - VOICE_SIM) / (1 - VOICE_SIM))
    if fs is not None and fs >= FACE_SIM and not (vs is not None and vs < VOICE_VETO):
        agrees, conf = True, max(conf, (fs - FACE_SIM) / (1 - FACE_SIM))
    return agrees, round(min(1.0, conf), 3), fs, vs


def compute_merge_report(people: list[dict], different: set[frozenset],
                         equivalences: dict[str, str] | None = None) -> dict:
    """Pure computation (runs in a thread). Proposals:
    1. same-named people whose prints agree → merge into the strongest member
       (anchor > manual name > most assets); same-named people whose prints
       do NOT agree are listed as kept separate;
    2. unnamed people (incl. name hints) whose prints strongly match a named
       person or anchor."""
    import numpy as np
    F, HF = _matrix([p["face"] for p in people])
    V, HV = _matrix([p["voice"] for p in people])

    def rank_key(p):
        return (p["anchor"], p["name_source"] == "manual", p["assets"], p["speaking"])

    proposals, kept_separate = [], []
    claimed: set[str] = set()

    groups: dict[str, list[int]] = {}
    for i, p in enumerate(people):
        if p["name_source"] is not None and not is_machine_label(p["name"]):
            key = normalize_name(p["name"])
            groups.setdefault((equivalences or {}).get(key, key), []).append(i)
    for key, members in groups.items():
        if len(members) < 2:
            continue
        parent = {m: m for m in members}

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        edge = {}
        for ai in range(len(members)):
            for bi in range(ai + 1, len(members)):
                a, b = members[ai], members[bi]
                if frozenset((people[a]["id"], people[b]["id"])) in different:
                    continue
                ok, conf, fs, vs = _pair_evidence(F[a], F[b], HF[a], HF[b], V[a], V[b], HV[a], HV[b])
                if ok:
                    parent[find(a)] = find(b)
                    edge[(a, b)] = edge[(b, a)] = (conf, fs, vs)
        comps: dict[int, list[int]] = {}
        for m in members:
            comps.setdefault(find(m), []).append(m)
        comps_sorted = sorted(comps.values(), key=lambda c: max(rank_key(people[i]) for i in c), reverse=True)
        for comp in comps_sorted:
            if len(comp) < 2:
                continue
            target = max(comp, key=lambda i: rank_key(people[i]))
            for m in comp:
                if m == target:
                    continue
                # Evidence vs the target directly when available, else via the chain.
                ok, conf, fs, vs = _pair_evidence(F[m], F[target], HF[m], HF[target],
                                                  V[m], V[target], HV[m], HV[target])
                if not ok:
                    conf, fs, vs = max((edge[(m, o)] for o in comp if (m, o) in edge), key=lambda e: e[0])
                    conf = round(conf * 0.8, 3)  # indirect evidence
                proposals.append({
                    "id": f"{people[m]['id']}>{people[target]['id']}",
                    "source": brief(people[m]), "target": brief(people[target]),
                    "confidence": conf, "confidence_label": confidence_label(conf),
                    "face_similarity": None if fs is None else round(fs, 3),
                    "voice_similarity": None if vs is None else round(vs, 3),
                    "reason": "same name, prints agree" if ok else "same name, linked through another same-named record",
                })
                claimed.add(people[m]["id"])
        if len(comps) > 1:
            kept_separate.append({
                "name": people[members[0]]["name"],
                "groups": [
                    [brief(people[i]) for i in sorted(c, key=lambda i: rank_key(people[i]), reverse=True)]
                    for c in comps_sorted
                ],
                "reason": "Same name, but their face/voice prints do not match — kept as separate people",
            })

    # Unnamed → named/anchor.
    named_idx = [i for i, p in enumerate(people)
                 if (p["anchor"] or (p["name_source"] is not None and not is_machine_label(p["name"])))
                 and p["id"] not in claimed]
    unnamed_idx = [i for i, p in enumerate(people)
                   if p["name_source"] is None or is_machine_label(p["name"])]
    if named_idx and unnamed_idx:
        nF, nHF, nV, nHV = F[named_idx], HF[named_idx], V[named_idx], HV[named_idx]
        for start in range(0, len(unnamed_idx), 2000):
            chunk = unnamed_idx[start:start + 2000]
            fs = F[chunk] @ nF.T
            vs = V[chunk] @ nV.T
            fmask = HF[chunk][:, None] & nHF[None, :]
            vmask = HV[chunk][:, None] & nHV[None, :]
            vote_v = vmask & (vs >= PROPOSE_VOICE_SIM) & ~(fmask & (fs < FACE_VETO))
            vote_f = fmask & (fs >= PROPOSE_FACE_SIM) & ~(vmask & (vs < VOICE_VETO))
            score = np.where(vote_v, (vs - VOICE_SIM) / (1 - VOICE_SIM), -1.0)
            score = np.maximum(score, np.where(vote_f, (fs - FACE_SIM) / (1 - FACE_SIM), -1.0))
            for r, ui in enumerate(chunk):
                order = np.argsort(-score[r])
                for col in order[:3]:
                    if score[r, col] < 0:
                        break
                    ni = named_idx[int(col)]
                    if frozenset((people[ui]["id"], people[ni]["id"])) in different:
                        continue
                    conf = round(float(min(1.0, score[r, col])), 3)
                    # Legacy transcript guesses never count toward a match.
                    hint = None if people[ui].get("name_hint_source") == LEGACY_HINT else people[ui]["name_hint"]
                    proposals.append({
                        "id": f"{people[ui]['id']}>{people[ni]['id']}",
                        "source": brief(people[ui]), "target": brief(people[ni]),
                        "confidence": conf, "confidence_label": confidence_label(conf),
                        "face_similarity": round(float(fs[r, col]), 3) if fmask[r, col] else None,
                        "voice_similarity": round(float(vs[r, col]), 3) if vmask[r, col] else None,
                        "reason": ("unnamed, prints match; transcript suggested this name"
                                   if hint and normalize_name(hint) == normalize_name(people[ni]["name"])
                                   else "unnamed, prints match a named person"),
                    })
                    break
    proposals.sort(key=lambda p: -p["confidence"])
    return {
        "proposals": proposals,
        "kept_separate": kept_separate,
        "counts": {
            "proposals": len(proposals),
            "high": sum(1 for p in proposals if p["confidence_label"] == "high"),
            "medium": sum(1 for p in proposals if p["confidence_label"] == "medium"),
            "low": sum(1 for p in proposals if p["confidence_label"] == "low"),
            "same_name_kept_separate": len(kept_separate),
            "people_considered": len(people),
        },
    }


def compute_cleanup_report(people: list[dict]) -> dict:
    candidates = []
    for p in people:
        if p["anchor"] or (p["name_source"] is not None and not is_machine_label(p["name"])):
            continue
        q = p["quality_score"]
        if not is_low_evidence(q):
            continue
        candidates.append({
            "id": p["id"], **{k: v for k, v in brief(p).items() if k != "id"},
            "on_screen_seconds": round(float(p["on_screen_seconds"] or 0), 1),
            "face_genericness": None if p["face_genericness"] is None else round(float(p["face_genericness"]), 3),
            "quality_score": q,
        })
    candidates.sort(key=lambda c: (c["quality_score"], c["asset_count"]))
    unscored = sum(1 for p in people if p["quality_score"] is None)
    return {
        "candidates": candidates,
        "counts": {"candidates": len(candidates), "people_considered": len(people), "unscored": unscored},
        "note": "Applying archives these people (hidden, never deleted). Their prints are kept as "
                "rejected so identification re-attaches matching clips to them instead of "
                "creating new people. Archived people can be restored.",
    }


def compute_face_names_report(people: list[dict], links: list[dict]) -> dict:
    """Face clusters that carry a person's name only because that person's
    VOICE matched (the clip has both a speaker and a face) — checked against
    the person's confirmed face anchor. Grouped by name, every named person.

    people: named people {id, name, anchor, face_anchor (list|None)}.
    links: {appearance_id, person_id, media_id, speaker_label, face_cluster_id,
            cluster_embedding, thumbnail_url, confirmed}."""
    import numpy as np
    by_person: dict[str, list] = {}
    for link in links:
        by_person.setdefault(link["person_id"], []).append(link)
    groups: dict[str, dict] = {}
    for p in people:
        mine = [link for link in by_person.get(p["id"], []) if not link["confirmed"]]
        if not mine:
            continue
        g = groups.setdefault(normalize_name(p["name"]), {
            "name": p["name"], "people": [], "mismatched": [], "needs_anchor": [],
        })
        g["people"].append({"id": p["id"], "display_name": p["name"], "anchor": bool(p["face_anchor"])})
        if not p["face_anchor"]:
            g["needs_anchor"].append({"id": p["id"], "display_name": p["name"], "voice_named_faces": len(mine)})
            continue
        anchor = np.asarray(p["face_anchor"], dtype=np.float32)
        anchor /= float(np.linalg.norm(anchor)) or 1.0
        for link in mine:
            emb = link["cluster_embedding"]
            if not emb or len(emb) != len(anchor):
                continue
            v = np.asarray(emb, dtype=np.float32)
            sim = float(np.dot(anchor, v / (float(np.linalg.norm(v)) or 1.0)))
            if sim >= FACE_SIM:
                continue
            g["mismatched"].append({
                "id": link["appearance_id"], "person_id": p["id"], "display_name": p["name"],
                "media_id": link["media_id"], "media_title": link.get("media_title"),
                "speaker_label": link["speaker_label"], "face_cluster_id": link["face_cluster_id"],
                "thumbnail_url": link["thumbnail_url"], "face_similarity": round(sim, 3),
            })
    out = []
    for g in groups.values():
        if not g["mismatched"] and not g["needs_anchor"]:
            continue
        g["mismatched"].sort(key=lambda m: m["face_similarity"])
        out.append(g)
    out.sort(key=lambda g: (-len(g["mismatched"]), g["name"].lower()))
    return {
        "groups": out,
        "counts": {
            "names": len(out),
            "mismatched_faces": sum(len(g["mismatched"]) for g in out),
            "people_needing_anchor": sum(len(g["needs_anchor"]) for g in out),
        },
        "note": "Applying removes the face (not the voice) from each listed clip, so that face is no "
                "longer called by this name; the next identification of that video treats it as an "
                "unnamed face. People without a confirmed face cannot be checked — review and confirm "
                "their faces first, then run this again.",
    }


async def _load_face_name_links(db: AsyncSession):
    people_rows = (await db.execute(
        select(Person.id, Person.display_name, Person.name_source, Person.anchor, Person.anchor_samples,
               Person.face_embedding)
        .where(Person.status.in_((STATUS_ACTIVE, STATUS_HELD)), Person.name_source.is_not(None))
    )).all()
    people, confirmed = [], set()
    for pid, name, _src, anchor, samples, face in people_rows:
        if is_machine_label(name):
            continue
        samples = samples or []
        has_face_sample = any(s.get("face_cluster_id") or s.get("kind") == "photo" for s in samples)
        for s in samples:
            confirmed.add((pid, s.get("media_id"), s.get("speaker_label"), s.get("face_cluster_id")))
        people.append({"id": pid, "name": name, "anchor": bool(anchor),
                       "face_anchor": face if (anchor and has_face_sample) else None})
    ids = [p["id"] for p in people]
    links = []
    if ids:
        rows = (await db.execute(
            select(PersonAppearance.id, PersonAppearance.person_id, PersonAppearance.media_id,
                   PersonAppearance.speaker_label, PersonAppearance.face_cluster_id,
                   FaceCluster.embedding, FaceCluster.thumbnail_url, MediaAsset.filename)
            .join(FaceCluster, FaceCluster.cluster_id == PersonAppearance.face_cluster_id)
            .join(MediaAsset, MediaAsset.id == PersonAppearance.media_id)
            .where(PersonAppearance.person_id.in_(ids), PersonAppearance.speaker_label.is_not(None))
        )).all()
        for aid, pid, mid, spk, cid, emb, thumb, title in rows:
            links.append({
                "appearance_id": aid, "person_id": pid, "media_id": mid, "media_title": title,
                "speaker_label": spk, "face_cluster_id": cid, "cluster_embedding": emb,
                "thumbnail_url": thumb, "confirmed": (pid, mid, spk, cid) in confirmed,
            })
    return people, links


async def create_report(db: AsyncSession, kind: str, *, actor) -> PeopleMaintenanceReport:
    from fastapi.concurrency import run_in_threadpool
    if kind == "merge":
        from .duplicate_names import load_equivalences
        people = await _load_people(db)
        different = await _different_pairs(db)
        report = await run_in_threadpool(compute_merge_report, people, different, await load_equivalences(db))
    elif kind == "cleanup":
        people = await _load_people(db, statuses=(STATUS_ACTIVE, STATUS_HELD))
        report = compute_cleanup_report(people)
    elif kind == "face-names":
        people, links = await _load_face_name_links(db)
        report = await run_in_threadpool(compute_face_names_report, people, links)
    elif kind == "duplicate-names":
        from . import duplicate_names
        report = await duplicate_names.create(db, await _load_people(db))
    else:
        raise ValueError(kind)
    row = PeopleMaintenanceReport(
        kind=kind, status="ready", created_by=_actor_name(actor), params={"dry_run": True}, report=report,
    )
    db.add(row)
    await db.commit()
    return row


class ApplyError(Exception):
    pass


async def apply_report(db: AsyncSession, row: PeopleMaintenanceReport, *, confirm_id: str,
                       item_ids: list[str] | None, actor) -> dict:
    if confirm_id != row.id:
        raise ApplyError("confirm_report_id must repeat this report's id")
    if row.status != "ready":
        raise ApplyError(f"Report is {row.status}; run a new dry run")
    if datetime.utcnow() - row.created_at > REPORT_MAX_AGE:
        raise ApplyError("Report is older than 7 days; run a new dry run")
    await db.execute(text(IDENTIFY_LOCK))
    if row.kind == "duplicate-names":
        from . import duplicate_names
        try:
            result = await duplicate_names.apply(db, row, item_ids, actor=actor, audit=_audit, merge_into=merge_into)
        except ValueError as e:
            raise ApplyError(str(e))
        await db.commit()
        return result
    wanted = set(item_ids) if item_ids else None
    applied, skipped = [], []
    if row.kind == "merge":
        merged_into: dict[str, str] = {}
        for prop in (row.report or {}).get("proposals", []):
            if wanted is not None and prop["id"] not in wanted:
                continue
            sid, tid = prop["source"]["id"], prop["target"]["id"]
            while tid in merged_into:
                tid = merged_into[tid]
            source = await db.get(Person, sid)
            target = await db.get(Person, tid)
            if not source or not target or sid == tid:
                skipped.append({"id": prop["id"], "reason": "person no longer exists"})
                continue
            if source.status in BLOCKING_STATUSES or target.status in BLOCKING_STATUSES:
                skipped.append({"id": prop["id"], "reason": "archived or rejected since the report"})
                continue
            await merge_into(db, target, source, actor=actor, via=f"merge-job {row.id}", detail={
                "report_id": row.id, "confidence": prop["confidence"], "reason": prop["reason"],
            })
            merged_into[sid] = tid
            applied.append(prop["id"])
    elif row.kind == "cleanup":
        for cand in (row.report or {}).get("candidates", []):
            if wanted is not None and cand["id"] not in wanted:
                continue
            p = await db.get(Person, cand["id"])
            if not p or p.anchor or p.status not in (STATUS_ACTIVE, STATUS_HELD) or is_real_name(p):
                skipped.append({"id": cand["id"], "reason": "changed since the report"})
                continue
            await set_status(db, p, STATUS_ARCHIVED)
            applied.append(cand["id"])
        _audit(db, actor, "/people/maintenance/cleanup/apply", {
            "action": "archive_low_evidence", "report_id": row.id, "archived": len(applied),
            "undo": "Restore from People → Archived",
        })
    elif row.kind == "face-names":
        detached = []
        for g in (row.report or {}).get("groups", []):
            for m in g["mismatched"]:
                if wanted is not None and m["id"] not in wanted:
                    continue
                a = await db.get(PersonAppearance, m["id"])
                if not a or a.person_id != m["person_id"] or a.face_cluster_id != m["face_cluster_id"]:
                    skipped.append({"id": m["id"], "reason": "changed since the report"})
                    continue
                a.face_cluster_id = None
                applied.append(m["id"])
                detached.append({"appearance_id": a.id, "person": m["display_name"],
                                 "media_id": a.media_id, "face_cluster_id": m["face_cluster_id"]})
        _audit(db, actor, "/people/maintenance/face-names/apply", {
            "action": "detach_voice_named_faces", "report_id": row.id, "detached": len(detached),
            "clips": detached[:500],
        })
    row.status = "applied"
    row.applied_at = datetime.utcnow()
    row.applied_by = _actor_name(actor)
    row.result = {"applied": len(applied), "skipped": skipped, "applied_ids": applied}
    await db.commit()
    return row.result


# ── derived stats + portraits (manual) ───────────────────────────────────────

def _sharpness(path: str) -> float | None:
    try:
        import cv2
        img = cv2.imread(path, cv2.IMREAD_GRAYSCALE)
        if img is None:
            return None
        h, w = img.shape[:2]
        return float(cv2.Laplacian(img, cv2.CV_64F).var()) * min(1.0, min(h, w) / 112.0)
    except Exception:
        return None


async def refresh_stats(db: AsyncSession, *, portraits: bool = True, log=print) -> dict:
    """Recompute the library face-mean, every person's on-screen seconds,
    face genericness and quality score; optionally pick the sharpest face
    crop as the portrait (never replaces uploaded/enrolled photos)."""
    import os
    import numpy as np
    from fastapi.concurrency import run_in_threadpool
    from .config import settings

    sample = (await db.execute(text(
        "SELECT embedding FROM face_clusters WHERE embedding IS NOT NULL ORDER BY random() LIMIT 30000"
    ))).scalars().all()
    mean = None
    if sample:
        A, has = _matrix(list(sample))
        m = A[has].mean(axis=0)
        n = float(np.linalg.norm(m))
        if n > 0:
            mean = (m / n).astype(float).tolist()
            await db.execute(text("""
                INSERT INTO identity_settings (key, value, updated_at) VALUES ('face_mean', CAST(:v AS jsonb), now())
                ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()
            """), {"v": json.dumps(mean)})
            await db.commit()
    log(f"face mean from {len(sample)} clusters")

    rows = (await db.execute(text("""
        SELECT p.id, p.face_embedding, coalesce(sum(a.speaking_seconds), 0),
               coalesce(sum((SELECT sum(greatest(0, (x->>'end_time')::float - (x->>'start_time')::float))
                             FROM face_clusters fc, jsonb_array_elements(coalesce(fc.appearances, '[]'::jsonb)) x
                             WHERE fc.cluster_id = a.face_cluster_id)), 0)
        FROM people p LEFT JOIN person_appearances a ON a.person_id = p.id
        GROUP BY p.id
    """))).all()
    mvec = np.asarray(mean, dtype=float) if mean else None
    now = datetime.utcnow()
    updates = []
    for pid, face, speaking, screen in rows:
        g = None
        if mvec is not None and face and len(face) == len(mvec):
            fv = np.asarray(face, dtype=float)
            nf = float(np.linalg.norm(fv))
            g = float(fv @ mvec / nf) if nf > 0 else None
        updates.append({"pid": pid, "screen": float(screen), "g": g,
                        "q": quality_score(float(speaking), float(screen), g), "now": now})
    for i in range(0, len(updates), 1000):
        await db.execute(text("""
            UPDATE people SET on_screen_seconds = :screen, face_genericness = :g,
                              quality_score = :q, stats_updated_at = :now
            WHERE id = :pid
        """), updates[i:i + 1000])
        await db.commit()
    log(f"stats for {len(updates)} people")

    changed = 0
    if portraits:
        cand = (await db.execute(text("""
            SELECT p.id, p.thumbnail_url, array_agg(DISTINCT fc.thumbnail_url)
            FROM people p
            JOIN person_appearances a ON a.person_id = p.id
            JOIN face_clusters fc ON fc.cluster_id = a.face_cluster_id
            WHERE p.status IN ('active', 'held') AND fc.thumbnail_url IS NOT NULL
              AND (p.thumbnail_url IS NULL OR (p.thumbnail_url NOT LIKE 'person_photo_%'
                                               AND p.thumbnail_url NOT LIKE 'person_enroll_%'))
              AND (p.name_source IS NOT NULL OR coalesce(p.quality_score, 0) >= 60)
            GROUP BY p.id, p.thumbnail_url
        """))).all()
        base = settings.thumbnails_dir

        def pick(thumbs):
            best, best_s = None, -1.0
            for t in thumbs[:12]:
                s = _sharpness(os.path.join(base, os.path.basename(t)))
                if s is not None and s > best_s:
                    best, best_s = t, s
            return best
        for i, (pid, current, thumbs) in enumerate(cand):
            choice = await run_in_threadpool(pick, [t for t in thumbs if t])
            if choice and choice != current:
                await db.execute(text("UPDATE people SET thumbnail_url = :t WHERE id = :pid"),
                                 {"t": choice, "pid": pid})
                changed += 1
            if i % 500 == 499:
                await db.commit()
                log(f"portraits {i + 1}/{len(cand)}")
        await db.commit()
    log(f"portraits changed: {changed}")
    return {"people": len(updates), "portraits_changed": changed, "face_mean": mean is not None}


# ── CLI ──────────────────────────────────────────────────────────────────────

def _main():
    import argparse
    import asyncio
    from .database import AsyncSessionLocal, engine

    ap = argparse.ArgumentParser(description="People maintenance (manual only; dry run by default)")
    ap.add_argument("job", choices=["merge", "cleanup", "face-names", "duplicate-names", "stats"])
    ap.add_argument("--undo-unname", metavar="REPORT_ID",
                    help="duplicate-names: give back the names a report removed")
    ap.add_argument("--apply", metavar="REPORT_ID", help="apply a reviewed dry-run report")
    ap.add_argument("--items", help="comma-separated subset of proposal/candidate ids")
    ap.add_argument("--actor", default="cli", help="name recorded in the Audit Log")
    ap.add_argument("--no-portraits", action="store_true")
    args = ap.parse_args()

    async def run():
        async with AsyncSessionLocal() as db:
            if args.job == "stats":
                print(await refresh_stats(db, portraits=not args.no_portraits))
            elif args.undo_unname:
                from . import duplicate_names
                row = await db.get(PeopleMaintenanceReport, args.undo_unname)
                if not row or row.kind != "duplicate-names":
                    raise SystemExit(f"No duplicate-names report {args.undo_unname}")
                await db.execute(text(IDENTIFY_LOCK))
                n = await duplicate_names.undo_unname(db, row)
                _audit(db, args.actor, "/people/maintenance/duplicate-names/undo-unname",
                       {"action": "undo_unname", "report_id": row.id, "restored": n})
                await db.commit()
                print(f"restored {n} names")
            elif args.apply:
                row = await db.get(PeopleMaintenanceReport, args.apply)
                if not row or row.kind != args.job:
                    raise SystemExit(f"No {args.job} report {args.apply}")
                items = [x for x in (args.items or "").split(",") if x] or None
                print(json.dumps(await apply_report(db, row, confirm_id=args.apply, item_ids=items,
                                                    actor=args.actor), indent=2))
            else:
                row = await create_report(db, args.job, actor=args.actor)
                print(json.dumps({"report_id": row.id, "counts": row.report.get("counts")}, indent=2))
                print(f"DRY RUN only. Review it on People → Maintenance, then: "
                      f"python -m app.people_maintenance {args.job} --apply {row.id}")
        await engine.dispose()
    asyncio.run(run())


if __name__ == "__main__":
    _main()
