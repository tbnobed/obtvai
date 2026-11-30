---
name: Phantom running jobs after worker restarts
description: Why deploys leave jobs stuck "running" and how the stale-job reaper must be designed
---

Rebuilding/restarting a Celery worker container mid-task kills the task process; nothing updates the job row, so the UI shows a phantom "running" job forever (0% GPU, idle DB — looks like a hang but is a dead task).

**Why:** status transitions are written only by the task itself; a SIGKILLed prefork child never runs its error handler.

**How to apply:** diagnose with py-spy from a sidecar (`docker run --pid=container:<id> --cap-add SYS_PTRACE python:3.11-slim`, use /proc not ps). A reaper must be multi-signal and conservative: task id absent from celery inspect (active+reserved+scheduled) for 2+ consecutive cycles AND stale heartbeat, skip cycles with no inspect replies — a single missed broadcast reply from one busy worker is normal, and a falsely reaped job can be retried into duplicate execution.

Shared database/broker restarts can also strand a failed task in Celery's
active/unacknowledged state even though its worker container never restarted.
Drain consumers on every connected host before restarting shared services,
not just workers in the same compose group.

**Why:** A remote transcription failed while persisting during a Dell restart,
but its idle child retained a stale active reservation and blocked further
off-hours admission. Inspect presence alone did not prove computation continued.

**How to apply:** Distinguish a task-level exception from a consumer reconnect.
Correlate the result backend, task traceback, process activity and database
heartbeat before recovery. Release the old reservation and confirm it is absent
from broker unacknowledged records before publishing a replacement; never retry
based only on an old heartbeat.

App-only deploys must not restart the whole production stack.

**Why:** On 2026-11-25, three frontend/API deploys used a full stop/start of the production service, which also restarted Postgres and Redis. Remote ingestion consumers lost their connections mid-task. A florence job failed while writing its result, and a scene_detect reservation was stranded. Workers still listed both as active, so the reaper never failed them. The catalog's max_inflight of 2 stayed full, and ingestion stalled for about 9 hours.

**How to apply:** Recreate only the changed services (api/frontend/worker) and leave the database and broker running. After any shared restart, compare running jobs against the result backend: FAILURE or idle-child STARTED means a phantom. Release the stale unacked entry, then requeue the job on the ingest path (not interactive).

The API reaper now handles ghosts as well: a task still listed by inspect is failed when the result backend shows a terminal state, or when the task started before the latest Postgres/Redis restart, has not written since, and that restart was 6+ hours ago. In both cases the verdict must repeat over 2 cycles. Reaped tasks also have their broker unacked entry released, which stops a duplicate redelivery after the 24h visibility timeout.

**Why:** some stages, such as scene_detect, write no heartbeat until they finish, so a heartbeat-only rule would kill live long runs. The 6h wait after a restart is longer than their silent runs.

**Drain deadlock (2026-11-30):** the old-host ingest-cpu reported a detect_scenes task as active for 6 days, although its DB job had already succeeded elsewhere. Killing the hung child did not clear it, because the parent kept listing it as active. A graceful "wait until idle" deploy therefore never finishes. Before draining, compare active tasks with their DB job status and process liveness, and treat confirmed ghosts as idle.
