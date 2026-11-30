---
name: New GPU server overnight ingestion policy
description: User-approved Pacific schedule and graceful handoff between bulk ingestion and editor work.
---

The user approved the new GPU server helping ingest Monday–Friday from 8 PM to
7 AM Pacific and 24 hours on weekends, with a graceful 7 AM drain.
Use America/Los_Angeles so the schedule follows daylight saving time.
The two RTX GPUs participate; keep the H100 reserved for inference.
The old ingestion-only server continues its regular around-the-clock role.

**Why:** The user wants spare overnight capacity used without competing with
editors during the workday, and explicitly approved the proposed graceful drain.

**How to apply:** Stop accepting new bulk tasks during business hours or when
interactive work is waiting. Do not kill in-flight tasks to enforce the cutoff;
explain that an accepted task can extend beyond 7 AM or delay a late editor.
Preserve existing 2026 original-air-date scope and ordering. This overnight role
is an explicit exception to treating the new RTX server as interactive-only.

Off-hours admission must cover every queue carrying bulk GPU analysis, not just
the dedicated ingestion queue. Shared interactive queues must not become a
bypass for automatic ingestion stages.

**Why:** Production verification found automatic diarization and caption work
running during business hours through the always-consumed interactive queue
even while the dedicated ingestion queue was disabled. Both API retries and
CPU workers publishing follow-up stages can introduce this bypass.

**How to apply:** Distinguish automatic ingestion from editor-requested work
when routing all downstream GPU stages. Verify actual task execution before
and after the schedule boundary, not only the admission status.

**Daytime priority override:** Redis key `obtv:gpu_offhours:priority_until` (epoch seconds; set EXAT to expire) lets the RTX admission step accept gpu-ingest during business hours while keeping the interactive-waiting and in-flight gates. Use only on explicit user request for specific priority clips, and delete it when they finish.
**Why:** On 2026-11-30 the user asked for all ingest workers to rush specific clips; restart-free toggling avoids touching the schedule code again.
