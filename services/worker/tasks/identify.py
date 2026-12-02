"""Cross-asset person identification.

Matches this asset's diarized speakers (voice embeddings) and face clusters
(FaceNet centroids) against the global `people` table, creating new people
when nothing matches. Then regenerates each touched person's AI profile
(name, speech style, key topics) with the local LLM.

Idempotent: appearances for the asset are rebuilt from scratch on every run.
Serialized globally via a Postgres advisory lock so concurrent runs (diarize
and face_detect both trigger it) cannot create duplicate people.
"""
import json
import os
import time
import uuid
from datetime import datetime, timedelta
from sqlalchemy.exc import OperationalError
from app import celery_app
from db import get_session
from tasks.base import update_job, append_log
from tasks.inference_queue import RemoteInferenceTask, inference_queue
from tasks.identity_rules import (
    ANCHOR_PREFERENCE_MARGIN, HOLD_WINDOW_HOURS, STATUS_ACTIVE, STATUS_HELD,
    is_machine_label, normalize_name, quality_score, should_hold,
)

VOICE_SIM_THRESHOLD = 0.75
FACE_SIM_THRESHOLD = 0.55   # ArcFace (InsightFace buffalo_l) similarities run
                            # lower than FaceNet's: same-person ~0.5-0.8,
                            # different-person <0.3. The FaceNet-era 0.70
                            # would reject almost every true match.
FACE_VETO_THRESHOLD = 0.15  # ArcFace same-person sims run 0.5-0.8, different-person
                            # <0.3. If a voice match's attached face scores below
                            # this against the person's face, they are visibly
                            # different people — reject the voice match instead of
                            # blending a wrong voice/face into the person.
BLEND_WEIGHT_CAP = 20       # an established person's embedding moves at most
                            # 1/(cap+1) per new asset, so one bad match can't
                            # poison a 41-asset identity the way a 50/50 blend did
MANUAL_BLEND_FLOOR = 5.0    # manually named people keep their embeddings after a
                            # library wipe but lose their appearance rows, so
                            # n_prev=0 would let the first re-match shift a curated
                            # identity 50% — floor their weight instead
BLEND_WEIGHT_FLOOR = 3.0    # a brand-new person (1 prior appearance) used to shift
                            # 50% on its very next match, so one early cross-match
                            # re-poisoned a freshly rebuilt print immediately; floor
                            # the weight so any single asset moves a print ≤25%
VOICE_VETO_THRESHOLD = 0.2  # pyannote same-speaker sims run ~0.75+; if a face
                            # match's voices score below this, the attached face
                            # is likely the wrong on-screen person — reject
FACE_ONLY_MIN_SECONDS = 10.0    # face-only cluster must be on screen this long...
FACE_ONLY_MIN_APPEARANCES = 3   # ...AND seen in at least this many scenes to create OR match a person
                                # (was OR — hands/blurs seen briefly in a few scenes
                                # became junk "people" with 0 speaking time)
_PROFILE_CHARS = 12000
_PROFILE_LINES_PER_ASSET = 3    # longest lines taken from each appearance
_PROFILE_ASSET_CHARS = 600      # per-appearance cap so one episode cannot fill the prompt
_PROFILE_LINE_CHARS = 300


def confirmed_media_ids(anchor_samples) -> set:
    """Media ids of appearances an editor confirmed for this person."""
    ids = set()
    for s in anchor_samples or []:
        if isinstance(s, dict) and s.get("media_id"):
            ids.add(s["media_id"])
    return ids


def sample_profile_lines(rows, confirmed: set, budget: int = _PROFILE_CHARS) -> list[str]:
    """Spread the profile prompt across the person's whole library.

    rows: (media_id, speaker, start_time, text, speaking_seconds), already
    limited to each appearance's longest lines. Confirmed appearances come
    first, then the ones where the person speaks most. Each appearance gets a
    small character cap, so a single interview can no longer supply the whole
    prompt (and its guest's biography). Ordering is deterministic so a rebuild
    is reproducible. Excerpts of different videos are separated by '---'.
    """
    by_asset: dict = {}
    for media_id, speaker, start, line, seconds in rows:
        line = " ".join(str(line or "").split())
        if not line:
            continue
        key = (media_id, speaker)
        entry = by_asset.setdefault(key, {"seconds": float(seconds or 0), "lines": []})
        entry["lines"].append((float(start or 0), line[:_PROFILE_LINE_CHARS]))
    order = sorted(
        by_asset.items(),
        key=lambda kv: (kv[0][0] not in confirmed, -kv[1]["seconds"], str(kv[0][0]), str(kv[0][1])),
    )
    out: list[str] = []
    total = 0
    for _key, entry in order:
        chosen, used = [], 0
        # Keep the longest lines up to the per-asset cap, then restore speaking order.
        for start, line in sorted(entry["lines"], key=lambda x: (-len(x[1]), x[0])):
            if used + len(line) > _PROFILE_ASSET_CHARS and chosen:
                continue
            chosen.append((start, line))
            used += len(line)
        block = [line for _s, line in sorted(chosen)]
        size = sum(len(l) for l in block) + 4
        if total + size > budget:
            if out:
                break
            continue
        if out:
            out.append("---")
        out.extend(block)
        total += size
    return out


def _cosine(a, b) -> float:
    import numpy as np
    va, vb = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    na, nb = np.linalg.norm(va), np.linalg.norm(vb)
    if na == 0 or nb == 0:
        return -1.0
    return float(np.dot(va, vb) / (na * nb))


class _SimIndex:
    """Cosine similarity of one query against every stored embedding at once.

    Each value equals _cosine(query, stored) for that row (NaN where the row
    has no embedding), but is computed as one matrix-vector product instead of
    a Python loop over ~30k people. Rows whose dimension differs from the
    common one are kept aside and scored with _cosine, so they behave exactly
    as before (including raising on a real mismatch).
    """

    def __init__(self, vectors):
        import numpy as np
        dims: dict[int, int] = {}
        for v in vectors:
            if v and isinstance(v, list):
                dims[len(v)] = dims.get(len(v), 0) + 1
        self._dim = max(dims, key=dims.get) if dims else 0
        n = len(vectors)
        self._mat = np.zeros((max(n, 1), self._dim), dtype=float)
        self._norm = np.zeros(max(n, 1), dtype=float)
        self._has = np.zeros(max(n, 1), dtype=bool)
        self._odd: dict[int, list] = {}
        self._n = n
        for i, v in enumerate(vectors):
            self.set(i, v)

    def set(self, i: int, v) -> None:
        import numpy as np
        if i >= self._mat.shape[0]:
            grow = max(i + 1, self._mat.shape[0] * 2)
            mat = np.zeros((grow, self._dim), dtype=float)
            mat[: self._mat.shape[0]] = self._mat
            norm = np.zeros(grow, dtype=float)
            norm[: self._norm.shape[0]] = self._norm
            has = np.zeros(grow, dtype=bool)
            has[: self._has.shape[0]] = self._has
            self._mat, self._norm, self._has = mat, norm, has
        self._n = max(self._n, i + 1)
        self._odd.pop(i, None)
        self._has[i] = False
        if not v:
            return
        a = np.asarray(v, dtype=float)
        if a.shape != (self._dim,):
            self._odd[i] = v
            return
        self._mat[i] = a
        self._norm[i] = np.linalg.norm(a)
        self._has[i] = True

    def sims(self, query):
        import numpy as np
        n = self._n
        out = np.full(n, np.nan)
        q = np.asarray(query, dtype=float)
        has = self._has[:n]
        if has.any():
            if q.shape != (self._dim,):
                # Same failure the per-row loop would hit on its first row.
                _cosine(query, self._mat[int(np.argmax(has))].tolist())
            qn = np.linalg.norm(q)
            norms = self._norm[:n]
            dots = self._mat[:n] @ q
            with np.errstate(divide="ignore", invalid="ignore"):
                s = dots / (norms * qn)
            s[(norms == 0) | (qn == 0)] = -1.0
            out[has] = s[has]
        for i, v in self._odd.items():
            out[i] = _cosine(query, v)
        return out


# people rows: [id, display_name, name_source, voice, face, thumb, status, anchor]
def _status(p) -> str:
    return (p[6] if len(p) > 6 else None) or STATUS_ACTIVE


def _preferred(p) -> bool:
    """Only confirmed anchors win close matches. Named people that have not
    been reviewed match like everyone else."""
    return bool(len(p) > 7 and p[7])


def _score_candidates(db, job_id, speaker_signals, people, voice_index, face_index):
    """Score every speaker↔person pair; returns (rank, sim, speaker, idx).

    Same decisions as the original per-person loop: voice match first (with a
    face veto), otherwise a face match (with a voice veto); face candidates for
    a speaker only count when nobody voice-matched. Only rows that can pass a
    threshold are visited, in the original people order.
    """
    import numpy as np
    candidates: list[tuple[float, float, str, int]] = []
    for spk, (voice, face, _cluster) in speaker_signals.items():
        vs = voice_index.sims(voice) if voice else None
        fs = face_index.sims(face) if face else None
        hits = np.zeros(len(people), dtype=bool)
        with np.errstate(invalid="ignore"):
            if vs is not None:
                hits |= vs >= VOICE_SIM_THRESHOLD
            if fs is not None:
                hits |= fs >= FACE_SIM_THRESHOLD
        voice_cands: list[tuple[float, float, str, int]] = []
        face_cands: list[tuple[float, float, str, int]] = []
        for idx in np.flatnonzero(hits).tolist():
            p = people[idx]
            if voice and p[3]:
                sim = float(vs[idx])
                if sim >= VOICE_SIM_THRESHOLD:
                    # Face veto: a voice match against a visibly different
                    # face is a wrong match (drifted/blended voiceprints
                    # pass 0.75 for the wrong speaker). Reject it rather
                    # than blending a second real person into this identity.
                    if face and p[4]:
                        face_sim = float(fs[idx])
                        if face_sim < FACE_VETO_THRESHOLD:
                            append_log(
                                db, job_id,
                                f"Vetoed voice match: speaker {spk} vs {p[1]} "
                                f"(voice sim {sim:.2f}, but face sim {face_sim:.2f})",
                            )
                            continue
                    rank = (sim - VOICE_SIM_THRESHOLD) / (1.0 - VOICE_SIM_THRESHOLD)
                    if _preferred(p):
                        rank += ANCHOR_PREFERENCE_MARGIN / (1.0 - VOICE_SIM_THRESHOLD)
                    voice_cands.append((rank, sim, spk, idx))
                    continue
            if face and p[4]:
                sim = float(fs[idx])
                if sim >= FACE_SIM_THRESHOLD:
                    # Voice veto (symmetric to the face veto above): if both
                    # sides have voiceprints and they clearly contradict, the
                    # face cluster was likely attached to the wrong speaker
                    # (e.g. interviewer on screen while the guest talks).
                    if voice and p[3]:
                        voice_sim = float(vs[idx])
                        if voice_sim < VOICE_VETO_THRESHOLD:
                            append_log(
                                db, job_id,
                                f"Vetoed face match: speaker {spk} vs {p[1]} "
                                f"(face sim {sim:.2f}, but voice sim {voice_sim:.2f})",
                            )
                            continue
                    rank = (sim - FACE_SIM_THRESHOLD) / (1.0 - FACE_SIM_THRESHOLD)
                    if _preferred(p):
                        rank += ANCHOR_PREFERENCE_MARGIN / (1.0 - FACE_SIM_THRESHOLD)
                    face_cands.append((rank, sim, spk, idx))
        # Voice is the primary signal: face-based matches for this speaker
        # only compete when no person voice-matched at all.
        candidates.extend(voice_cands if voice_cands else face_cands)
    return candidates


def _best_face(face_index, embedding, preferred=None):
    """(idx, sim) of the first person with the highest face similarity at or
    above FACE_SIM_THRESHOLD, or (None, 0.0) — same as the original strict
    `sim > best_sim` scan in people order. With a `preferred` mask (named
    people and anchors), a preferred person within ANCHOR_PREFERENCE_MARGIN of
    the best wins over a non-preferred one."""
    import numpy as np
    fs = face_index.sims(embedding)
    with np.errstate(invalid="ignore"):
        ok = fs >= FACE_SIM_THRESHOLD
    if not ok.any():
        return None, 0.0
    scored = np.where(ok, fs, -np.inf)
    if preferred is not None:
        pref = np.zeros(len(scored), dtype=bool)
        pref[: min(len(preferred), len(scored))] = preferred[: len(scored)]
        scored = scored + np.where(pref & ok, ANCHOR_PREFERENCE_MARGIN, 0.0)
    idx = int(np.argmax(scored))
    return idx, float(fs[idx])


def _blend(old, new, old_weight: float = 1.0):
    """Weighted running average of two embeddings, renormalized.

    old_weight ~ how many prior assets the old embedding represents (caller
    caps it): the new sample moves the result by 1/(old_weight+1). The old
    equal-weight blend let a single wrong match shift an established person's
    embedding by 50%, turning it into a centroid that matched everyone.
    """
    import numpy as np
    if old is None:
        return [float(x) for x in new]
    if new is None:
        return [float(x) for x in old]
    w = max(1.0, float(old_weight))
    v = (np.asarray(old, dtype=float) * w + np.asarray(new, dtype=float)) / (w + 1.0)
    n = np.linalg.norm(v)
    if n > 0:
        v = v / n
    return [float(x) for x in v]


def _extract_name(db, media_id: str, speaker: str, tokenizer, model) -> str | None:
    from sqlalchemy import text
    from tasks.analyze import _generate, _extract_json
    rows = db.execute(
        text("""
            SELECT speaker, text FROM transcript_segments
            WHERE media_id = :mid ORDER BY start_time LIMIT 60
        """),
        {"mid": media_id},
    ).fetchall()
    if not rows:
        return None
    lines = [f"{'>>' if spk == speaker else '  '} {spk or 'Speaker'}: {txt}" for spk, txt in rows]
    prompt = (
        "Below is the start of a video transcript. Lines starting with '>>' are "
        f"spoken by the speaker labeled {speaker}.\n"
        "If the transcript reveals this speaker's real name (they introduce "
        "themselves, or someone addresses them by name), return it. Otherwise "
        "return null. Do not guess.\n"
        'Respond with ONLY a JSON object: {"name": "First Last"} or {"name": null}\n\n'
        + "\n".join(lines)[:8000]
    )
    try:
        result = _extract_json(_generate(tokenizer, model, prompt, max_new_tokens=100))
        name = result.get("name")
        if isinstance(name, str):
            name = name.strip()
            if not is_machine_label(name):
                return name
    except Exception:
        pass
    return None


def _web_search_context(name: str, db=None, job_id: str = "") -> str:
    """Fetch top SearXNG results for the person's name and format them as
    LLM context. Returns "" when SearXNG is unconfigured/unreachable — the
    profile then generates from transcripts alone. Only the person's name
    leaves the network, matching the trends feature's privacy posture."""
    import httpx
    from config import SEARXNG_URL
    if not SEARXNG_URL:
        if db is not None:
            append_log(db, job_id, "Web search skipped: SEARXNG_URL not configured")
        return ""
    base = SEARXNG_URL.rstrip("/")
    try:
        with httpx.Client(timeout=10.0) as client:
            resp = client.get(
                f"{base}/search",
                params={"q": f'"{name}"', "format": "json"},
            )
            resp.raise_for_status()
            results = (resp.json().get("results") or [])[:6]
    except Exception as exc:
        if db is not None:
            append_log(db, job_id, f"Web search failed ({exc}) — profiling from transcripts only")
        return ""
    lines = []
    for r in results:
        title = str(r.get("title") or "").strip()
        content = str(r.get("content") or "").strip()
        if title or content:
            lines.append(f"- {title}: {content}"[:500])
    if db is not None:
        append_log(db, job_id, f"Web search: {len(lines)} results for '{name}'")
    return "\n".join(lines)[:4000]


def _profile_person(db, person_id: str, tokenizer, model, job_id: str, use_web: bool = False):
    """Regenerate summary / speech_style / key_topics from everything this person has said."""
    from sqlalchemy import text
    from tasks.analyze import _generate, _extract_json
    # Only each appearance's longest lines are fetched; the sampler below
    # spreads the budget across the person's whole library.
    rows = db.execute(
        text("""
            SELECT media_id, speaker, start_time, text, speaking_seconds FROM (
              SELECT ts.media_id, ts.speaker, ts.start_time, ts.text,
                     coalesce(pa.speaking_seconds, 0) AS speaking_seconds,
                     row_number() OVER (PARTITION BY ts.media_id, ts.speaker
                                        ORDER BY length(ts.text) DESC, ts.start_time) AS rn
              FROM person_appearances pa
              JOIN transcript_segments ts
                ON ts.media_id = pa.media_id AND ts.speaker = pa.speaker_label
              WHERE pa.person_id = :pid AND pa.speaker_label IS NOT NULL
            ) ranked WHERE rn <= :per_asset
        """),
        {"pid": person_id, "per_asset": _PROFILE_LINES_PER_ASSET},
    ).fetchall()
    name_row = db.execute(
        text("SELECT display_name, name_source, anchor_samples FROM people WHERE id = :pid"),
        {"pid": person_id},
    ).fetchone()
    display_name = name_row[0] if name_row else "this person"
    manually_named = bool(name_row and name_row[1] == "manual")
    confirmed = confirmed_media_ids(name_row[2] if name_row else None)
    texts = sample_profile_lines(rows, confirmed, _PROFILE_CHARS)
    if not texts and not use_web:
        append_log(db, job_id, f"No transcript text for {display_name} — nothing to profile")
        return
    # End the read transaction NOW: LLM generation below takes minutes, and an
    # open transaction holding AccessShareLock on transcript_segments/people
    # deadlocks against API startup DDL (ALTER TABLE queues an
    # AccessExclusiveLock, blocking and being blocked in a cycle).
    db.commit()
    web_block = ""
    if use_web:
        ctx = _web_search_context(display_name, db, job_id)
        if ctx:
            if manually_named:
                guidance = (
                    "an editor set this name by hand, so it is authoritative. Results "
                    "may still include other people with the same name: use the "
                    "result(s) that fit the context of this video library (the "
                    "organizations, shows and subjects in the excerpts below) to "
                    "state their real role/affiliation. The excerpts do not have to "
                    "repeat a fact for you to use it, but never use a fact the "
                    "excerpts contradict"
                )
            else:
                guidance = (
                    "these may describe a DIFFERENT person with the same name — only "
                    "use facts that are consistent with what the person says in the "
                    "excerpts below; if the results clearly match, you may use them "
                    "to state their real role/affiliation"
                )
            web_block = f"\nWeb search results for \"{display_name}\" ({guidance}):\n" + ctx + "\n"
    if texts:
        prompt = (
            f"The following are excerpts of things {display_name} has said, sampled "
            "from many different videos in a broadcast library. Excerpts from "
            "different videos are separated by '---'.\n"
            f"The person's name is {display_name}. Refer to them ONLY by this name, "
            "even if the excerpts mention or suggest other names (those may be "
            "people they are talking about or introducing).\n"
            "IMPORTANT: this person is often a host or interviewer. When they speak "
            "to or about someone else — \"you\", \"your book\", \"your ministry\", a "
            "guest's job, books, credentials or life story — those facts describe "
            "THAT OTHER PERSON, never this person. Base the bio only on what they "
            "say about themselves, the role they visibly play across the excerpts "
            "(e.g. host, interviewer, preacher, guest), and the web results if "
            "provided. Do not build the bio around any single guest or episode; "
            "if their own role is unclear, describe the role they play rather than "
            "inventing a profession.\n"
            + web_block +
            "Respond with ONLY a JSON object of this exact shape:\n"
            '{"summary": "1-2 sentence bio of who this person appears to be and their role", '
            '"speech_style": "1-2 sentences describing how they speak: tone, pacing, vocabulary, verbal habits", '
            '"key_topics": ["up to 6 short topic phrases they talk about most across the excerpts"]}\n\n'
            + "\n".join(texts)
        )
    else:
        # Face-only person: no transcript to draw from. Profile from web
        # search alone; without results there is nothing to work with.
        if not web_block:
            append_log(db, job_id, f"No transcript text and no web results for {display_name} — nothing to profile")
            return
        prompt = (
            f"You are writing a short profile of a person named {display_name} who "
            "appears on camera in a video library but has no attributed speech.\n"
            + web_block +
            "Using ONLY the web results above, respond with ONLY a JSON object of this exact shape:\n"
            '{"summary": "1-2 sentence bio of who this person is and their role", '
            '"speech_style": null, '
            '"key_topics": ["up to 6 short topic phrases they are known for"]}\n'
            "If the results are too ambiguous to identify the person, use null for summary."
        )
    try:
        result = _extract_json(_generate(tokenizer, model, prompt, max_new_tokens=400))
    except Exception as e:
        append_log(db, job_id, f"Profile generation failed for {display_name}: {e}")
        return
    topics = result.get("key_topics")
    if not isinstance(topics, list):
        topics = None
    else:
        topics = [str(t)[:80] for t in topics[:6]]
    db.execute(
        text("""
            UPDATE people SET
              summary = :summary,
              speech_style = :style,
              key_topics = CAST(:topics AS jsonb),
              updated_at = :now
            WHERE id = :pid
        """),
        {
            "summary": str(result.get("summary") or "")[:2000] or None,
            "style": str(result.get("speech_style") or "")[:2000] or None,
            "topics": json.dumps(topics) if topics else None,
            "now": datetime.utcnow(),
            "pid": person_id,
        },
    )
    db.commit()


def _apply_runaway_holds(db, job_id, person_ids) -> list[str]:
    """Hold unnamed, unanchored people that suddenly collect many face-only
    clips (the Person 337 pattern) so they stop growing until reviewed."""
    from sqlalchemy import text
    held = []
    for pid in person_ids:
        row = db.execute(text("""
            SELECT p.display_name, p.name_source, coalesce(p.status, 'active'), coalesce(p.anchor, FALSE),
                   count(a.id) FILTER (WHERE a.speaker_label IS NULL
                                       AND a.created_at > :cutoff),
                   count(a.id) FILTER (WHERE a.speaker_label IS NULL),
                   count(a.id)
            FROM people p LEFT JOIN person_appearances a ON a.person_id = p.id
            WHERE p.id = :pid
            GROUP BY p.id
        """), {"pid": pid, "cutoff": datetime.utcnow() - timedelta(hours=HOLD_WINDOW_HOURS)}).fetchone()
        if not row:
            continue
        name, name_source, status, anchor, recent_fo, fo, total = row
        if status != STATUS_ACTIVE or anchor or name_source == "manual":
            continue
        if not should_hold(int(recent_fo), int(fo), int(total)):
            continue
        reason = (f"{int(recent_fo)} face-only clips in {HOLD_WINDOW_HOURS}h "
                  f"({int(fo)} of {int(total)} clips never speak)")
        db.execute(text("""
            UPDATE people SET status = 'held', held_reason = :reason, status_changed_at = :now
            WHERE id = :pid AND coalesce(status, 'active') = 'active'
        """), {"pid": pid, "reason": reason, "now": datetime.utcnow()})
        held.append(pid)
        append_log(db, job_id, f"Held {name} for review: {reason}")
    return held


def _library_face_mean(db):
    from sqlalchemy import text
    if db.execute(text("SELECT to_regclass('identity_settings')")).scalar() is None:
        return None
    row = db.execute(text("SELECT value FROM identity_settings WHERE key = 'face_mean'")).fetchone()
    return row[0] if row and row[0] else None


def _refresh_person_stats(db, person_ids) -> None:
    """Recompute speaking / on-screen seconds, face genericness and the
    quality score used by the People hide rule."""
    from sqlalchemy import text
    if not person_ids:
        return
    mean = _library_face_mean(db)
    rows = db.execute(text("""
        SELECT p.id, p.face_embedding,
               coalesce(sum(a.speaking_seconds), 0),
               coalesce(sum((
                   SELECT sum(greatest(0, (x->>'end_time')::float - (x->>'start_time')::float))
                   FROM face_clusters fc, jsonb_array_elements(coalesce(fc.appearances, '[]'::jsonb)) x
                   WHERE fc.cluster_id = a.face_cluster_id
               )), 0)
        FROM people p LEFT JOIN person_appearances a ON a.person_id = p.id
        WHERE p.id = ANY(:ids)
        GROUP BY p.id
    """), {"ids": list(person_ids)}).fetchall()
    for pid, face, speaking, screen in rows:
        generic = None
        if mean and face and len(face) == len(mean):
            generic = _cosine(face, mean)
        db.execute(text("""
            UPDATE people SET on_screen_seconds = :screen, face_genericness = :g,
                              quality_score = :q, stats_updated_at = :now
            WHERE id = :pid
        """), {
            "pid": pid, "screen": float(screen), "g": generic,
            "q": quality_score(float(speaking), float(screen), generic), "now": datetime.utcnow(),
        })


@celery_app.task(bind=True, base=RemoteInferenceTask, name="tasks.identify.identify_people", queue=inference_queue())
def identify_people(self, media_id: str, job_id: str):
    db = get_session()
    locked = False
    try:
        from sqlalchemy import text
        update_job(db, job_id, status="running", started_at=datetime.utcnow(), celery_task_id=self.request.id)

        db.execute(text("SELECT pg_advisory_lock(hashtext('obtv_identify'))"))
        locked = True

        # ── Gather asset-level identity signals ────────────────────────────
        emb_row = db.execute(
            text("SELECT speaker_embeddings FROM media_assets WHERE id = :mid"),
            {"mid": media_id},
        ).fetchone()
        voice_map = (emb_row[0] or {}) if emb_row else {}

        speaker_stats = db.execute(
            text("""
                SELECT speaker,
                       COUNT(*) AS segs,
                       SUM(end_time - start_time) AS secs,
                       MIN(start_time) AS first_at
                FROM transcript_segments
                WHERE media_id = :mid AND speaker IS NOT NULL
                GROUP BY speaker
            """),
            {"mid": media_id},
        ).fetchall()

        clusters = db.execute(
            text("""
                SELECT cluster_id, embedding, thumbnail_url, appearances
                FROM face_clusters
                WHERE media_id = :mid AND embedding IS NOT NULL
            """),
            {"mid": media_id},
        ).fetchall()

        if not speaker_stats and not clusters:
            update_job(db, job_id, status="success", finished_at=datetime.utcnow(), progress=100.0)
            append_log(db, job_id, "No speakers or faces to identify yet")
            return

        # Speaker → face links come ONLY from lip-sync evidence (active
        # speaker detection). Scene overlap is not evidence: voiceover
        # narrates B-roll and reaction shots, which used to give the
        # narrator's name to whoever happened to be on screen. With no
        # active-speaker run for this asset, no voice is tied to a face.
        from tasks.speaker_links import links_from_sync
        asd_ran = db.execute(
            text("SELECT 1 FROM active_speaker_runs WHERE media_id = :mid"), {"mid": media_id}
        ).fetchone() is not None
        sync_rows = db.execute(
            text("""SELECT speaker_label, face_cluster_id, synced_windows, synced_seconds
                    FROM speaker_face_sync WHERE media_id = :mid"""),
            {"mid": media_id},
        ).fetchall()
        cluster_by_id = {row[0]: row for row in clusters}
        cluster_for_speaker: dict[str, tuple] = {}
        attached_clusters = set()
        for spk, cid in links_from_sync(
            [r for r in sync_rows if r[1] in cluster_by_id]
        ).items():
            cluster_for_speaker[spk] = cluster_by_id[cid]
            attached_clusters.add(cid)
        if not asd_ran:
            append_log(db, job_id, "No active speaker detection for this asset — voices are not tied to faces")
        elif cluster_for_speaker:
            append_log(db, job_id, f"Lip-synced voice/face links: {len(cluster_for_speaker)}")

        # ── Rebuild this asset's appearances from scratch ──────────────────
        db.execute(
            text("DELETE FROM person_appearances WHERE media_id = :mid"),
            {"mid": media_id},
        )
        db.commit()

        people_rows = db.execute(
            text("""SELECT id, display_name, name_source, voice_embedding, face_embedding,
                           thumbnail_url, status, anchor, anchor_samples
                    FROM people""")
        ).fetchall()
        people = [list(p[:8]) for p in people_rows]
        match_started = time.monotonic()
        voice_index = _SimIndex([p[3] for p in people])
        face_index = _SimIndex([p[4] for p in people])
        preferred_mask = [_preferred(p) for p in people]
        index_of = {p[0]: i for i, p in enumerate(people)}
        # Editor-approved spelling variants ("Alan Jackson" = "Allen Jackson")
        # compare as one name. Table appears with the API deploy; absent = none.
        try:
            name_equiv = dict(db.execute(text(
                "SELECT alias_key, canonical_key FROM person_name_equivalences")).fetchall())
        except Exception:
            db.rollback()
            name_equiv = {}

        def _name_key(n):
            k = normalize_name(n)
            return name_equiv.get(k, k)

        # Names an editor rejected ("None of these are this person"): never
        # given from a transcript again, only kept as a legacy suggestion.
        try:
            rejected_names = {r[0] for r in db.execute(text(
                "SELECT name_key FROM person_rejected_names")).fetchall()}
        except Exception:
            db.rollback()
            rejected_names = set()

        active_names = {
            _name_key(p[1]) for p in people
            if p[2] is not None and _status(p) == STATUS_ACTIVE and not is_machine_label(p[1])
        }

        # Confirmed anchor samples for THIS asset pin their speaker / face
        # cluster to the anchor before any similarity matching happens.
        pinned_speaker: dict[str, int] = {}
        pinned_cluster: dict[str, int] = {}
        for p in people_rows:
            if not p[7] or not p[8]:
                continue
            for sample in p[8]:
                if not isinstance(sample, dict) or sample.get("media_id") != media_id:
                    continue
                if sample.get("speaker_label"):
                    pinned_speaker[sample["speaker_label"]] = index_of[p[0]]
                if sample.get("face_cluster_id"):
                    pinned_cluster[sample["face_cluster_id"]] = index_of[p[0]]
        del people_rows

        tokenizer = model = None
        touched: list[str] = []
        stats_only: list[str] = []  # new face-only people: stats + hold, no LLM profile
        new_people = 0

        def _ensure_llm():
            nonlocal tokenizer, model
            if model is None:
                from tasks.analyze import _load_llm
                tokenizer, model = _load_llm()
            return tokenizer, model

        # Each diarized speaker in this asset must resolve to a DISTINCT person:
        # two different voices in the same video are never the same person.
        #
        # Assignment is GLOBAL, not first-come-first-served: the old loop
        # processed speakers in arbitrary SQL order and let whichever speaker
        # came first claim a person, even when another speaker in the same
        # video matched that person far more strongly. One such theft cascades
        # into a full rotation — the real owner takes the next-best person,
        # and the last speaker gets a brand-new "Person N". Instead, score
        # every speaker↔person pair first, then hand each person to their
        # STRONGEST claimant (pairs ranked by margin above their threshold, so
        # voice and face scores are comparable).
        assigned_pids: set[str] = set()

        speaker_signals: dict[str, tuple] = {}
        for spk, segs, secs, first_at in speaker_stats:
            cluster = cluster_for_speaker.get(spk)
            speaker_signals[spk] = (
                voice_map.get(spk),
                cluster[1] if cluster else None,
                cluster,
            )

        assignment: dict[str, tuple[int, float]] = {}
        for spk, idx in pinned_speaker.items():
            if spk in speaker_signals and people[idx][0] not in assigned_pids:
                assignment[spk] = (idx, 1.0)
                assigned_pids.add(people[idx][0])
                append_log(db, job_id, f"Speaker {spk} pinned to anchor {people[idx][1]} (confirmed sample)")
        candidates = _score_candidates(
            db, job_id, {k: v for k, v in speaker_signals.items() if k not in assignment},
            people, voice_index, face_index,
        )
        for rank, sim, spk, idx in sorted(candidates, key=lambda c: -c[0]):
            if spk in assignment or people[idx][0] in assigned_pids:
                continue
            assignment[spk] = (idx, sim)
            assigned_pids.add(people[idx][0])

        for spk, segs, secs, first_at in speaker_stats:
            voice, face, cluster = speaker_signals[spk]
            hit = assignment.get(spk)
            match, best_sim = (people[hit[0]], hit[1]) if hit else (None, 0.0)

            if match is None:
                pid = str(uuid.uuid4())
                tok, mdl = _ensure_llm()
                name = _extract_name(db, media_id, spk, tok, mdl)
                name_hint = name_hint_source = None
                if name and (_name_key(name) in rejected_names or normalize_name(name) in rejected_names):
                    name_hint, name_hint_source, name = name, "legacy_transcript_guess", None
                elif name and _name_key(name) in active_names:
                    # A name match alone never attaches: the prints above did
                    # not match that person, so this stays a separate unnamed
                    # person carrying the name as a hint for the review queue.
                    name_hint, name = name, None
                if name:
                    name_source = "auto"
                    active_names.add(_name_key(name))
                else:
                    count = db.execute(text("SELECT COUNT(*) FROM people")).fetchone()[0]
                    name = f"Person {count + 1}"
                    name_source = None
                db.execute(
                    text("""
                        INSERT INTO people (id, display_name, name_source, name_hint, name_hint_source,
                                            status, anchor, thumbnail_url, voice_embedding, face_embedding,
                                            created_at)
                        VALUES (:id, :name, :src, :hint, :hint_src, 'active', FALSE,
                                :thumb, CAST(:voice AS jsonb), CAST(:face AS jsonb), :now)
                    """),
                    {
                        "id": pid,
                        "name": name,
                        "src": name_source,
                        "hint": name_hint,
                        "hint_src": name_hint_source,
                        "thumb": cluster[2] if cluster else None,
                        "voice": json.dumps([float(x) for x in voice]) if voice else None,
                        "face": json.dumps([float(x) for x in face]) if face else None,
                        "now": datetime.utcnow(),
                    },
                )
                people.append([pid, name, name_source, voice, face, cluster[2] if cluster else None,
                               STATUS_ACTIVE, False])
                voice_index.set(len(people) - 1, voice)
                face_index.set(len(people) - 1, face)
                preferred_mask.append(False)
                new_people += 1
                append_log(
                    db, job_id,
                    f"New person: {name} (speaker {spk})"
                    + (f" — transcript name '{name_hint}' was rejected by an editor; kept as a legacy suggestion"
                       if name_hint_source else
                       f" — name hint '{name_hint}' kept separate: prints did not match" if name_hint else ""),
                )
            elif _status(match) != STATUS_ACTIVE or (len(match) > 7 and match[7]):
                # Anchors keep their fixed confirmed-sample centroid; held,
                # archived and rejected people never absorb new samples.
                pid = match[0]
                append_log(
                    db, job_id,
                    f"Matched speaker {spk} to {match[1]} (sim {best_sim:.2f}; "
                    f"{'anchor' if _status(match) == STATUS_ACTIVE else _status(match)}, print unchanged)",
                )
            else:
                pid = match[0]
                # Weight the person's existing embedding by how many assets
                # back it up (current asset's appearances were already deleted
                # above, so this counts prior assets only).
                n_prev = db.execute(
                    text("SELECT COUNT(*) FROM person_appearances WHERE person_id = :pid"),
                    {"pid": pid},
                ).fetchone()[0]
                w = max(BLEND_WEIGHT_FLOOR, float(min(int(n_prev), BLEND_WEIGHT_CAP)))
                if match[2] == "manual":
                    w = max(w, MANUAL_BLEND_FLOOR)
                new_voice = _blend(match[3], voice, w) if voice else match[3]
                new_face = _blend(match[4], face, w) if face else match[4]
                new_thumb = match[5] or (cluster[2] if cluster else None)
                db.execute(
                    text("""
                        UPDATE people SET
                          voice_embedding = CAST(:voice AS jsonb),
                          face_embedding = CAST(:face AS jsonb),
                          thumbnail_url = :thumb,
                          updated_at = :now
                        WHERE id = :pid
                    """),
                    {
                        "voice": json.dumps(new_voice) if new_voice else None,
                        "face": json.dumps(new_face) if new_face else None,
                        "thumb": new_thumb,
                        "now": datetime.utcnow(),
                        "pid": pid,
                    },
                )
                match[3], match[4], match[5] = new_voice, new_face, new_thumb
                voice_index.set(hit[0], new_voice)
                face_index.set(hit[0], new_face)
                append_log(db, job_id, f"Matched speaker {spk} to {match[1]} (sim {best_sim:.2f})")

            db.execute(
                text("""
                    INSERT INTO person_appearances
                      (id, person_id, media_id, speaker_label, face_cluster_id,
                       speaking_seconds, segment_count, first_spoken_at, off_camera, created_at)
                    VALUES (:id, :pid, :mid, :spk, :cid, :secs, :segs, :first, :off, :now)
                """),
                {
                    "id": str(uuid.uuid4()),
                    "pid": pid,
                    "mid": media_id,
                    "spk": spk,
                    "cid": cluster[0] if cluster else None,
                    "off": bool(asd_ran and not cluster),
                    "secs": float(secs) if secs is not None else None,
                    "segs": int(segs),
                    "first": float(first_at) if first_at is not None else None,
                    "now": datetime.utcnow(),
                },
            )
            db.commit()
            touched.append(pid)
            assigned_pids.add(pid)

        # Face-only clusters (people seen but never speaking): match against
        # known faces, or create a new person when the cluster is substantial
        # enough (on-screen long enough / seen often enough) to be a real person.
        def _cluster_screen_seconds(appearances) -> float:
            total = 0.0
            for a in appearances or []:
                total += max(0.0, float(a["end_time"]) - float(a["start_time"]))
            return total

        for row in clusters:
            if row[0] in attached_clusters:
                continue
            # The same strength bar applies to matching an existing person as to
            # creating one. Brief, blurry or background faces converge on a
            # generic "average face" print, so matching them unconditionally
            # turned one person into a hub that absorbed thousands of clips.
            screen_secs = _cluster_screen_seconds(row[3])
            n_appearances = len(row[3] or [])
            if screen_secs < FACE_ONLY_MIN_SECONDS or n_appearances < FACE_ONLY_MIN_APPEARANCES:
                append_log(
                    db, job_id,
                    f"Skipped weak face-only cluster {row[0]} ({screen_secs:.1f}s on screen, {n_appearances} appearances)",
                )
                continue
            import numpy as np
            if row[0] in pinned_cluster:
                best_idx, best_sim = pinned_cluster[row[0]], 1.0
            else:
                best_idx, best_sim = _best_face(face_index, row[1], np.asarray(preferred_mask, dtype=bool))
            best_p = people[best_idx] if best_idx is not None else None
            if best_p is not None and _status(best_p) == STATUS_HELD:
                append_log(
                    db, job_id,
                    f"Face-only cluster {row[0]} matches {best_p[1]}, which is held for review — not attached",
                )
                continue
            if best_p is None:
                pid = str(uuid.uuid4())
                count = db.execute(text("SELECT COUNT(*) FROM people")).fetchone()[0]
                name = f"Person {count + 1}"
                db.execute(
                    text("""
                        INSERT INTO people (id, display_name, name_source, status, anchor, thumbnail_url,
                                            voice_embedding, face_embedding, created_at)
                        VALUES (:id, :name, NULL, 'active', FALSE, :thumb, NULL, CAST(:face AS jsonb), :now)
                    """),
                    {
                        "id": pid,
                        "name": name,
                        "thumb": row[2],
                        "face": json.dumps([float(x) for x in row[1]]),
                        "now": datetime.utcnow(),
                    },
                )
                db.execute(
                    text("""
                        INSERT INTO person_appearances
                          (id, person_id, media_id, face_cluster_id, created_at)
                        VALUES (:id, :pid, :mid, :cid, :now)
                    """),
                    {"id": str(uuid.uuid4()), "pid": pid, "mid": media_id, "cid": row[0], "now": datetime.utcnow()},
                )
                db.commit()
                people.append([pid, name, None, None, [float(x) for x in row[1]], row[2], STATUS_ACTIVE, False])
                voice_index.set(len(people) - 1, None)
                face_index.set(len(people) - 1, people[-1][4])
                preferred_mask.append(False)
                stats_only.append(pid)
                new_people += 1
                append_log(
                    db, job_id,
                    f"New person from face-only cluster: {name} ({screen_secs:.1f}s on screen)",
                )
                continue
            existing = db.execute(
                text("SELECT id FROM person_appearances WHERE person_id = :pid AND media_id = :mid"),
                {"pid": best_p[0], "mid": media_id},
            ).fetchone()
            if existing:
                db.execute(
                    text("UPDATE person_appearances SET face_cluster_id = COALESCE(face_cluster_id, :cid) WHERE id = :aid"),
                    {"cid": row[0], "aid": existing[0]},
                )
            else:
                db.execute(
                    text("""
                        INSERT INTO person_appearances
                          (id, person_id, media_id, face_cluster_id, created_at)
                        VALUES (:id, :pid, :mid, :cid, :now)
                    """),
                    {"id": str(uuid.uuid4()), "pid": best_p[0], "mid": media_id, "cid": row[0], "now": datetime.utcnow()},
                )
                touched.append(best_p[0])
                append_log(
                    db, job_id,
                    f"Face-only appearance matched to {best_p[1]} (sim {best_sim:.2f})"
                    + (f" [{_status(best_p)}]" if _status(best_p) != STATUS_ACTIVE else ""),
                )
            db.commit()

        append_log(
            db, job_id,
            f"Matched against {len(people)} people in {time.monotonic() - match_started:.1f}s",
        )

        # Drop auto-created people that no longer have any appearances (stale
        # from re-runs). Manually named people are never auto-deleted — the
        # user invested in labeling them, so keep them for future matching.
        # Archived / rejected / held people and anchors are kept: their prints
        # are what stops the same junk or the same identity regenerating.
        db.execute(text("""
            DELETE FROM people
            WHERE id NOT IN (SELECT DISTINCT person_id FROM person_appearances)
              AND (name_source IS NULL OR name_source != 'manual')
              AND coalesce(status, 'active') = 'active'
              AND NOT coalesce(anchor, FALSE)
        """))
        db.commit()

        touched = list(dict.fromkeys(touched))
        _apply_runaway_holds(db, job_id, touched + stats_only)
        _refresh_person_stats(db, touched + stats_only)
        db.commit()

        # ── AI profiles for everyone touched ────────────────────────────────
        # Release the global lock first: matching/writes above are done, and
        # profiling is pure LLM work + per-person UPDATEs that are safe to run
        # concurrently. Holding the lock here serialized all identify jobs and
        # left the second GPU idle during library re-analysis.
        db.execute(text("SELECT pg_advisory_unlock(hashtext('obtv_identify'))"))
        db.commit()
        locked = False

        touched = [
            pid for pid in touched
            if (db.execute(text("SELECT coalesce(status, 'active') FROM people WHERE id = :pid"),
                           {"pid": pid}).scalar() or "") == STATUS_ACTIVE
        ]
        db.commit()
        if touched:
            update_job(db, job_id, progress=60.0)
            append_log(db, job_id, f"Generating AI profiles for {len(touched)} people...")
            tok, mdl = _ensure_llm()
            for i, pid in enumerate(touched, 1):
                name_row = db.execute(
                    text("SELECT display_name, name_source, summary FROM people WHERE id = :pid"),
                    {"pid": pid},
                ).fetchone()
                db.commit()
                update_job(db, job_id, progress=60.0 + 38.0 * i / len(touched))
                # A hand-named person's existing bio (generated or hand-edited)
                # only changes when an editor presses rebuild; ingesting another
                # episode must not silently rewrite it.
                if name_row and name_row[1] == "manual" and (name_row[2] or "").strip():
                    append_log(db, job_id, f"Profile {i}/{len(touched)}: {name_row[0]} kept (manually named; rebuild to refresh)")
                    continue
                append_log(db, job_id, f"Profile {i}/{len(touched)}: {name_row[0] if name_row else pid}")
                # Retry once on deadlock/lock-timeout: transient collisions
                # with API startup migrations or concurrent identify runs.
                for attempt in (1, 2):
                    try:
                        _profile_person(db, pid, tok, mdl, job_id)
                        break
                    except OperationalError as e:
                        db.rollback()
                        if attempt == 2:
                            append_log(db, job_id, f"Profile skipped for {pid}: {e.orig}")
                        else:
                            time.sleep(3)

        update_job(db, job_id, status="success", finished_at=datetime.utcnow(), progress=100.0)
        append_log(
            db, job_id,
            f"Identification complete: {len(speaker_stats)} speakers, {new_people} new people, {len(touched)} profiles updated",
        )

    except Exception as e:
        db.rollback()
        update_job(db, job_id, status="error", error_message=str(e), finished_at=datetime.utcnow())
        raise
    finally:
        if locked:
            try:
                from sqlalchemy import text
                db.execute(text("SELECT pg_advisory_unlock(hashtext('obtv_identify'))"))
                db.commit()
            except Exception:
                pass
        db.close()


def _upload_temp_image(path: str) -> str:
    """Upload a file to a short-lived public host and return its URL.
    Google Lens (SerpAPI) can only fetch images by URL, so the face crop must
    be briefly reachable from the internet. Tries several anonymous temp hosts
    in order — any one of them being down (e.g. litterbox 500s) must not break
    the search."""
    import httpx
    import logging
    logger = logging.getLogger(__name__)

    def _litterbox(fh):
        resp = httpx.post(
            "https://litterbox.catbox.moe/resources/internals/api.php",
            data={"reqtype": "fileupload", "time": "1h"},
            files={"fileToUpload": (os.path.basename(path), fh, "image/jpeg")},
            timeout=60.0,
        )
        resp.raise_for_status()
        return resp.text.strip()

    def _uguu(fh):
        resp = httpx.post(
            "https://uguu.se/upload",
            files={"files[]": (os.path.basename(path), fh, "image/jpeg")},
            timeout=60.0,
        )
        resp.raise_for_status()
        data = resp.json()
        return str(((data.get("files") or [{}])[0]).get("url") or "").strip()

    def _0x0(fh):
        resp = httpx.post(
            "https://0x0.st",
            data={"expires": "1"},  # hours
            files={"file": (os.path.basename(path), fh, "image/jpeg")},
            headers={"User-Agent": "obtv-ai-face-search/1.0"},
            timeout=60.0,
        )
        resp.raise_for_status()
        return resp.text.strip()

    errors = []
    for name, fn in (("litterbox", _litterbox), ("uguu", _uguu), ("0x0.st", _0x0)):
        try:
            with open(path, "rb") as fh:
                url = fn(fh)
            if url.startswith("http"):
                return url
            errors.append(f"{name}: unexpected response {url[:80]!r}")
        except Exception as exc:
            errors.append(f"{name}: {str(exc)[:120]}")
            logger.warning("Temp image upload via %s failed: %s", name, exc)
    raise RuntimeError(
        "All temporary image hosts failed — try again in a few minutes. ("
        + "; ".join(errors) + ")"
    )


@celery_app.task(name="tasks.identify.face_search", queue="cpu")
def face_search(person_id: str, job_id: str = ""):
    """Reverse-search a person's face on the web via Google Lens (SerpAPI).

    Uploads the person's face thumbnail to a 1-hour temporary public host,
    runs a Google Lens visual match search on it, and stores the top
    candidates in people.face_search for the UI to present. A human decides
    what to do with the candidates — nothing is renamed automatically."""
    import httpx
    from datetime import datetime, timezone
    from sqlalchemy import text
    from config import SERPAPI_KEY, THUMBNAILS_DIR

    db = get_session()

    def _store(payload: dict):
        db.rollback()
        db.execute(
            text("UPDATE people SET face_search = CAST(:p AS jsonb) WHERE id = :pid"),
            {"p": json.dumps(payload), "pid": person_id},
        )
        db.commit()

    try:
        row = db.execute(
            text("SELECT thumbnail_url FROM people WHERE id = :pid"),
            {"pid": person_id},
        ).fetchone()
        if row is None:
            return
        if not SERPAPI_KEY:
            _store({"status": "error", "error": "SERPAPI_KEY is not configured on the server"})
            return
        thumb = os.path.join(THUMBNAILS_DIR, os.path.basename(row[0] or ""))
        if not row[0] or not os.path.isfile(thumb):
            _store({"status": "error", "error": "Face thumbnail file not found"})
            return

        image_url = _upload_temp_image(thumb)
        try:
            with httpx.Client(timeout=90.0) as client:
                resp = client.get(
                    "https://serpapi.com/search.json",
                    params={"engine": "google_lens", "url": image_url, "api_key": SERPAPI_KEY},
                )
                resp.raise_for_status()
                data = resp.json()
        except httpx.HTTPStatusError as exc:
            # Never persist the raw exception — httpx embeds the full request
            # URL (including api_key) in its message.
            raise RuntimeError(f"SerpAPI returned HTTP {exc.response.status_code}") from None
        if data.get("error"):
            raise RuntimeError(str(data["error"])[:300])

        candidates = []
        for m in (data.get("visual_matches") or [])[:15]:
            title = str(m.get("title") or "").strip()
            link = str(m.get("link") or "").strip()
            if not title or not link:
                continue
            candidates.append({
                "title": title[:200],
                "link": link,
                "source": (str(m.get("source")) if m.get("source") else None),
                "thumbnail": (str(m.get("thumbnail")) if m.get("thumbnail") else None),
            })
        _store({
            "status": "done",
            "searched_at": datetime.now(timezone.utc).isoformat(),
            "candidates": candidates,
        })
    except Exception as exc:
        # Belt and braces: strip any api_key that made it into the message.
        import re
        msg = re.sub(r"api_key=[^&\s'\"]+", "api_key=***", str(exc))
        try:
            _store({"status": "error", "error": msg[:300]})
        except Exception:
            pass
        raise
    finally:
        db.close()


@celery_app.task(base=RemoteInferenceTask, name="tasks.identify.regenerate_profile", queue=inference_queue())
def regenerate_profile(person_id: str, job_id: str = "", use_web: bool = False):
    """Rebuild one person's LLM profile (summary/speech style/topics).

    Queued fire-and-forget after a manual rename so the bio reflects the
    new name instead of whatever identity the LLM inferred from speech.
    With use_web=True, self-hosted SearXNG results for the person's name are
    added as (guarded) context so the bio can reflect their real-world role.
    """
    db = get_session()
    try:
        from tasks.analyze import _load_llm
        tokenizer, model = _load_llm()
        _profile_person(db, person_id, tokenizer, model, job_id, use_web=use_web)
    finally:
        db.close()


# ── identify-only runs (People → Maintenance) ───────────────────────────────

_CLIP_COLS = ("person_id", "speaker_label", "face_cluster_id", "off_camera", "speaking_seconds",
              "segment_count", "first_spoken_at", "merged_from", "created_at")


def _clip_json(row) -> dict:
    out = {}
    for k in _CLIP_COLS:
        v = row.get(k)
        out[k] = v.isoformat() if isinstance(v, datetime) else v
    return out


def _record_change(db, run_id, item_id, media_id, seq, kind, appearance_id=None, person_id=None,
                   before=None, after=None):
    from sqlalchemy import text
    db.execute(text("""
        INSERT INTO identify_relink_changes (id, run_id, item_id, media_id, seq, kind, appearance_id,
                                             person_id, before, after, created_at)
        VALUES (:id, :run, :item, :mid, :seq, :kind, :aid, :pid, CAST(:before AS jsonb),
                CAST(:after AS jsonb), :now)
    """), {"id": str(uuid.uuid4()), "run": run_id, "item": item_id, "mid": media_id, "seq": seq,
           "kind": kind, "aid": appearance_id, "pid": person_id,
           "before": json.dumps(before) if before is not None else None,
           "after": json.dumps(after) if after is not None else None, "now": datetime.utcnow()})


def _person_snapshot(db, pid) -> dict | None:
    """Fields an editor can change; undo deletes a created Person N only when
    none of them changed since the run."""
    from sqlalchemy import text
    row = db.execute(text("""
        SELECT display_name, name_source, name_hint, status, anchor, review_required, summary, updated_at
        FROM people WHERE id = :pid
    """), {"pid": pid}).fetchone()
    if row is None:
        return None
    keys = ("display_name", "name_source", "name_hint", "status", "anchor", "review_required", "summary", "updated_at")
    return {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in zip(keys, row)}


def _second_pass(db, media_id, links, run_id, item_id, seq, log):
    """Identify leftovers after the re-link, under the current matching rules,
    without touching anything else on the asset.

    Leftovers: faces an identify-only run detached from a voice that no clip
    holds now, and lip-synced voices with no clip. The synced face's print
    decides; a voice alone never attaches; a face match whose voice print
    clearly disagrees (VOICE_VETO_THRESHOLD) becomes a new Person N. Faces
    held for review are not attached; too-brief faces are skipped. Nobody's
    print is blended; a new Person N gets its print from its own clips. No
    names from transcripts. Returns (seq, affected people, report).
    """
    from sqlalchemy import text
    import numpy as np

    rep = {"attached_voices": [], "new_people": [], "voice_disagreed": [], "attached_faces": [],
           "skipped": []}
    rows = [dict(r._mapping) for r in db.execute(text("""
        SELECT id, person_id, speaker_label, face_cluster_id, off_camera FROM person_appearances
        WHERE media_id = :mid"""), {"mid": media_id}).fetchall()]
    held_clusters = {r["face_cluster_id"] for r in rows if r["face_cluster_id"]}
    speaking_labels = {r["speaker_label"] for r in rows if r["speaker_label"]}

    detached = set()
    for (faces,) in db.execute(text("""
        SELECT i.result->'detached_faces' FROM identify_relink_items i
        JOIN identify_relink_runs r ON r.id = i.run_id
        WHERE i.media_id = :mid AND i.status = 'done' AND r.status NOT IN ('undoing', 'undone')
    """), {"mid": media_id}).fetchall():
        for f in faces or []:
            if isinstance(f, dict) and f.get("face_cluster_id"):
                detached.add(f["face_cluster_id"])

    clusters = {r[0]: r for r in db.execute(text("""
        SELECT cluster_id, embedding, thumbnail_url, appearances FROM face_clusters
        WHERE media_id = :mid AND embedding IS NOT NULL"""), {"mid": media_id}).fetchall()}
    stats = {r[0]: r for r in db.execute(text("""
        SELECT speaker, COUNT(*), SUM(end_time - start_time), MIN(start_time) FROM transcript_segments
        WHERE media_id = :mid AND speaker IS NOT NULL GROUP BY speaker"""), {"mid": media_id}).fetchall()}
    lost_voices = sorted(s for s in links if s not in speaking_labels and s in stats)
    lost_faces = sorted(c for c in detached if c in clusters and c not in held_clusters)
    if not lost_voices and not lost_faces:
        return seq, [], rep

    emb_row = db.execute(text("SELECT speaker_embeddings FROM media_assets WHERE id = :mid"),
                         {"mid": media_id}).fetchone()
    voice_map = (emb_row[0] or {}) if emb_row else {}
    people_rows = db.execute(text("""
        SELECT id, display_name, name_source, voice_embedding, face_embedding, thumbnail_url, status,
               anchor, anchor_samples FROM people""")).fetchall()
    people = [list(p[:8]) for p in people_rows]
    index_of = {p[0]: i for i, p in enumerate(people)}
    voice_index = _SimIndex([p[3] for p in people])
    face_index = _SimIndex([p[4] for p in people])
    preferred = [_preferred(p) for p in people]
    pinned_speaker, pinned_cluster = {}, {}
    for p in people_rows:
        if not p[7] or not p[8]:
            continue
        for smp in p[8]:
            if isinstance(smp, dict) and smp.get("media_id") == media_id:
                if smp.get("speaker_label"):
                    pinned_speaker[smp["speaker_label"]] = index_of[p[0]]
                if smp.get("face_cluster_id"):
                    pinned_cluster[smp["face_cluster_id"]] = index_of[p[0]]
    del people_rows
    speakers_on_asset = {r["person_id"] for r in rows if r["speaker_label"]}
    affected: list[str] = []

    def name(idx):
        return people[idx][1]

    def best_face(emb, exclude: set):
        fs = face_index.sims(emb)
        with np.errstate(invalid="ignore"):
            ok = fs >= FACE_SIM_THRESHOLD
        for pid in exclude:
            if pid in index_of and index_of[pid] < len(ok):
                ok[index_of[pid]] = False
        if not ok.any():
            return None, 0.0
        pref = np.zeros(len(fs), dtype=bool)
        pref[: min(len(preferred), len(fs))] = preferred[: len(fs)]
        scored = np.where(ok, fs, -np.inf) + np.where(pref & ok, ANCHOR_PREFERENCE_MARGIN, 0.0)
        idx = int(np.argmax(scored))
        return idx, float(fs[idx])

    def new_person(voice, face, thumb):
        nonlocal seq
        pid = str(uuid.uuid4())
        count = db.execute(text("SELECT COUNT(*) FROM people")).fetchone()[0]
        pname = f"Person {count + 1}"
        db.execute(text("""
            INSERT INTO people (id, display_name, name_source, status, anchor, thumbnail_url,
                                voice_embedding, face_embedding, created_at)
            VALUES (:id, :name, NULL, 'active', FALSE, :thumb, CAST(:voice AS jsonb), CAST(:face AS jsonb), :now)
        """), {"id": pid, "name": pname, "thumb": thumb,
               "voice": json.dumps([float(x) for x in voice]) if voice else None,
               "face": json.dumps([float(x) for x in face]) if face else None, "now": datetime.utcnow()})
        people.append([pid, pname, None, voice, face, thumb, STATUS_ACTIVE, False])
        index_of[pid] = len(people) - 1
        voice_index.set(len(people) - 1, voice)
        face_index.set(len(people) - 1, face)
        preferred.append(False)
        seq += 1
        _record_change(db, run_id, item_id, media_id, seq, "person", person_id=pid, after={"display_name": pname})
        log(f"Second pass: new {pname}")
        return pid, pname

    def insert_clip(clip):
        nonlocal seq
        aid = str(uuid.uuid4())
        clip = {"merged_from": None, "speaking_seconds": None, "segment_count": None, "first_spoken_at": None,
                "speaker_label": None, "off_camera": False, **clip, "created_at": datetime.utcnow()}
        db.execute(text("""
            INSERT INTO person_appearances (id, person_id, media_id, speaker_label, face_cluster_id,
                speaking_seconds, segment_count, first_spoken_at, off_camera, created_at)
            VALUES (:id, :pid, :mid, :spk, :cid, :secs, :segs, :first, :off, :now)
        """), {"id": aid, "pid": clip["person_id"], "mid": media_id, "spk": clip["speaker_label"],
               "cid": clip["face_cluster_id"], "secs": clip["speaking_seconds"], "segs": clip["segment_count"],
               "first": clip["first_spoken_at"], "off": clip["off_camera"], "now": clip["created_at"]})
        seq += 1
        _record_change(db, run_id, item_id, media_id, seq, "insert", appearance_id=aid,
                       person_id=clip["person_id"], after=_clip_json(clip))
        affected.append(clip["person_id"])
        held_clusters.add(clip["face_cluster_id"])

    # Lip-synced voices with no person.
    for spk in lost_voices:
        cid = links[spk]
        _s, segs, secs, first = stats[spk]
        voice = voice_map.get(spk)
        cluster = clusters[cid]
        speech = {"speaker_label": spk, "speaking_seconds": float(secs) if secs is not None else None,
                  "segment_count": int(segs), "first_spoken_at": float(first) if first is not None else None}
        holder = next((r for r in rows if r["face_cluster_id"] == cid), None)
        if holder is not None and holder["speaker_label"]:
            rep["skipped"].append({"speaker_label": spk, "face_cluster_id": cid,
                                   "reason": "synced face is on another voice's clip (confirmed or ambiguous)"})
            continue
        if spk in pinned_speaker:
            idx, how = pinned_speaker[spk], "confirmed sample"
        elif holder is not None:
            idx, how = index_of.get(holder["person_id"]), "face already on this person"
        else:
            idx, sim = best_face(cluster[1], speakers_on_asset)
            how = f"face print {sim:.2f}"
        if idx is not None and people[idx][0] in speakers_on_asset:
            rep["skipped"].append({"speaker_label": spk, "person_id": people[idx][0],
                                   "reason": "matched person already speaks as another voice on this asset"})
            continue
        if idx is not None and how != "confirmed sample" and voice and people[idx][3]:
            vsim = _cosine(voice, people[idx][3])
            if vsim < VOICE_VETO_THRESHOLD:
                pid, pname = new_person(voice, None if holder is not None else cluster[1],
                                        None if holder is not None else cluster[2])
                insert_clip({"person_id": pid, **speech,
                             "face_cluster_id": None if holder is not None else cid})
                rep["voice_disagreed"].append({"speaker_label": spk, "face_person_id": people[idx][0],
                                               "voice_similarity": round(vsim, 2), "person_id": pid})
                rep["new_people"].append({"person_id": pid, "speaker_label": spk, "face_cluster_id": cid})
                speakers_on_asset.add(pid)
                continue
        if idx is None:
            pid, pname = new_person(voice, cluster[1], cluster[2])
            insert_clip({"person_id": pid, **speech, "face_cluster_id": cid})
            rep["new_people"].append({"person_id": pid, "speaker_label": spk, "face_cluster_id": cid})
            speakers_on_asset.add(pid)
            continue
        pid = people[idx][0]
        if holder is not None:
            # The synced face's clip already belongs to this person: it now
            # also carries the voice.
            full = dict(db.execute(text("SELECT * FROM person_appearances WHERE id = :id"),
                                   {"id": holder["id"]}).fetchone()._mapping)
            db.execute(text("""
                UPDATE person_appearances SET speaker_label = :spk, speaking_seconds = :secs,
                       segment_count = :segs, first_spoken_at = :first, off_camera = FALSE WHERE id = :id
            """), {"spk": spk, "secs": speech["speaking_seconds"], "segs": speech["segment_count"],
                   "first": speech["first_spoken_at"], "id": holder["id"]})
            seq += 1
            after = {**_clip_json(full), **speech, "off_camera": False}
            _record_change(db, run_id, item_id, media_id, seq, "update", appearance_id=holder["id"],
                           person_id=pid, before=_clip_json(full), after=after)
            holder["speaker_label"] = spk
            affected.append(pid)
        else:
            insert_clip({"person_id": pid, **speech, "face_cluster_id": cid})
        speakers_on_asset.add(pid)
        rep["attached_voices"].append({"speaker_label": spk, "person_id": pid, "face_cluster_id": cid, "how": how})
        log(f"Second pass: voice {spk} attached to {name(idx)} ({how})")

    # Faces detached from a voice that nobody holds now.
    for cid in lost_faces:
        if cid in held_clusters:
            continue
        row = clusters[cid]
        secs = sum(max(0.0, float(a["end_time"]) - float(a["start_time"])) for a in (row[3] or []))
        n_app = len(row[3] or [])
        if secs < FACE_ONLY_MIN_SECONDS or n_app < FACE_ONLY_MIN_APPEARANCES:
            rep["skipped"].append({"face_cluster_id": cid, "reason": f"too brief ({secs:.0f}s, {n_app} scenes)"})
            continue
        if cid in pinned_cluster:
            idx, how = pinned_cluster[cid], "confirmed sample"
        else:
            idx, sim = best_face(row[1], set())
            how = f"face print {sim:.2f}"
        if idx is not None and _status(people[idx]) == STATUS_HELD:
            rep["skipped"].append({"face_cluster_id": cid, "person_id": people[idx][0],
                                   "reason": "matches a person held for review"})
            continue
        if idx is None:
            pid, _n = new_person(None, row[1], row[2])
            insert_clip({"person_id": pid, "face_cluster_id": cid})
            rep["new_people"].append({"person_id": pid, "face_cluster_id": cid})
            continue
        insert_clip({"person_id": people[idx][0], "face_cluster_id": cid})
        rep["attached_faces"].append({"face_cluster_id": cid, "person_id": people[idx][0], "how": how})
        log(f"Second pass: face {cid} attached to {name(idx)} ({how})")

    return seq, list(dict.fromkeys(affected)), rep


@celery_app.task(name="tasks.identify.relink_people", queue="llm")
def relink_people(run_id: str, item_id: str, media_id: str, second_pass: bool = False):
    """Identify-only re-link of one asset (People → Maintenance run).

    Replaces voice-to-face links with the lip-sync result on the people
    already attached to the asset. Never creates, deletes, renames, unnames,
    merges or re-blends anyone, and running it again changes nothing. Every
    change is saved (identify_relink_changes) so the run can be undone. With
    second_pass, leftovers go through matching (see _second_pass).
    Published at low priority by the API run loop; writes its own item row in
    the same transaction as the changes.
    """
    from sqlalchemy import text
    from tasks.speaker_links import links_from_sync, plan_relink

    db = get_session()
    locked = False

    def finish(status, result=None, error=None):
        db.execute(text("""
            UPDATE identify_relink_items
            SET status = :st, result = CAST(:res AS jsonb), error = :err, finished_at = :now
            WHERE id = :id AND run_id = :run
        """), {"st": status, "res": json.dumps(result) if result is not None else None,
               "err": error, "now": datetime.utcnow(), "id": item_id, "run": run_id})
        db.commit()

    try:
        db.execute(text("SELECT pg_advisory_lock(hashtext('obtv_identify'))"))
        locked = True
        state = db.execute(text("SELECT status FROM identify_relink_items WHERE id = :id AND run_id = :run"),
                           {"id": item_id, "run": run_id}).scalar()
        if state != "queued":
            db.commit()
            return  # already finished (duplicate delivery) or no longer part of a run
        asd_ran = db.execute(text("SELECT 1 FROM active_speaker_runs WHERE media_id = :mid"),
                             {"mid": media_id}).fetchone() is not None
        full = {r.id: dict(r._mapping) for r in db.execute(text(
            "SELECT * FROM person_appearances WHERE media_id = :mid"), {"mid": media_id}).fetchall()}
        apps = [{k: a[k] for k in ("id", "person_id", "speaker_label", "face_cluster_id", "off_camera")}
                for a in full.values()]
        if not asd_ran:
            finish("skipped", {"reason": "no lip-sync result for this asset yet"})
            return
        if not apps:
            finish("skipped", {"reason": "no people attached to this asset"})
            return

        clusters = {r[0] for r in db.execute(text(
            "SELECT cluster_id FROM face_clusters WHERE media_id = :mid AND embedding IS NOT NULL"),
            {"mid": media_id}).fetchall()}
        sync_rows = db.execute(text("""
            SELECT speaker_label, face_cluster_id, synced_windows, synced_seconds
            FROM speaker_face_sync WHERE media_id = :mid
        """), {"mid": media_id}).fetchall()
        links = links_from_sync([r for r in sync_rows if r[1] in clusters])

        confirmed_speakers, confirmed_clusters = set(), set()
        for (samples,) in db.execute(text("""
            SELECT anchor_samples FROM people
            WHERE id IN (SELECT person_id FROM person_appearances WHERE media_id = :mid)
              AND anchor_samples IS NOT NULL
        """), {"mid": media_id}).fetchall():
            for s in samples or []:
                if isinstance(s, dict) and s.get("media_id") == media_id:
                    if s.get("speaker_label"):
                        confirmed_speakers.add(s["speaker_label"])
                    if s.get("face_cluster_id"):
                        confirmed_clusters.add(s["face_cluster_id"])

        plan = plan_relink(apps, links, confirmed_speakers, confirmed_clusters)
        seq = 0
        for u in plan["updates"]:
            before = full[u["id"]]
            db.execute(text("""
                UPDATE person_appearances SET face_cluster_id = :cid, off_camera = :off WHERE id = :id
            """), {"cid": u["face_cluster_id"], "off": u["off_camera"], "id": u["id"]})
            seq += 1
            _record_change(db, run_id, item_id, media_id, seq, "update", appearance_id=u["id"],
                           person_id=before["person_id"], before=_clip_json(before),
                           after={**_clip_json(before), "face_cluster_id": u["face_cluster_id"],
                                  "off_camera": u["off_camera"]})
        for aid in plan["deletes"]:
            seq += 1
            _record_change(db, run_id, item_id, media_id, seq, "delete", appearance_id=aid,
                           person_id=full[aid]["person_id"], before=_clip_json(full[aid]))
        if plan["deletes"]:
            db.execute(text("DELETE FROM person_appearances WHERE id = ANY(:ids)"), {"ids": plan["deletes"]})

        affected = list(plan["affected_people"])
        second = None
        if second_pass:
            # The detached faces of THIS item count too: write the plan's
            # result first so _second_pass sees them.
            db.execute(text("""UPDATE identify_relink_items SET status = 'done', result = CAST(:res AS jsonb)
                               WHERE id = :id"""),
                       {"res": json.dumps({"detached_faces": plan["detached_faces"]}), "id": item_id})
            seq, more, second = _second_pass(db, media_id, links, run_id, item_id, seq, lambda _m: None)
            affected += more
        affected = list(dict.fromkeys(affected))
        if affected:
            # Speaking / on-screen seconds and quality score only — no names,
            # statuses, holds or prints change.
            _refresh_person_stats(db, affected)
        if second:
            for np_ in second["new_people"]:
                snap = _person_snapshot(db, np_["person_id"])
                db.execute(text("""UPDATE identify_relink_changes SET after = CAST(:a AS jsonb)
                                   WHERE item_id = :item AND kind = 'person' AND person_id = :pid"""),
                           {"a": json.dumps(snap), "item": item_id, "pid": np_["person_id"]})

        result = {k: v for k, v in plan.items() if k not in ("updates", "deletes")}
        result["affected_people"] = affected
        result["changed_rows"] = seq
        result["lip_sync_links"] = len(links)
        if second is not None:
            result["second_pass"] = second
        db.execute(text("""
            UPDATE identify_relink_items SET status = 'done', result = CAST(:res AS jsonb), error = NULL,
                   finished_at = :now WHERE id = :id AND run_id = :run
        """), {"res": json.dumps(result), "now": datetime.utcnow(), "id": item_id, "run": run_id})
        db.commit()
    except Exception as e:  # noqa: BLE001 — recorded on the item; the run continues
        db.rollback()
        try:
            finish("error", error=f"{type(e).__name__}: {e}"[:2000])
        except Exception:
            db.rollback()
    finally:
        if locked:
            try:
                db.execute(text("SELECT pg_advisory_unlock(hashtext('obtv_identify'))"))
                db.commit()
            except Exception:
                pass
        db.close()


@celery_app.task(name="tasks.identify.undo_relink", queue="llm")
def undo_relink(run_id: str, item_id: str, media_id: str):
    """Undo one asset of an identify-only run: restore the saved clips.

    Clips changed since the run (by hand or by any other job) are left as
    they are and reported. Never touches people; the API deletes untouched
    Person N created by the second pass after every asset is undone.
    """
    from sqlalchemy import text
    from tasks.speaker_links import plan_undo

    db = get_session()
    locked = False
    try:
        db.execute(text("SELECT pg_advisory_lock(hashtext('obtv_identify'))"))
        locked = True
        state = db.execute(text("SELECT status FROM identify_relink_items WHERE id = :id AND run_id = :run"),
                           {"id": item_id, "run": run_id}).scalar()
        if state != "undo_queued":
            db.commit()
            return
        changes = [dict(r._mapping) for r in db.execute(text("""
            SELECT id, kind, appearance_id, before, after FROM identify_relink_changes
            WHERE item_id = :item AND kind IN ('update', 'delete', 'insert') ORDER BY seq
        """), {"item": item_id}).fetchall()]
        current = {r.id: dict(r._mapping) for r in db.execute(text("""
            SELECT id, person_id, speaker_label, face_cluster_id, off_camera FROM person_appearances
            WHERE media_id = :mid"""), {"mid": media_id}).fetchall()}
        wanted = {(c["before"] or {}).get("person_id") for c in changes if c["kind"] == "delete"}
        exist = set(db.execute(text("SELECT id FROM people WHERE id = ANY(:ids)"),
                               {"ids": [p for p in wanted if p]}).scalars().all()) if wanted else set()
        plan = plan_undo(changes, current, exist)

        affected = set()
        if plan["deletes"]:
            affected.update(current[a]["person_id"] for a in plan["deletes"])
            db.execute(text("DELETE FROM person_appearances WHERE id = ANY(:ids)"), {"ids": plan["deletes"]})
        for aid, before in plan["restores"]:
            db.execute(text("""
                UPDATE person_appearances SET speaker_label = :spk, face_cluster_id = :cid, off_camera = :off,
                       speaking_seconds = :secs, segment_count = :segs, first_spoken_at = :first
                WHERE id = :id
            """), {"spk": before.get("speaker_label"), "cid": before.get("face_cluster_id"),
                   "off": bool(before.get("off_camera")), "secs": before.get("speaking_seconds"),
                   "segs": before.get("segment_count"), "first": before.get("first_spoken_at"), "id": aid})
            affected.add(before.get("person_id"))
        for aid, b in plan["reinserts"]:
            db.execute(text("""
                INSERT INTO person_appearances (id, person_id, media_id, speaker_label, face_cluster_id,
                    speaking_seconds, segment_count, first_spoken_at, merged_from, off_camera, created_at)
                VALUES (:id, :pid, :mid, :spk, :cid, :secs, :segs, :first, CAST(:merged AS jsonb), :off, :created)
            """), {"id": aid, "pid": b["person_id"], "mid": media_id, "spk": b.get("speaker_label"),
                   "cid": b.get("face_cluster_id"), "secs": b.get("speaking_seconds"),
                   "segs": b.get("segment_count"), "first": b.get("first_spoken_at"),
                   "merged": json.dumps(b["merged_from"]) if b.get("merged_from") is not None else None,
                   "off": bool(b.get("off_camera")),
                   "created": datetime.fromisoformat(b["created_at"]) if b.get("created_at") else datetime.utcnow()})
            affected.add(b["person_id"])
        for cid, res in plan["results"].items():
            db.execute(text("UPDATE identify_relink_changes SET undo = CAST(:u AS jsonb) WHERE id = :id"),
                       {"u": json.dumps(res), "id": cid})
        affected.discard(None)
        if affected:
            _refresh_person_stats(db, sorted(affected))
        db.execute(text("""UPDATE identify_relink_items SET status = 'undone', finished_at = :now
                           WHERE id = :id AND run_id = :run"""),
                   {"now": datetime.utcnow(), "id": item_id, "run": run_id})
        db.commit()
    except Exception as e:  # noqa: BLE001
        db.rollback()
        try:
            db.execute(text("""UPDATE identify_relink_items SET status = 'undo_error', error = :err,
                               finished_at = :now WHERE id = :id AND run_id = :run"""),
                       {"err": f"Undo: {type(e).__name__}: {e}"[:2000], "now": datetime.utcnow(),
                        "id": item_id, "run": run_id})
            db.commit()
        except Exception:
            db.rollback()
    finally:
        if locked:
            try:
                db.execute(text("SELECT pg_advisory_unlock(hashtext('obtv_identify'))"))
                db.commit()
            except Exception:
                pass
        db.close()
