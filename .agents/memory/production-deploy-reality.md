---
name: Production deploy reality
description: How production is actually deployed vs the repo's `git pull && docker compose up` command
---
Production does not run from a git checkout. Dell (/srv/obtv-data/production/compose.json), GPU server
(/etc/obtv-dell-production/compose.json) and old host (/etc/obtv-main-ingest/compose.json) run prebuilt/overlay
images. The only checkout, on the old host, is the retired pre-migration "obtv-ai" stack; renamed 2026-12-01 to
~/obtv-ai-retired with every compose file suffixed .retired (user-approved; never delete it).
As of Dec 1 2026 most worker/API files in production are OLDER committed versions than HEAD (repo is ahead);
production-only content: old-host ingestion_only_app.py (now in ops/), an older rtx translate.py prompt.
**Why:** the user asked to confirm deploys don't revert production; the stock deploy command can't target it.
**How to apply:** diff live containers vs HEAD (git hash-object + --find-object) before claiming parity.

Proposed release process (repo tag -> registry images -> per-machine deploy) is in docs/production-release-plan.md; User decisions 2026-12-02: R1 parity, R2 D,E,H-N, R3 F+G, R4 A after R580 check; B,C after Meta budget; registry on Dell; failed service rolls back and deploy stops.
