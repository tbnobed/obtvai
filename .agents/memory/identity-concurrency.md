---
name: Person identity concurrency
description: Locking and dedupe rules for the people/identify/insights subsystem
---

**Rule:** Any mutation of Person/PersonAppearance rows (API merge, worker identify) must hold the same Postgres advisory lock — `hashtext('obtv_identify')` — API side uses `pg_advisory_xact_lock` and re-reads rows after acquiring it.
**Why:** The identify worker operates on an in-memory snapshot of all people; an unlocked merge interleaving with it recreates duplicates or writes stale assignments (architect-flagged race).
**How to apply:** New endpoints or tasks touching person identity take the lock first, then re-fetch. Merge must *blend* (average + renormalize) embeddings, not copy-if-missing, or the next identify run re-splits the merged person.

**Rule:** Singleton job types (e.g. library-wide insights) are deduped by a partial unique index on `processing_jobs (job_type) WHERE status IN ('pending','running')`, with the API catching IntegrityError and returning the existing job.
**Why:** Check-then-insert dedupe in the endpoint is racy under concurrent requests.

**Rule:** Identify matching against the whole people table must stay vectorized (one matrix product per query), never a per-person Python `_cosine` loop.
**Why:** With ~30k people the per-person loop took ~3+ minutes of Dell CPU per clip while holding the global identify lock, serializing the whole LLM queue (2026-11-30). The worker-llm container runs on the Dell, which has no GPU; only the LLM calls go to the H100.
**How to apply:** Any new scoring over all people goes through the in-memory similarity index and keeps it updated when people are created or their prints are blended.
