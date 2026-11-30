---
name: New GPU server overnight ingestion policy
description: User-approved Pacific schedule and graceful handoff between bulk ingestion and editor work.
---

Current schedule (user decision, 2026-11-30, supersedes 8 PM–7 AM): GPU-server
workers are for editors only Mon–Fri 5 AM–5 PM Pacific; all other times they ingest
too, with a graceful drain at 5 AM. All three GPU-server GPUs take part: the two RTX
cards and the H100. The H100 ingests only off-hours, alongside the resident language
model, and never takes editor GPU work. It has about 15 GB of headroom left after the
ingest models load. The ingest server's 5090s keep ingesting 24/7 (user choice).
Use America/Los_Angeles so the schedule follows daylight saving time.
Catalog in-flight cap raised to 6 so five GPUs have work overnight.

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
