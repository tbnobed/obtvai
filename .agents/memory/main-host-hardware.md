---
name: Planned Dell main host
description: User's intended replacement application host.
---

The user is setting up a Dell server with 72 cores to be the main host of this application.

The user initially proposed two WD Red 4-TB drives, then clarified that they have two WD Blue 4-TB drives. Exact drive models and chassis compatibility are not yet confirmed.

The user now plans to migrate the entire application to the Dell for the UI and users, with one custom GPU server containing one H100 and two RTX PRO 4500 Blackwell GPUs. The two servers will connect through a 100-Gb DAC. The DGX and other existing servers will not be used in the new deployment. This supersedes the earlier proposal for three RTX PRO 4500 GPUs; completed cutover is not confirmed.

**Why:** The user explicitly specified this replacement topology and retirement of the other servers.

The user chose mirrored database drives (RAID 1) for the Dell after discussing two 3.84-TB Samsung PM1643a SAS SSDs. This is a storage decision, not confirmation that the drives were purchased or the array created.

**Why:** The user explicitly accepted mirroring after discussing capacity, drive-failure downtime, and the separate need for backups.

**Why:** The user explicitly stated this intended hardware role.

**How to apply:** Treat it as a planned migration, not an already completed cutover. Confirm storage capacity, hardware health, and migration readiness before moving production.

The user installed a Tesla T4 in the Dell for possible text-to-speech use later.

**Why:** The user explicitly reserved this GPU for later use; installation does not authorize moving current speech workloads.

**How to apply:** Keep the T4 unassigned until speech-service setup is requested.
