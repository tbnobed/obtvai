"""Literal-first archive search policy; semantic scores are not probabilities."""
import re

MIN_RELATED_SCORE = 0.60
DIRECT_TYPES = {"filename", "person", "transcript", "metadata"}


def word_pattern(query):
    # PostgreSQL word boundaries prevent Obed matching "obedience".
    return r"\m" + re.escape(query.strip()) + r"\M"


def has_literal(text, query):
    return bool(re.search(r"(?<!\w)" + re.escape(query.strip()) + r"(?!\w)",
                          text or "", re.IGNORECASE))


def allows_related(query):
    # Short names/keywords are lookups, not requests for arbitrary neighbors.
    return len(re.findall(r"\w+", query)) >= 3


def related_is_useful(score, snippet):
    return score >= MIN_RELATED_SCORE and len(re.findall(r"\w+", snippet or "")) >= 3
