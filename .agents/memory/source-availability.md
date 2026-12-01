---
name: Source availability versus analysis readiness
description: Missing media must preserve editorial work and never trigger automatic revision substitution.
---

Analysis completion and source availability are separate facts. Missing or unreachable source media must not erase transcripts, selections, favorites, or project references.

**Why:** A Ready episode lost its Curator proxy directory while its metadata remained intact; treating Ready as playback health hid the failure.

**How to apply:** Distinguish confirmed missing files from inaccessible storage. Preserve the last successful observation and avoid interpreting a storage-wide outage as mass deletion.

Do not substitute a similarly named revised episode automatically, even when its duration is close.

**Why:** The discovered revised episode had a different duration; replacing it silently could invalidate transcript and editorial timecodes.

**How to apply:** Restoration of the same media and review/ingestion of a different revision are separate workflows. Source-availability work does not authorize automatic relinking or version replacement.

Inventory symlinks separately when copying primary-local media during migration.

**Why:** A local proxy tree included a link to an already missing Curator render. Blind dereferencing would mix local and NAS storage responsibilities, while discarding it would hide an existing availability problem.

**How to apply:** Verify allowed link destinations against real NAS mounts, preserve reference identity, and explicitly report confirmed pre-existing missing targets. Do not silently skip, substitute or present them as newly healthy files.

Auto-retry marks jobs "Source missing: ..." only when the storage mount is present and non-empty; an absent or
unreadable mount is never treated as missing (an SMB outage must not permanently fail jobs).
