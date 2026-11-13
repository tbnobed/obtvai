---
name: Preserve role-specific runtime overlays during migration
description: Environment settings alone do not preserve catalog scope when rebuilding a service from a generic image.
---

Preserve each service's role-specific code and bundled data when moving hosts,
not merely its environment variables and a generic application base image.
Treat intake scope enforcement as a required migration contract.

**Why:** A migrated catalog runner retained its 2026 scope setting but used an
image without the scope implementation or audited list. The unknown setting
was silently ignored; ordinary health checks did not reveal that mismatch.

**How to apply:** Compare source and destination role-specific runtime additions.
Before admitting media, validate that the scoped manifest loads and the running
admission implementation actually uses it. Preserve the original-air-date
ordering and admission limits. Clear historical failure pauses only after real
dependency probes, then verify actual media processing and a fresh runner
heartbeat rather than reporting online consumers as active ingestion.

Do not permit manual API admission to bypass a managed runner's scope.
The API and runner can have different role-specific mounts; absence of the
manifest in the API does not mean that intake is unscoped.

**Why:** The production API could observe catalog records but did not have the
audited manifest that constrained the dedicated runner. Offering independent
manual queueing there could silently admit a different cohort.

**How to apply:** When a managed runner owns admission, keep administrative
pause/resume and failed-item reset available, but reject independent manual
admission. Label counts as tracked records unless a verified scope denominator
is available; do not invent archive-wide or air-year completion percentages.
