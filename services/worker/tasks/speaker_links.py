"""Pure rules for active speaker detection (no torch / DB imports, unit-tested).

A voice is tied to a face only when that face's lips were in sync with the
voice's speech. Scene overlap (who is on screen while someone talks) is not
evidence: voiceover narrates B-roll and reaction shots constantly.
"""

WINDOW_SECONDS = 3.0          # longest scored speech window
MIN_WINDOW_SECONDS = 1.0      # shorter speech turns are skipped
WINDOWS_PER_SPEAKER = 24      # sampled across the speaker's whole timeline
WINDOWS_PER_ASSET = 200
TRACK_MIN_SECONDS = 0.8       # face must be tracked this long inside a window
SYNC_SCORE = 0.0              # Light-ASD logit; > 0 means "speaking"
SYNC_FRACTION = 0.5           # share of the track's frames that must be speaking

# Identify links speaker → face cluster only with this much agreement.
LINK_MIN_WINDOWS = 2
LINK_MIN_SECONDS = 3.0
LINK_DOMINANCE = 0.6          # cluster's share of the speaker's synced windows


def speech_windows(segments, per_speaker=WINDOWS_PER_SPEAKER, cap=WINDOWS_PER_ASSET):
    """segments: iterable of (speaker, start, end). Returns sorted
    [(speaker, start, end)] windows of MIN..WINDOW seconds, evenly spread
    over each speaker's speech so one long monologue can't use the budget."""
    by_spk: dict[str, list] = {}
    for spk, s, e in segments:
        s, e = float(s), float(e)
        t = s
        while e - t >= MIN_WINDOW_SECONDS:
            w_end = min(e, t + WINDOW_SECONDS)
            by_spk.setdefault(spk, []).append((spk, t, w_end))
            t = w_end
    if not by_spk:
        return []
    budget = max(1, min(per_speaker, cap // len(by_spk)))
    out = []
    for wins in by_spk.values():
        wins.sort(key=lambda w: w[1])
        if len(wins) <= budget:
            out.extend(wins)
        else:
            step = len(wins) / budget
            out.extend(wins[int(i * step)] for i in range(budget))
    out.sort(key=lambda w: w[1])
    return out[:cap]


def window_winner(track_results):
    """track_results: [(cluster_id_or_None, frame_scores list)]. Returns
    (cluster_id_or_None, synced_seconds, mean_score) for the face whose lips
    were in sync, or None when nobody on screen was speaking it."""
    best = None
    for cid, scores in track_results:
        n = len(scores)
        if n == 0:
            continue
        speaking = sum(1 for x in scores if x > SYNC_SCORE)
        mean = sum(scores) / n
        if mean <= SYNC_SCORE or speaking / n < SYNC_FRACTION:
            continue
        if best is None or mean > best[2]:
            best = (cid, speaking / 25.0, mean)
    return best


def links_from_sync(rows):
    """rows: [(speaker, cluster_id, synced_windows, synced_seconds)].
    Returns {speaker: cluster_id}. Each cluster goes to at most one speaker
    (the one with the most synced seconds); a speaker links only when one
    cluster dominates its synced windows with enough evidence."""
    totals: dict[str, int] = {}
    for spk, _cid, wins, _secs in rows:
        totals[spk] = totals.get(spk, 0) + int(wins)
    candidates = []
    for spk, cid, wins, secs in rows:
        if int(wins) < LINK_MIN_WINDOWS or float(secs) < LINK_MIN_SECONDS:
            continue
        if int(wins) / max(1, totals[spk]) < LINK_DOMINANCE:
            continue
        candidates.append((float(secs), spk, cid))
    links: dict[str, str] = {}
    taken = set()
    for _secs, spk, cid in sorted(candidates, reverse=True):
        if spk in links or cid in taken:
            continue
        links[spk] = cid
        taken.add(cid)
    return links


def plan_relink(appearances, links, confirmed_speakers=(), confirmed_clusters=()):
    """Identify-only re-link of one asset (pure; same input -> same plan).

    appearances: [{"id", "person_id", "speaker_label", "face_cluster_id", "off_camera"}]
        — the asset's current person_appearances (the people already attached).
    links: {speaker_label: face_cluster_id} from links_from_sync (lip-sync result).
    confirmed_speakers / confirmed_clusters: labels and clusters in an editor's
        confirmed samples for this asset; rows holding them are left as they are.

    Each voice gets the face it was lip-synced to, or none (off-camera
    narration). A face that was tied to a voice without lip-sync agreement is
    no longer tied to it. A face-only row for a face that is now linked to a
    voice is folded into that voice's row. People are never created or
    removed here; rows are only updated or (folded face-only rows) deleted.
    """
    confirmed_speakers, confirmed_clusters = set(confirmed_speakers), set(confirmed_clusters)
    rows_by_label: dict[str, list] = {}
    face_rows = []
    for a in appearances:
        if a.get("speaker_label"):
            rows_by_label.setdefault(a["speaker_label"], []).append(a)
        elif a.get("face_cluster_id"):
            face_rows.append(a)

    out = {"updates": [], "deletes": [], "linked": [], "made_off_camera": [], "detached_faces": [],
           "folded_face_rows": [], "kept_confirmed": [], "conflicts": [], "speakers_without_person": [],
           "ambiguous_speakers": [], "affected_people": set()}

    locked_clusters = set(confirmed_clusters)
    plain: list[tuple[str, dict]] = []
    for label in sorted(rows_by_label):
        rows = rows_by_label[label]
        if len(rows) > 1:
            out["ambiguous_speakers"].append({"speaker_label": label, "people": sorted(r["person_id"] for r in rows)})
            locked_clusters.update(r["face_cluster_id"] for r in rows if r.get("face_cluster_id"))
            continue
        row = rows[0]
        if label in confirmed_speakers or (row.get("face_cluster_id") in confirmed_clusters):
            out["kept_confirmed"].append({"speaker_label": label, "person_id": row["person_id"]})
            if row.get("face_cluster_id"):
                locked_clusters.add(row["face_cluster_id"])
            continue
        plain.append((label, row))

    targets: dict[str, str | None] = {}
    for label, row in plain:
        target = links.get(label)
        if target is not None and target in locked_clusters:
            out["conflicts"].append({"speaker_label": label, "person_id": row["person_id"], "face_cluster_id": target})
            targets[label] = row.get("face_cluster_id")  # left as it is
            continue
        targets[label] = target
    linked_now = {c for c in targets.values() if c}

    for label, row in plain:
        new_cid = targets[label]
        conflict = any(c["speaker_label"] == label for c in out["conflicts"])
        new_off = bool(row.get("off_camera")) if conflict else new_cid is None
        old_cid = row.get("face_cluster_id")
        if (old_cid, bool(row.get("off_camera"))) == (new_cid, new_off):
            continue
        out["updates"].append({"id": row["id"], "face_cluster_id": new_cid, "off_camera": new_off})
        out["affected_people"].add(row["person_id"])
        if new_cid and new_cid != old_cid:
            out["linked"].append({"speaker_label": label, "person_id": row["person_id"], "face_cluster_id": new_cid})
        if new_cid is None and new_off:
            out["made_off_camera"].append({"speaker_label": label, "person_id": row["person_id"]})
        if old_cid and old_cid != new_cid and old_cid not in linked_now:
            out["detached_faces"].append({"face_cluster_id": old_cid, "person_id": row["person_id"],
                                          "speaker_label": label})

    for a in face_rows:
        if a["face_cluster_id"] in linked_now and a["face_cluster_id"] not in locked_clusters:
            out["deletes"].append(a["id"])
            out["folded_face_rows"].append({"face_cluster_id": a["face_cluster_id"], "person_id": a["person_id"]})
            out["affected_people"].add(a["person_id"])

    out["speakers_without_person"] = sorted(set(links) - set(rows_by_label))
    out["affected_people"] = sorted(out["affected_people"])
    return out


# ── undo of an identify-only run ────────────────────────────────────────────
# A clip is "as the run left it" when these fields still match what the run
# wrote. Anything else means someone changed it since, and undo leaves it.
CLIP_KEY = ("person_id", "speaker_label", "face_cluster_id", "off_camera")


def clip_key(row) -> tuple:
    return tuple(bool(row.get(k)) if k == "off_camera" else row.get(k) for k in CLIP_KEY)


def plan_undo(changes, current, people_exist):
    """Undo one asset's changes (pure; newest change first).

    changes: [{"id", "kind", "appearance_id", "before", "after"}] in the order
        the run made them (kinds update / delete / insert; person rows ignored).
    current: {appearance_id: clip dict} — the asset's clips now.
    people_exist: ids of people that still exist.
    Returns {"deletes": [appearance ids], "restores": [(appearance_id, before)],
             "reinserts": [(appearance_id, before)], "results": {change id: {...}}}.
    """
    cur = {k: dict(v) for k, v in current.items()}
    out = {"deletes": [], "restores": [], "reinserts": [], "results": {}}

    def skip(c, reason):
        out["results"][c["id"]] = {"status": "skipped", "reason": reason}

    for c in reversed(list(changes)):
        kind, aid, before, after = c["kind"], c.get("appearance_id"), c.get("before") or {}, c.get("after") or {}
        if kind == "insert":
            row = cur.get(aid)
            if row is None:
                skip(c, "clip already removed")
            elif clip_key(row) != clip_key(after):
                skip(c, "changed since the run")
            else:
                out["deletes"].append(aid)
                cur.pop(aid)
                out["results"][c["id"]] = {"status": "removed"}
        elif kind == "update":
            row = cur.get(aid)
            if row is None:
                skip(c, "clip removed since the run")
            elif clip_key(row) != clip_key(after):
                skip(c, "changed since the run")
            else:
                out["restores"].append((aid, before))
                cur[aid] = {**row, **before}
                out["results"][c["id"]] = {"status": "restored"}
        elif kind == "delete":
            cid = before.get("face_cluster_id")
            if aid in cur:
                skip(c, "clip exists again")
            elif before.get("person_id") not in people_exist:
                skip(c, "person no longer exists (merged or deleted)")
            elif cid and any(r.get("face_cluster_id") == cid for r in cur.values()):
                skip(c, "face is on another clip now")
            else:
                out["reinserts"].append((aid, before))
                cur[aid] = dict(before)
                out["results"][c["id"]] = {"status": "restored"}
    return out
