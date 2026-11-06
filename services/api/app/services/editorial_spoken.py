"""Deterministic safeguards for transcript-led spoken cuts."""
import math
import re

END = re.compile(r'[.!?][\s"\'”’)]*$')
PROMOTIONAL = re.compile(
    r"paid (?:program|presentation)|sponsor(?:ship)? slate|commercial break|"
    r"(?:opening|program) (?:title card|bumper)|in today.s episode|coming up next|"
    r"(?:call|text)\s+(?:now\b|\+?[\d(]|\w+\s+to\s+\d)|"
    r"\bvisit\b.{0,65}(?:\.org|\.com|website)|"
    r"\b(?:QR\s*code|barcode|Grace Legacy Builders?)\b|"
    r"\bfor your gift\b|\bgift of\s*\$|"
    r"(?:donat|giv)ing.{0,70}(?:support|ministry|gospel)|"
    r"(?:support|advance).{0,50}gospel|"
    r"join us for church every|find us online|church video ad", re.I | re.S,
)


def promo_ranges(cues, scenes):
    """Join nearby promotional evidence into breaks, including testimonial gaps.

    A non-promotional sentence inside a donation/QR-code break is still part
    of the break. Never extend a range across a long stretch of program.
    """
    evidence = sorted(
        (float(item["start_time"]), float(item["end_time"]))
        for item in list(cues) + list(scenes)
        if PROMOTIONAL.search(str(item.get("text") or item.get("description") or ""))
    )
    merged = []
    for start, end in evidence:
        if merged and start - merged[-1][1] <= 20:
            merged[-1][1] = max(end, merged[-1][1])
        else:
            merged.append([start, end])
    return merged


def intersects(start, end, ranges):
    return any(start < stop and end > begin for begin, stop in ranges)


def sentence_units(cues):
    """Group timestamped cues into sentences; never call an interior cue a sentence."""
    units, group = [], []
    valid_start = False
    previous = None
    for cue in cues:
        words = str(cue.get("text") or "").strip()
        if not words:
            continue
        boundary = previous is None or bool(END.search(str(previous.get("text") or "")))
        gap = previous is not None and cue["start_time"] - previous["end_time"] >= 2
        changed = (previous is not None and cue.get("speaker") and previous.get("speaker")
                   and cue["speaker"] != previous["speaker"])
        if not group or gap or changed:
            group = []
            first = words.lstrip('"\'“‘(')[:1]
            valid_start = (boundary or gap or changed) and bool(first and not first.islower())
        group.append(cue)
        if END.search(words):
            if valid_start:
                units.append({
                    "start_time": float(group[0]["start_time"]),
                    "end_time": float(cue["end_time"]),
                    "text": " ".join(str(c["text"]).strip() for c in group),
                })
            group = []
        previous = cue
    return units


def runtime_tolerance(target):
    # Strict upper bound; allow only a sentence-sized shortfall, not a 14s minute.
    return min(3.0, max(1.0, float(target) * .05))


def fit_spoken_cut(clips, target):
    """Fit approved moments at existing sentence ends, never stretch or pad.

    Preserve the model's order and first/last story beats. Interior beats can be
    omitted; locked clips are immutable. The final model pass verifies the fit.
    """
    if not target or sum(c["end_time"] - c["start_time"] for c in clips) <= target:
        return [dict(c) for c in clips]
    scale = 10 if target <= 180 else 1
    capacity = int(target * scale)
    states = {0: ([], 0)}
    for index, clip in enumerate(clips):
        options = []
        if not clip.get("locked") and index not in (0, len(clips) - 1):
            options.append((None, 0, 1))
        full = clip["end_time"] - clip["start_time"]
        boundaries = [(clip["start_time"], clip["end_time"])]
        if not clip.get("locked"):
            if index == len(clips) - 1 and len(clips) > 1:
                # Keep the closing payoff, not just the setup of the last beat.
                boundaries.extend((u["start_time"], clip["end_time"])
                                  for u in clip.get("_sentence_units", []))
            else:
                boundaries.extend((clip["start_time"], u["end_time"])
                                  for u in clip.get("_sentence_units", []))
        for start, end in sorted(set(boundaries)):
            duration = end - start
            if duration >= 2 and clip["start_time"] <= start and end <= clip["end_time"]:
                options.append((dict(clip, start_time=start, end_time=end),
                                math.ceil(duration * scale - 1e-7), int(duration < full)))
        next_states = {}
        for used, (chosen, edits) in states.items():
            for option, length, change in options:
                total = used + length
                if total > capacity:
                    continue
                value = (chosen + ([option] if option else []), edits + change)
                if total not in next_states or value[1] < next_states[total][1]:
                    next_states[total] = value
        states = next_states
    return states[max(states)][0] if states else []


def require_distinct(clips):
    for i, clip in enumerate(clips):
        for previous in clips[:i]:
            if (clip["media_id"] == previous["media_id"]
                    and clip["start_time"] < previous["end_time"]
                    and clip["end_time"] > previous["start_time"]):
                raise ValueError("Selection repeats overlapping source dialogue")
