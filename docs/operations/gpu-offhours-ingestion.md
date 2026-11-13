# Scheduled ingestion on the new GPU server

## Policy

The old ingestion-only server continues its normal operation. The two RTX
workers on the replacement GPU server additionally accept `gpu-ingest`:

- Weekdays before 07:00 and from 20:00 onward.
- All day Saturday and Sunday.
- Continuous from Friday 20:00 through Monday 07:00.
- Time zone: `America/Los_Angeles`, including daylight saving time.

The H100 service is unchanged. Catalog selection stays on Dell; this does not
expand the audited 2026 scope, change oldest-first ordering, increase admission
limits, or create another catalog runner.

## Worker behavior

`ops/scheduled_gpu_app.py` imports the normal application and installs the
consumer admission step in `ops/gpu_offhours.py`. Only the two production RTX
services use that launch module.

Every five seconds, and at worker startup:

1. Check Pacific local time.
2. Check both interactive queues, including Redis priority buckets.
3. Check running and prefetched work on this worker.
4. Add `gpu-ingest` only during off-hours, with no interactive backlog, and when
   the worker is idle. Otherwise cancel consumption of that queue.

The interactive queues are first in the Redis priority consumption order.
Prefetch remains one, with late acknowledgments. Ingestion stage annotations
preserve the dedicated ingestion CPU/GPU queues for downstream stages.

**This is graceful admission control, not preemption.** A task accepted just
before the cutoff can finish after 07:00. An editor arriving during an ingestion
task can wait for that task to finish. Running tasks are never killed, revoked,
or copied into a second queue. Schedule and queue observations can lag by five
seconds. Dependency check failures close ingestion admission.

Each worker starts with only `gpu-interactive,gpu`; no external timer or host
timezone change is required. Reboots and worker reconnects re-evaluate the
current schedule rather than replaying a missed start/stop event.

## Installed configuration and inspection

On the GPU host:

- Policy files: `/etc/obtv-dell-production/offhours/`
- Worker compose configuration: `/etc/obtv-dell-production/compose.json`
- Previous configuration: `compose.json.before-offhours`
- Service: `obtv-production-gpu.service`

Do not print the compose file: it contains service credentials.

```sh
systemctl is-active obtv-production-gpu.service
docker exec obtv-production-rtx0 cat /tmp/obtv-offhours.json
docker exec obtv-production-rtx1 cat /tmp/obtv-offhours.json
docker exec obtv-production-rtx0 celery -A scheduled_gpu_app inspect active_queues
```

Status reasons distinguish business hours, interactive backlog, in-flight work,
an idle off-hours worker, and failed dependency checks. The controller does not
write status for Dell, H100, or old-host workers.

The service runs foreground Compose with `--abort-on-container-exit`. Before
applying future launch changes, check both workers for active/reserved tasks
and use one controlled service restart. Stopping an individual container may
stop both RTX services.

## Verification performed

- Unit tests: weekday boundaries, weekends, UTC conversion, daylight saving
  transitions, busy/interactive gates, queue add/cancel and failure closure.
- Tests passed in the actual production worker image.
- Isolated real Celery worker and Redis: daytime startup, 20:00 admission,
  07:00 drain while a real task ran, successful completion of that task,
  interactive task execution, retained unconsumed ingestion, and weekend
  resumption. Test containers/network were removed afterward.
- Live RTX workers started with the new module and reported business-hours
  admission disabled; inspection showed only interactive queues. Dedicated
  ingestion child-stage routes were checked after loading actual task modules.

The isolated integration fixture is in `ops/tests/offhours_canary_app.py` and
`ops/tests/run_offhours_canary.py`; run it only with an isolated Redis named
`offhours-test-redis`, never by importing it into a production worker.
