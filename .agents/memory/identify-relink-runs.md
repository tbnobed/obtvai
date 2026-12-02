---
name: Identify-only re-link runs
description: Rules for the lip-sync re-link run on existing people, and Curator import status meaning
---
- Re-link uses only people already on the asset; never creates/deletes/renames/unnames/merges/blends. Must stay idempotent.
- Editor-confirmed samples (anchor_samples for that asset) win over lip-sync; conflicts are reported, not applied.
- A face detached from a voice is NOT re-attached to anyone (user wording: "no longer tied to that voice"). Revisit only if the user asks.
- Assets without an active_speaker_runs row are skipped, not changed.
- The user runs these runs themselves (Allen Jackson's assets first, review, then the whole library). Never start one.
**Why:** user requirements, Dec 2 2026.

Curator inbox import status follows its ingest job (completed / failed / queued), synced by an API loop.
"failed" rows from path/publish errors are distinct: only rows whose last_error starts with "Ingest job failed" are owned by the sync.
**Why:** catalog repair code treats failed+pending-job rows as re-dispatchable; the sync must not hide them.
