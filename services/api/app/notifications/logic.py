"""Pure rules for down alerts and report scheduling (no I/O; unit-tested)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

LOCAL_TZ = ZoneInfo("America/Los_Angeles")
# Consecutive failed checks (one per minute) before a "down" email. Absorbs
# restarts and deploys, which recreate a container in well under 3 minutes.
FAIL_THRESHOLD = 3
MAX_RECIPIENTS = 25
_EMAIL_RE = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[A-Za-z]{2,}$")


@dataclass
class CheckState:
    status: str = "unknown"  # up | down | unknown
    fails: int = 0
    down_since: datetime | None = None
    last_ok_at: datetime | None = None
    detail: str | None = None


@dataclass
class Transition:
    kind: str  # down | up
    detail: str | None
    down_since: datetime | None = None


def observe(state: CheckState, ok: bool, detail: str | None, now: datetime) -> Transition | None:
    """Apply one check result. Returns a transition only when an email is due."""
    state.detail = detail
    if ok:
        state.fails = 0
        state.last_ok_at = now
        if state.status == "down":
            since = state.down_since
            state.status, state.down_since = "up", None
            return Transition("up", detail, since)
        state.status = "up"
        return None
    state.fails += 1
    if state.status != "down" and state.fails >= FAIL_THRESHOLD:
        state.status = "down"
        state.down_since = state.last_ok_at or now
        return Transition("down", detail, state.down_since)
    return None


def report_slot(now_utc: datetime, hour: int) -> str | None:
    """Local-date slot once the configured Pacific hour has passed today."""
    local = now_utc.replace(tzinfo=ZoneInfo("UTC")).astimezone(LOCAL_TZ)
    return local.date().isoformat() if local.hour >= hour else None


def clean_emails(values: list[str]) -> list[str]:
    """Trim, lowercase, dedupe; raise ValueError naming the first bad address."""
    out: list[str] = []
    for raw in values:
        for part in re.split(r"[\s,;]+", raw or ""):
            email = part.strip().lower()
            if not email:
                continue
            if not _EMAIL_RE.match(email) or len(email) > 254:
                raise ValueError(f"Not a valid email address: {part.strip()}")
            if email not in out:
                out.append(email)
    if len(out) > MAX_RECIPIENTS:
        raise ValueError(f"At most {MAX_RECIPIENTS} addresses per list")
    return out


def duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 90:
        return f"{seconds}s"
    minutes = seconds // 60
    if minutes < 90:
        return f"{minutes} min"
    hours, minutes = divmod(minutes, 60)
    if hours < 48:
        return f"{hours} h {minutes} min"
    return f"{hours // 24} days {hours % 24} h"


WORKER_LABELS = {
    "celery": "Dell CPU worker and scheduler",
    "worker-llm": "LLM worker (Dell)",
    "ingest-cpu": "Ingestion server CPU worker",
    "ingest-gpu0": "Ingestion server GPU 0",
    "ingest-gpu1": "Ingestion server GPU 1",
    "production-rtx0": "GPU server RTX 0 worker",
    "production-rtx1": "GPU server RTX 1 worker",
}


def worker_label(prefix: str) -> str:
    return WORKER_LABELS.get(prefix, f"Worker {prefix}")


def worker_prefix(node: str) -> str:
    return node.split("@", 1)[0]
