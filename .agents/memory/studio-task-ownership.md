---
name: Studio task ownership across API restarts
description: Why persisted running states require live ownership checks and draft-safe interruption recovery.
---

Do not treat a persisted Studio “running” message as proof of live work.
Use cross-process ownership to distinguish slow reviews from interrupted ones,
and reconcile interrupted messages without restarting them automatically.

**Why:** A long-form review remained “working” and blocked new requests after
an API deployment terminated its process-local task. The database status
survived the process; the task did not.

**How to apply:** Before deployment, distinguish genuinely active reviews from
old status rows. Keep an ownership connection separate from ordinary API
database capacity so long reviews cannot exhaust the request pool. Interruption
and timeout recovery must leave existing cut revisions intact and prevent
late results from saving after the turn was invalidated. A processing deadline
is a failure boundary, not evidence that all selected sources were reviewed.
