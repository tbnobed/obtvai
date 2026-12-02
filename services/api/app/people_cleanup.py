"""Low-evidence people job (report first, apply and undo per section).

Two sections, each with its own count, Apply and Undo:

* faces — unnamed, in exactly one video, under 60 s of speaking, and the
  best face crop's sharpness is under the threshold chosen for the dry run.
* voice — unnamed, in exactly one video, under 60 s of speaking, and no face
  at all (no face print, no face clip).

Never listed: anyone confirmed, held, waiting in the "Same person?" queue,
or edited by hand (named, photo uploaded/enrolled, name removed, merged into,
answered in "Same person?", or changed through a person's page).

Applying archives (never deletes). Each section can be undone from its
report: only people still archived by that apply are restored.
"""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from .identity_rules import STATUS_ACTIVE, STATUS_ARCHIVED, STATUS_HELD, STATUS_REJECTED, is_machine_label

MAX_SPEAKING_SECONDS = 60.0
DEFAULT_SHARPNESS_THRESHOLD = 100.0
SECTIONS = ("faces", "voice")
SHARPNESS_CROP_PX = 112

SCORE_EXPLANATION = (
    "Face sharpness is measured on the person's best face crop: how strong the fine edges are "
    "(variance of the Laplacian of the grey image), scaled down for crops smaller than "
    f"{SHARPNESS_CROP_PX} px. Blurry, tiny, motion-smeared or side-on glimpses score low; "
    "a clear, frontal face scores high. Confirmed people's faces score about 900 (middle value). "
    "It is the same measure that picks each person's portrait."
)

# Thumbnail file name → sharpness. Face crops never change under a given file
# name, so repeated dry runs (e.g. trying another threshold) skip the reads.
_sharpness_cache: dict[str, float | None] = {}


def _sharpness(path: str) -> float | None:
    try:
        import cv2
        img = cv2.imread(path, cv2.IMREAD_GRAYSCALE)
        if img is None:
            return None
        h, w = img.shape[:2]
        return float(cv2.Laplacian(img, cv2.CV_64F).var()) * min(1.0, min(h, w) / float(SHARPNESS_CROP_PX))
    except Exception:
        return None


def measure_sharpness(names: list[str], base_dir: str) -> dict[str, float | None]:
    todo = [n for n in set(names) if n not in _sharpness_cache]
    if todo:
        with ThreadPoolExecutor(16) as ex:
            for n, s in zip(todo, ex.map(lambda n: _sharpness(os.path.join(base_dir, n)), todo)):
                _sharpness_cache[n] = s
    return {n: _sharpness_cache.get(n) for n in names}


async def pending_same_person_ids(db: AsyncSession) -> set[str]:
    """People in an unanswered "Same person?" pair (same sources as the queue)."""
    from .models import PeopleMaintenanceReport, Person, PersonPairDecision
    pairs: list[tuple[str, str]] = []
    merge = (await db.execute(
        select(PeopleMaintenanceReport).where(PeopleMaintenanceReport.kind == "merge")
        .order_by(PeopleMaintenanceReport.created_at.desc()).limit(1)
    )).scalar_one_or_none()
    if merge:
        pairs += [(p["target"]["id"], p["source"]["id"]) for p in (merge.report or {}).get("proposals", [])]
    dups = (await db.execute(
        select(PeopleMaintenanceReport)
        .where(PeopleMaintenanceReport.kind == "duplicate-names", PeopleMaintenanceReport.result.is_not(None))
        .order_by(PeopleMaintenanceReport.created_at.desc()).limit(20)
    )).scalars().all()
    for r in dups:
        pairs += [(q["a"], q["b"]) for q in (r.result or {}).get("queued_pairs") or []]
    if not pairs:
        return set()
    decided = {frozenset(x) for x in (await db.execute(
        select(PersonPairDecision.person_a, PersonPairDecision.person_b))).all()}
    open_pairs = [p for p in pairs if frozenset(p) not in decided]
    ids = {i for p in open_pairs for i in p}
    if not ids:
        return set()
    gone = set((await db.execute(
        select(Person.id).where(Person.id.in_(ids), Person.status.in_((STATUS_ARCHIVED, STATUS_REJECTED)))
    )).scalars().all())
    return {i for a, b in open_pairs if a not in gone and b not in gone for i in (a, b)}


async def hand_edited_ids(db: AsyncSession) -> set[str]:
    """People someone changed by hand, beyond what the name/anchor columns show."""
    q = """
        SELECT person_id FROM person_name_removals
        UNION SELECT person_a FROM person_pair_decisions
        UNION SELECT person_b FROM person_pair_decisions
        UNION SELECT DISTINCT person_id FROM person_appearances WHERE merged_from IS NOT NULL
        UNION SELECT DISTINCT substring(path from '^(?:/api)?/people/([0-9a-f]{8}-[0-9a-f-]{27})')
              FROM audit_logs
              WHERE method IN ('POST', 'PUT', 'PATCH', 'DELETE') AND status_code < 400
                AND username IS NOT NULL
                AND path ~ '^(/api)?/people/[0-9a-f]{8}-[0-9a-f-]{27}'
                AND path !~ '/review-prompted$'
    """
    return {r for r in (await db.execute(text(q))).scalars().all() if r}


async def load_eligible(db: AsyncSession) -> tuple[list[dict], dict]:
    """Unnamed people in exactly one video with under 60 s of speaking, minus
    every exclusion. Returns (people, excluded counts)."""
    rows = (await db.execute(text("""
        WITH s AS (
            SELECT person_id, count(DISTINCT media_id) AS n, coalesce(sum(speaking_seconds), 0) AS sp,
                   min(media_id) AS media_id,
                   array_agg(DISTINCT face_cluster_id) FILTER (WHERE face_cluster_id IS NOT NULL) AS cl
            FROM person_appearances GROUP BY person_id
        )
        SELECT p.id, p.display_name, p.name_source, p.status, p.anchor,
               CASE WHEN jsonb_typeof(p.anchor_samples) = 'array' THEN jsonb_array_length(p.anchor_samples) ELSE 0 END,
               p.thumbnail_url, p.face_embedding IS NOT NULL, p.on_screen_seconds,
               s.sp, s.media_id, s.cl, m.filename
        FROM people p JOIN s ON s.person_id = p.id
        LEFT JOIN media_assets m ON m.id = s.media_id
        WHERE p.status IN (:active, :held) AND s.n = 1 AND s.sp < :maxsp
    """), {"active": STATUS_ACTIVE, "held": STATUS_HELD, "maxsp": MAX_SPEAKING_SECONDS})).all()
    queue = await pending_same_person_ids(db)
    edited = await hand_edited_ids(db)
    excluded = {"confirmed": 0, "held": 0, "same_person_queue": 0, "edited_by_hand": 0}
    out = []
    for (pid, name, source, status, anchor, n_samples, thumb, has_print, screen,
         speaking, media_id, clusters, filename) in rows:
        if source is not None and not is_machine_label(name):
            continue  # named
        if anchor or n_samples:
            excluded["confirmed"] += 1
        elif status == STATUS_HELD:
            excluded["held"] += 1
        elif pid in queue:
            excluded["same_person_queue"] += 1
        elif (source == "manual" or pid in edited
              or (thumb or "").startswith(("person_photo_", "person_enroll_"))):
            excluded["edited_by_hand"] += 1
        else:
            out.append({
                "id": pid, "display_name": name, "thumbnail_url": thumb,
                "media_id": media_id, "media_title": filename,
                "speaking_seconds": round(float(speaking or 0), 1),
                # NULL until the stats job has run for this person.
                "on_screen_seconds": None if screen is None else round(float(screen), 1),
                "clusters": [c for c in (clusters or []) if c],
                "has_face": bool(clusters) or bool(has_print),
            })
    return out, excluded


async def create(db: AsyncSession, threshold: float) -> tuple[dict, dict]:
    from fastapi.concurrency import run_in_threadpool
    from .config import settings
    people, excluded = await load_eligible(db)
    cluster_ids = [c for p in people for c in p["clusters"]]
    thumbs: dict[str, str] = {}
    for i in range(0, len(cluster_ids), 5000):
        thumbs.update({cid: t for cid, t in (await db.execute(text(
            "SELECT cluster_id, thumbnail_url FROM face_clusters WHERE cluster_id = ANY(:ids) AND thumbnail_url IS NOT NULL"
        ), {"ids": cluster_ids[i:i + 5000]})).all()})

    def crops(p):
        names = [os.path.basename(thumbs[c]) for c in p["clusters"] if c in thumbs]
        if not names and p["thumbnail_url"] and os.path.basename(p["thumbnail_url"]).startswith("face_"):
            names = [os.path.basename(p["thumbnail_url"])]
        return names

    face_people = [p for p in people if p["has_face"]]
    names = [n for p in face_people for n in crops(p)]
    scores = await run_in_threadpool(measure_sharpness, names, settings.thumbnails_dir)

    faces, voice, unreadable, sharp_enough = [], [], 0, 0
    for p in people:
        row = {k: p[k] for k in ("id", "display_name", "thumbnail_url", "media_id", "media_title",
                                 "speaking_seconds", "on_screen_seconds")}
        if not p["has_face"]:
            voice.append(row)
            continue
        best_name, best = None, None
        for n in crops(p):
            s = scores.get(n)
            if s is not None and (best is None or s > best):
                best_name, best = n, s
        if best is None:
            unreadable += 1
            continue
        if best >= threshold:
            sharp_enough += 1
            continue
        row["sharpness"] = round(best, 1)
        row["face_thumbnail_url"] = best_name
        faces.append(row)
    faces.sort(key=lambda r: (r["sharpness"], r["speaking_seconds"]))
    voice.sort(key=lambda r: (r["speaking_seconds"], r["display_name"]))

    report = {
        "threshold": threshold,
        "rule": f"Unnamed, in exactly one video, under {int(MAX_SPEAKING_SECONDS)} seconds of speaking. "
                "Faces: best face sharpness under the threshold. Voice only: no face at all.",
        "score_explanation": SCORE_EXPLANATION,
        "sections": {"faces": faces, "voice": voice},
        "counts": {
            "faces": len(faces), "voice_only": len(voice),
            "faces_sharp_enough": sharp_enough, "faces_unreadable": unreadable,
            **{f"excluded_{k}": v for k, v in excluded.items()},
        },
        "note": "Applying a section archives its people (hidden, never deleted); their prints stay so "
                "identification re-attaches matching clips to them instead of creating new people. "
                "Each section can be undone from this report.",
    }
    return report, {"dry_run": True, "sharpness_threshold": threshold}


def _section_state(row) -> dict:
    return dict((row.result or {}).get("sections") or {})


async def apply(db: AsyncSession, row, item_ids: list[str] | None, *, actor_name: str | None) -> dict:
    """item_ids: ['faces:*'] or ['voice:*']; one section per call."""
    report = row.report or {}
    if "sections" not in report:
        raise ValueError("This report uses the old rule; run a new dry run")
    wanted = list(item_ids or [])
    if len(wanted) != 1 or wanted[0] not in (f"{s}:*" for s in SECTIONS):
        raise ValueError("Choose one section to apply: faces or voice")
    section = wanted[0].split(":", 1)[0]
    state = _section_state(row)
    if section in state:
        raise ValueError("This section was already applied")
    from .models import Person
    live, _ = await load_eligible(db)
    live_ids = {p["id"]: p for p in live}
    at = datetime.utcnow()
    applied, skipped = [], []
    for item in report["sections"][section]:
        p = live_ids.get(item["id"])
        if p is None or p["has_face"] != (section == "faces"):
            skipped.append({"id": item["id"], "reason": "changed since the report"})
            continue
        person = await db.get(Person, item["id"])
        if person is None or person.status != STATUS_ACTIVE:
            skipped.append({"id": item["id"], "reason": "changed since the report"})
            continue
        person.status = STATUS_ARCHIVED
        person.held_reason = None
        person.status_changed_at = at
        applied.append(item["id"])
    state[section] = {"applied_ids": applied, "skipped": skipped, "applied_at": at.isoformat(),
                      "applied_by": actor_name}
    row.result = {**(row.result or {}), "sections": state,
                  "applied_ids": sorted({i for s in state.values() for i in s["applied_ids"]})}
    row.applied_at, row.applied_by = at, actor_name
    nonempty = [s for s in SECTIONS if report["sections"].get(s)]
    if all(s in state for s in nonempty):
        row.status = "applied"
    return {"section": section, "applied": len(applied), "skipped": skipped}


async def undo(db: AsyncSession, row, section: str, *, actor_name: str | None) -> dict:
    """Restore people this section archived and that are still archived from
    that apply (anything changed since is left alone)."""
    from .models import Person
    state = _section_state(row)
    s = state.get(section)
    if not s:
        raise ValueError("This section has not been applied")
    if s.get("undone_at"):
        raise ValueError("This section was already undone")
    at = datetime.fromisoformat(s["applied_at"])
    restored, left = 0, 0
    for pid in s["applied_ids"]:
        p = await db.get(Person, pid)
        if p is not None and p.status == STATUS_ARCHIVED and p.status_changed_at == at:
            p.status = STATUS_ACTIVE
            p.status_changed_at = datetime.utcnow()
            restored += 1
        else:
            left += 1
    state[section] = {**s, "undone_at": datetime.utcnow().isoformat(), "undone_by": actor_name,
                      "restored": restored, "left_unchanged": left}
    row.result = {**(row.result or {}), "sections": state}
    return {"section": section, "restored": restored, "left_unchanged": left}
