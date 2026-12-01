"""Shared people-identity rules (names, evidence, holds).

Intentionally duplicated byte-for-byte in services/api/app/identity_rules.py
(separate Docker build contexts) — keep both copies identical.
"""
import re

# Person lifecycle. Only "active" people are created, blended and listed by
# default. "held" people stopped absorbing face-only clips pending review;
# "archived" (low evidence) and "rejected" ("Not a person") keep their prints
# so identification re-attaches matching clusters to them instead of
# regenerating a new person.
STATUS_ACTIVE = "active"
STATUS_HELD = "held"
STATUS_ARCHIVED = "archived"
STATUS_REJECTED = "rejected"
STATUSES = (STATUS_ACTIVE, STATUS_HELD, STATUS_ARCHIVED, STATUS_REJECTED)
BLOCKING_STATUSES = (STATUS_ARCHIVED, STATUS_REJECTED)

# Machine labels and placeholders are never accepted as a person's name.
_MACHINE_LABEL = re.compile(
    r"^\s*(?:"
    r"person\s*#?\s*\d*|"
    r"speaker(?:[\s_-]*[a-z]?\d+|[\s_-]*[a-z])?|"
    r"spk[\s_-]*\d+|"
    r"vo\s*\d*|voice[\s_-]*over|narrator|announcer|"
    r"unknown.*|unidentified.*|unnamed.*|anonymous|"
    r"n/?a|none|null|nobody|someone|host|guest|interviewer|interviewee|"
    r"man|woman|male|female|child|boy|girl"
    r")\s*$",
    re.IGNORECASE,
)


def is_machine_label(name: str | None) -> bool:
    """True when `name` is a placeholder rather than a real person's name."""
    if name is None:
        return True
    s = str(name).strip()
    if len(s) < 2 or len(s) > 60:
        return True
    if not any(ch.isalpha() for ch in s):
        return True
    return bool(_MACHINE_LABEL.match(s))


def normalize_name(name: str | None) -> str:
    """Case/punctuation-insensitive key for comparing names."""
    return re.sub(r"[^a-z0-9]+", " ", str(name or "").lower()).strip()


# Evidence / cluster quality. Speaking is strong evidence; on-screen time
# counts a quarter (face-only clips are where the junk lives); faces whose
# print sits close to the library's average face (blurry, tiny, side-on
# glimpses) are discounted to zero.
SCREEN_WEIGHT = 0.25
GENERIC_FACE_START = 0.25   # library p95 for real people is ~0.21
GENERIC_FACE_FULL = 0.45    # Person 337 (a blurry hub) scored 0.53
LOW_EVIDENCE_SCORE = 60.0   # below ≈ one minute of speaking-equivalent evidence


def genericness_discount(genericness: float | None) -> float:
    if genericness is None:
        return 1.0
    g = float(genericness)
    if g <= GENERIC_FACE_START:
        return 1.0
    if g >= GENERIC_FACE_FULL:
        return 0.0
    return 1.0 - (g - GENERIC_FACE_START) / (GENERIC_FACE_FULL - GENERIC_FACE_START)


def quality_score(speaking_seconds: float | None, on_screen_seconds: float | None,
                  genericness: float | None) -> float:
    evidence = float(speaking_seconds or 0.0) + SCREEN_WEIGHT * float(on_screen_seconds or 0.0)
    return round(evidence * genericness_discount(genericness), 1)


def is_low_evidence(score: float | None) -> bool:
    return score is not None and float(score) < LOW_EVIDENCE_SCORE


# Runaway-cluster hold: an unnamed, unanchored person that collects many
# face-only clips in a short window is held for review instead of growing.
HOLD_WINDOW_HOURS = 24
HOLD_FACE_ONLY_IN_WINDOW = 20
HOLD_FACE_ONLY_SHARE = 0.8


def should_hold(face_only_in_window: int, face_only_total: int, total: int) -> bool:
    if face_only_in_window < HOLD_FACE_ONLY_IN_WINDOW or total <= 0:
        return False
    return face_only_total / total >= HOLD_FACE_ONLY_SHARE


# Anchors win a match over a non-anchor when within this similarity margin.
ANCHOR_PREFERENCE_MARGIN = 0.05
