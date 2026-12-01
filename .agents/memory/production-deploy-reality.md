---
name: Production deploy reality
description: How production is actually deployed vs the repo's `git pull && docker compose up` command
---
Production does not run from a git checkout. Dell (/srv/obtv-data/production/compose.json), GPU server
(/etc/obtv-dell-production/compose.json) and old host (/etc/obtv-main-ingest/compose.json) run prebuilt/overlay
images. The only checkout (/home/<user>/obtv-ai on the old host) is the retired pre-migration "obtv-ai" stack,
behind origin with local edits; `docker compose up` there would start that stale stack (old DB/redis).
As of Dec 1 2026 most worker/API files in production are OLDER committed versions than HEAD (repo is ahead);
production-only content: old-host ingestion_only_app.py (now in ops/), an older rtx translate.py prompt.
**Why:** the user asked to confirm deploys don't revert production; the stock deploy command can't target it.
**How to apply:** diff live containers vs HEAD (git hash-object + --find-object) before claiming parity.
