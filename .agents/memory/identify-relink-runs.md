---
name: Identify-only re-link runs
description: Rules for the lip-sync re-link run on existing people, and Curator import status meaning
---
- Re-link uses only people already on the asset; never creates/deletes/renames/unnames/merges/blends. Must stay idempotent.
- Editor-confirmed samples (anchor_samples for that asset) win over lip-sync; conflicts are reported, not applied.
- A face detached from a voice is NOT re-attached by the base pass. The optional second pass (off by default) handles leftovers:
  synced face's print decides; voice alone never attaches; face match + voice sim < 0.2 → new unnamed Person N (reported);
  never blends anyone's print; Person N print comes from its own clips; no transcript names.
- Every run saves its clip changes; Undo restores only clips still as the run left them, and deletes a second-pass Person N
  only if untouched (fields unchanged, no other clips/samples/pair answers). User wording: "keep any that were touched".
- Normal identify (reprocess/re-ingest) wipes and rebuilds an asset's clips; user wants it to keep confirmed clips, hand-set,
  removed and rejected names, and not blend into confirmed prints. Design proposed, NOT built until user approves.
- Assets without an active_speaker_runs row are skipped, not changed.
- The user runs these runs themselves (Allen Jackson's assets first, review, then the whole library). Never start one.
**Why:** user requirements, Dec 2 2026.

Curator inbox import status follows its ingest job (completed / failed / queued), synced by an API loop.
"failed" rows from path/publish errors are distinct: only rows whose last_error starts with "Ingest job failed" are owned by the sync.
**Why:** catalog repair code treats failed+pending-job rows as re-dispatchable; the sync must not hide them.
