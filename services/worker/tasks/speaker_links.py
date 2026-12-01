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
