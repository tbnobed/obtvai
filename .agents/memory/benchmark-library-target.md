---
name: Benchmark library target
description: User-selected ingestion stopping point and purpose.
---

The original benchmark stop was 10,000 total ready library assets, across
media types, not automatic-catalog completions or videos. The user subsequently
authorized the secondary system to continue the audited missing 2026 videos,
oldest to newest by original air date, beyond that benchmark stop.

**Why:** The user explicitly selected total ready assets for a benchmark dataset
to decide whether a larger CPU server is necessary.

**How to apply:** The authorization is a bounded 2026-video catch-up, not permission
to resume unrestricted archive ingestion. Keep the audited ID scope explicit,
retain eligibility and infrastructure guards, and queue chronologically.
Parallel jobs may finish out of order. The user subsequently requested both
secondary GPUs participate in ingestion. Retain interactive queue access on
the 4500, but it now shares capacity with ingestion rather than being reserved.
The user also explicitly requested the primary server participate in ingestion.
