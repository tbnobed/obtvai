"""Decide which "running" processing jobs are phantoms and must be failed.

Two kinds of phantom exist:

* Lost: the task id is absent from every worker's active/reserved/scheduled
  list (container rebuilt or killed mid-task).
* Ghost: a worker still lists the task as active, but it is not executing.
  This happens when Postgres/Redis restart under a running task: the task
  fails (or finishes) while it cannot write the job row or acknowledge the
  broker message, and the idle worker child keeps reporting it as active.
  Inspect presence alone therefore does not prove the work is alive.

Ghosts are recognised by either signal:

* the result backend already records a terminal state for the task, or
* the task started before the most recent Postgres/Redis restart, has not
  written a heartbeat since that restart, and the restart was long enough
  ago that a live task would have finished or written by now.

Every decision also requires a stale heartbeat (filtered in SQL) and the
same verdict on two consecutive cycles, because a false reap retries the
job into duplicate execution.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

TERMINAL_STATES = frozenset({"SUCCESS", "FAILURE", "REVOKED"})
# Some stages (scene detection on long programmes) write nothing until they
# finish, so the post-restart wait must exceed their longest silent run.
GHOST_AFTER_RESTART = timedelta(hours=6)
REQUIRED_CYCLES = 2

LOST_MESSAGE = "Worker restarted while this job was running — re-run it"
ENDED_MESSAGE = "Worker ended this job ({state}) but could not record the result — re-run it"
STRANDED_MESSAGE = "Job stopped during a database/queue service restart — re-run it"


def classify(task_id: str, started_at: datetime | None, heartbeat_at: datetime | None,
             live_ids: set[str], backend_state: str | None,
             restart_at: datetime | None, now: datetime) -> str | None:
    """Return the error message to record if this job is a phantom, else None."""
    if task_id not in live_ids:
        return LOST_MESSAGE
    if backend_state in TERMINAL_STATES:
        return ENDED_MESSAGE.format(state=backend_state.lower())
    if restart_at is None or started_at is None:
        return None
    last_write = heartbeat_at or started_at
    if started_at < restart_at and last_write < restart_at and now - restart_at >= GHOST_AFTER_RESTART:
        return STRANDED_MESSAGE
    return None


class PhantomTracker:
    """Requires the same phantom verdict on consecutive cycles before reaping."""

    def __init__(self, required: int = REQUIRED_CYCLES):
        self.required = required
        self.counts: dict[tuple[str, str], int] = {}

    def observe(self, verdicts: dict[tuple[str, str], str | None]) -> dict[tuple[str, str], str]:
        due = {}
        for key, message in verdicts.items():
            if message is None:
                self.counts.pop(key, None)
                continue
            self.counts[key] = self.counts.get(key, 0) + 1
            if self.counts[key] >= self.required:
                due[key] = message
                del self.counts[key]
        for key in list(self.counts):
            if key not in verdicts:
                del self.counts[key]
        return due


def backend_states(celery_app, task_ids) -> dict[str, str | None]:
    states = {}
    for tid in task_ids:
        try:
            states[tid] = celery_app.AsyncResult(tid).state
        except Exception:
            states[tid] = None
    return states


def broker_started_at(redis_client, now: datetime) -> datetime:
    uptime = int(redis_client.info("server")["uptime_in_seconds"])
    return now - timedelta(seconds=uptime)


def release_unacked(redis_client, task_ids) -> int:
    """Drop broker redelivery records for reaped tasks.

    Without this, Redis re-delivers the stranded message when its visibility
    timeout expires, running the stage again after the retry already did.
    """
    wanted = set(task_ids)
    if not wanted:
        return 0
    released = 0
    for tag, raw in redis_client.hscan_iter("unacked"):
        try:
            tid = json.loads(raw)[0]["headers"]["id"]
        except Exception:
            continue
        if tid in wanted:
            redis_client.hdel("unacked", tag)
            redis_client.zrem("unacked_index", tag)
            released += 1
    return released
