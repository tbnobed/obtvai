"""Pure helpers for Instagram trend monitoring (no I/O, no third-party deps).

Kept separate from tasks/ig_trends.py so handle parsing and momentum maths
can be unit-tested without Celery, the database, or network access.

Momentum is measured strictly from successive engagement snapshots of the
same post. Lifetime totals are only used to estimate an account's normal
pace (the baseline), never to call a post "rising".
"""
from __future__ import annotations

import re
from datetime import datetime
from statistics import median
from urllib.parse import urlparse

# Instagram usernames: letters, digits, period, underscore; max 30 chars;
# cannot start or end with a period.
_USERNAME_RE = re.compile(r"^(?!\.)[a-z0-9._]{1,30}(?<!\.)$")
_MENTION_RE = re.compile(r"(?<![\w@.])@([A-Za-z0-9._]{1,30})")
_TITLE_HANDLE_RE = re.compile(r"\(@([A-Za-z0-9._]{1,30})\)")
_HASHTAG_RE = re.compile(r"#\w+")

# First path components on instagram.com that are not profiles.
RESERVED_PATHS = frozenset({
    "p", "reel", "reels", "tv", "explore", "stories", "accounts", "about",
    "legal", "directory", "developer", "web", "direct", "challenge", "emails",
    "session", "privacy", "terms", "tags", "locations", "help", "press",
    "api", "static", "invites", "ar", "topics", "lite", "download", "share",
    "s", "instagram", "creators", "blog", "oauth", "graphql", "your_activity",
})

# Momentum tuning.
MIN_WINDOW_HOURS = 1.5         # snapshots closer than this are too noisy
MAX_WINDOW_HOURS = 30.0        # older comparisons no longer describe "now"
RISING_RATIO = 1.5             # recent pace vs the account's normal pace
COOLING_RATIO = 0.5
MIN_RISING_VELOCITY = 3.0      # likes+comments per hour; ignores tiny numbers
MIN_RISING_VIEW_VELOCITY = 1000.0  # views per hour; the metric production uses
BASELINE_MIN_AGE_HOURS = 24.0  # posts younger than this skew the baseline


def normalize_username(value: str | None) -> str | None:
    if not value:
        return None
    name = value.strip().lstrip("@").rstrip("/").lower()
    if not _USERNAME_RE.match(name) or name in RESERVED_PATHS:
        return None
    if name.isdigit():
        return None
    return name


def handles_from_search_result(url: str | None, title: str | None = None,
                               content: str | None = None) -> set[str]:
    """Usernames that a web search result unambiguously points at.

    Only profile URLs (instagram.com/<user>) and Instagram's own title format
    "Name (@user) • Instagram photos and videos" count. Post/Reel URLs do not
    carry the owner, so they are ignored rather than guessed.
    """
    found: set[str] = set()
    if url:
        try:
            parsed = urlparse(url)
        except ValueError:
            parsed = None
        host = (parsed.netloc if parsed else "").lower()
        if host.endswith("instagram.com"):
            parts = [p for p in (parsed.path or "").split("/") if p]
            if parts:
                name = normalize_username(parts[0])
                if name:
                    found.add(name)
            for match in _TITLE_HANDLE_RE.finditer(title or ""):
                name = normalize_username(match.group(1))
                if name:
                    found.add(name)
    return found


def caption_mentions(caption: str | None) -> set[str]:
    out: set[str] = set()
    for match in _MENTION_RE.finditer(caption or ""):
        name = normalize_username(match.group(1))
        if name:
            out.add(name)
    return out


def clean_caption(caption: str | None, limit: int = 600) -> str:
    """Caption text for semantic matching: hashtags/mentions removed."""
    text = _HASHTAG_RE.sub(" ", caption or "")
    text = _MENTION_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def build_match_query(
    theme: str | None,
    caption: str | None,
    transcript: str | None = None,
) -> str:
    """Build semantic search query for episode transcript matching.

    Prioritizes the extracted theme and spoken video transcript (when available)
    alongside cleaned caption text so Reels with sparse captions still match.
    """
    parts: list[str] = []
    if theme and theme.strip():
        parts.append(theme.strip())
    if transcript and transcript.strip():
        parts.append(re.sub(r"\s+", " ", transcript).strip()[:600])
    cap = clean_caption(caption, 300 if (transcript and transcript.strip()) else 400)
    if cap:
        parts.append(cap)
    return ". ".join(parts).strip()


def engagement(likes, comments) -> int | None:
    if likes is None and comments is None:
        return None
    return int(likes or 0) + int(comments or 0)


def _hours(a: datetime, b: datetime) -> float:
    return (a - b).total_seconds() / 3600.0


def account_baseline(posts: list[tuple[datetime | None, int | None]], now: datetime) -> float | None:
    """Median engagement per hour of an account's settled posts.

    posts: (posted_at, engagement). Young posts are excluded because their
    per-hour average is inflated by the early burst every post gets.
    """
    rates = []
    for posted_at, eng in posts:
        if posted_at is None or eng is None:
            continue
        age = _hours(now, posted_at)
        if age >= BASELINE_MIN_AGE_HOURS:
            rates.append(eng / age)
    if len(rates) < 3:
        return None
    return float(median(rates))


def _window_velocity(snaps: list[tuple[datetime, int]], end_index: int):
    """Velocity ending at snaps[end_index] against the most recent snapshot
    at least MIN_WINDOW_HOURS (and at most MAX_WINDOW_HOURS) earlier."""
    end_t, end_e = snaps[end_index]
    for j in range(end_index - 1, -1, -1):
        t, e = snaps[j]
        span = _hours(end_t, t)
        if span < MIN_WINDOW_HOURS:
            continue
        if span > MAX_WINDOW_HOURS:
            return None, None
        return max(0.0, (end_e - e) / span), j
    return None, None


def measure_momentum(snapshots: list[tuple[datetime, int | None]], baseline: float | None,
                     min_velocity: float = MIN_RISING_VELOCITY) -> dict:
    """Classify a post from its own snapshots.

    Returns {state, velocity, momentum, accelerating}. state is one of
    measuring | rising | steady | cooling. "measuring" means there is not yet
    a long enough interval between two observations to say anything.
    """
    snaps = sorted((t, int(e)) for t, e in snapshots if t is not None and e is not None)
    result = {"state": "measuring", "velocity": None, "momentum": None, "accelerating": None}
    if len(snaps) < 2:
        return result
    velocity, start_index = _window_velocity(snaps, len(snaps) - 1)
    if velocity is None:
        return result
    previous = None
    if start_index is not None and start_index > 0:
        previous, _ = _window_velocity(snaps, start_index)
    accelerating = None if previous is None else velocity > previous * 1.1 and velocity > 0
    ratio = velocity / max(baseline, 1.0) if baseline is not None else None

    if ratio is not None:
        if velocity >= min_velocity and ratio >= RISING_RATIO:
            state = "rising"
        elif ratio < COOLING_RATIO:
            state = "cooling"
        else:
            state = "steady"
    else:
        # No settled history for this account: only acceleration between two
        # measured windows can show the post is picking up.
        if velocity >= min_velocity and accelerating:
            state = "rising"
        elif previous is not None and velocity < previous * COOLING_RATIO:
            state = "cooling"
        else:
            state = "steady"
    result.update(state=state, velocity=round(velocity, 3),
                  momentum=None if ratio is None else round(ratio, 3),
                  accelerating=accelerating)
    return result


def broadcast_status(original_air: datetime | None, last_air: datetime | None,
                     confirmed_not_aired: bool | None, now: datetime) -> str:
    if (original_air and original_air <= now) or (last_air and last_air <= now):
        return "aired"
    if original_air and original_air > now:
        return "scheduled"
    if confirmed_not_aired:
        return "not_aired"
    return "unknown"


def best_hits_per_asset(hits: list[dict], allowed: set[str], min_score: float, limit: int) -> list[dict]:
    """Keep the strongest transcript hit per allowed asset, best first."""
    best: dict[str, dict] = {}
    for hit in hits:
        media_id = hit.get("media_id")
        score = hit.get("score")
        if media_id not in allowed or score is None or score < min_score:
            continue
        if media_id not in best or score > best[media_id]["score"]:
            best[media_id] = hit
    return sorted(best.values(), key=lambda h: -h["score"])[:limit]


def graph_usage_percent(headers) -> float | None:
    """Highest usage percentage Meta reports in X-App-Usage /
    X-Business-Use-Case-Usage (call count, CPU time, total time).
    Meta throttles at 100 on any of them. None when no header is present."""
    import json

    values: list[float] = []

    def take(d):
        if isinstance(d, dict):
            for k in ("call_count", "total_cputime", "total_time"):
                v = d.get(k)
                if isinstance(v, (int, float)):
                    values.append(float(v))

    raw_app = headers.get("x-app-usage")
    if raw_app:
        try:
            take(json.loads(raw_app))
        except ValueError:
            pass
    raw_buc = headers.get("x-business-use-case-usage")
    if raw_buc:
        try:
            buc = json.loads(raw_buc)
        except ValueError:
            buc = None
        if isinstance(buc, dict):
            for entries in buc.values():
                for e in entries if isinstance(entries, list) else [entries]:
                    take(e)
    return max(values) if values else None


# ── Content screening verdicts ───────────────────────────────────────────────
# The model returns a score plus explicit yes/no answers. The yes/no answers
# are hard gates: a high score never overrides "no faith evidence beyond a
# name" or "not family-friendly" (user rule, 2026-11-29: comedians whose name
# is Christian, with crude non-faith content, were being tracked).
REJECTED_SCORE_CAP = 30.0


def _flag(value) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "yes"):
        return True
    if isinstance(value, str) and value.strip().lower() in ("false", "no"):
        return False
    return None


def _score(value) -> float:
    return max(0.0, min(100.0, float(value)))


def account_verdict(data: dict) -> tuple[float, str]:
    """Score + reason for an account. Missing yes/no answers count as "no"."""
    score = _score(data.get("relevance"))
    reason = str(data.get("reason") or "").strip()
    gates = []
    if _flag(data.get("faith_content")) is not True:
        gates.append("no faith content beyond the name")
    if _flag(data.get("family_friendly")) is not True:
        gates.append("not family-friendly")
    if gates:
        score = min(score, REJECTED_SCORE_CAP)
        reason = f"Rejected: {', '.join(gates)}. {reason}".strip()
    return score, reason[:500]


def post_verdict(item: dict) -> tuple[float, str]:
    score = _score(item.get("relevance"))
    reason = str(item.get("reason") or "").strip()
    # Post check is fail-open and explicit-only: the account gate above is the
    # strict one, and the model over-applies a broad "family-friendly" test.
    if _flag(item.get("vulgar")) is True:
        score = 0.0
        reason = f"Vulgar or explicit. {reason}".strip()
    return score, reason[:500]
