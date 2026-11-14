---
name: Dell and GPU server topology
description: User's deployment topology and reserved hardware roles.
---

The user is setting up a Dell server with 72 cores to be the main host of this application.

The user initially proposed two WD Red 4-TB drives, then clarified that they have two WD Blue 4-TB drives. Exact drive models and chassis compatibility are not yet confirmed.

The deployment topology is the Dell for the UI and users, with one custom GPU server containing one H100 and two RTX PRO 4500 Blackwell GPUs, connected through a 100-Gb DAC. The DGX remains retired. This supersedes the earlier proposal for three RTX PRO 4500 GPUs.

**Why:** The user explicitly specified this replacement topology, retirement of the other servers, and completing the migration.

**How to apply:** Keep application/data ownership on the Dell and interactive GPU workloads on the custom GPU host. The old primary has the explicit ingestion-only exception below; do not restore other retired compute dependencies as a fallback.

The user said: "Old server should just ingest media".

**Why:** The user explicitly reassigned the old primary to ingestion after moving application and data ownership to Dell.

**How to apply:** The old primary may run dedicated ingestion CPU/GPU workers against Dell's authoritative services and shared media. Do not restart its former application, database, broker, index, scheduler or interactive workers. Removing the temporary public relay after the NPM handoff does not authorize shutting down this ingestion server.

The public reverse proxy is an NPM server managed by the user.

**Why:** The user identified NPM and said they can update it.

**How to apply:** Distinguish moving application/data ownership from changing the public proxy upstream; do not assume access to the user's NPM configuration.

The user chose mirrored database drives (RAID 1) for the Dell after discussing two 3.84-TB Samsung PM1643a SAS SSDs. This is a storage decision, not confirmation that the drives were purchased or the array created.

**Why:** The user explicitly accepted mirroring after discussing capacity, drive-failure downtime, and the separate need for backups.

The user installed a Tesla T4 in the Dell for possible text-to-speech use later.

**Why:** The user explicitly reserved this GPU for later use; installation does not authorize moving current speech workloads.

**How to apply:** Keep the T4 unassigned until speech-service setup is requested.

The user added a new GPU server and said: "don't use it for ingest just yet."

**Why:** The user requested NVIDIA driver installation only, not workload enrollment.

**How to apply:** Keep the new server out of ingestion until the user explicitly authorizes it. Driver installation and hardware verification do not authorize adding queue consumers or a scheduler.
