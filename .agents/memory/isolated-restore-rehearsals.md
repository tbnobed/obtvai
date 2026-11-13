---
name: Isolated restore rehearsals
description: Safety and container-limit constraints discovered during Dell restore testing.
---

Keep restored application data disconnected from production queues, mail, and automatic startup jobs.

**Why:** A database copy includes pending/failed jobs and live account records. API startup reapers and retry loops can modify those copied jobs; copied outbound credentials could send real mail.

**How to apply:** Use an isolated broker and internal-only API/database/index network, omit outbound credentials, and disable API lifespan only for the rehearsal. A separate frontend-only access bridge can publish a loopback preview without giving the API external connectivity. Do not carry the rehearsal lifespan setting into production.

Do not assume host-published ports work for internal-only Docker networks.

**Why:** On the replacement host's Docker installation, Qdrant remained healthy inside its internal network while its declared loopback port was not published.

**How to apply:** Run restore/verification helpers inside the internal network. Keep data services private rather than weakening isolation to make a host-side check pass.

Preserve Qdrant's production open-file limit when restoring snapshots.

**Why:** The replacement default of 1,024 allowed one collection to restore but failed on the next with "Too many open files." Production used 65,536.

**How to apply:** Inspect source runtime limits and explicitly match them before restoring. A healthy empty container does not certify capacity to open the restored segments.

A failed Qdrant snapshot recovery can leave a collection definition without its shard, preventing subsequent startup.

**Why:** The open-file-limit failure left a partial test collection; fixing the limit and restarting alone then failed with "No shard found."

**How to apply:** Preserve the failed rehearsal storage for diagnosis and restore verified snapshots into a fresh isolated directory. Never apply this replacement approach to authoritative production storage without a separate recovery plan.

Carry over safe production media-mode flags before certifying playback, not just media paths and mounts.

**Why:** With the archive-mode flag omitted, the restored application selected ordinary file playback even for archive proxies. Those successful file tests did not exercise production HLS or split audio handling.

**How to apply:** Explicitly whitelist the source playback mode/root settings, then verify the negotiated mode and audio/video streams in generated segments. Keep API startup gated on verified read-only mounts so a reboot cannot bind empty mountpoint directories.

Treat worker success as insufficient evidence that a rendered video has sound.

**Why:** An hour-long Curator render completed successfully but contained only video because its audio was stored in separate sidecars. Playback's split-audio support did not extend automatically to standalone rendering.

**How to apply:** Qualify actual standalone outputs with audio/video stream checks, duration comparison and full decoding. Test a real split-audio archive source, exact sidecar identity and synchronized seeking; keep missing audio an explicit failure.
