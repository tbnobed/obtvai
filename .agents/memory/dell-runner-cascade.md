---
name: Dell production runner cascade
description: Why single-service restarts on Dell used to stop the whole stack, and the runner mode that prevents it
---

Dell's obtv-production.service originally ran an attached `docker compose up --abort-on-container-exit`. Recreating (`up -d --no-deps svc`) or `docker restart`-ing any one container made compose stop every service, including Postgres and Redis. Verified on 2026-11-25 with a scratch compose project.

On 2026-11-25 the runner was switched, without restarting any container, to attached `up --no-color --no-recreate` (start script also uses `up -d --no-recreate` for data services), and every service now has restart unless-stopped.

**Why:** a full-stack restart strands ingestion tasks on remote hosts (phantom running jobs, catalog admission blocked).

**How to apply:** deploy one service with an overlay image + `docker compose -f compose.json up -d --no-deps --no-build <svc>`, then confirm other containers' StartedAt are unchanged. Never `systemctl stop/start` for app-only deploys. Because the runner uses --no-recreate, compose.json edits apply only to services explicitly recreated. Before trusting it on another host, check that host's runner flags first. To swap a running attached runner: temporarily blank ExecStop via drop-in, daemon-reload, SIGKILL the compose plugin child (not the CLI parent, or SIGTERM cascades), then remove the drop-in.

The GPU server's obtv-production-gpu.service had the same `--abort-on-container-exit` runner. On 2026-11-30 a restart of rtx0/rtx1/h100 left rtx0 receiving SIGTERM the moment it started; it was force-killed 30 min later (Exited 137) and missed the evening ingest window. The runner was swapped to `up --no-color --no-recreate` that evening with the same drop-in procedure; no container restarted.

Overlay builds: BuildKit cannot `FROM` a bare image ID (old-host ingest containers run by sha256 ID). Tag the running image first and build FROM the tag. Celery drains must ignore ghost "active" entries (time_start days old), or they wait forever.
