---
name: Remote access discovery
description: Standing rule — no SSH access to user servers; historical host topology notes only.
---

**STANDING RULE (2026-12-03):** Replit no longer has SSH access to any of the user's servers (revoked after a suspected security incident). Never attempt SSH commands or run `.local/deploy_*.py` / `migration_ops.py` against production hosts. Always give the user the exact commands to run on their own server instead.

**Why:** User explicitly revoked all SSH access on 2026-12-03.
**How to apply:** Do not run `ssh`, `sshpass`, `ssh-keyscan`, or any `.local/deploy_*.py` script. Provide clear, copy-pasteable commands for the user to run directly on Dell (`/srv/obtv-data/production/compose.json`), GPU host (`/etc/obtv-dell-production/compose.json`), or ingest host (`/etc/obtv-main-ingest/compose.json`).

---

Check ignored operational tooling as well as tracked files before asking for production connection details after context compaction.

The replacement Dell is reached through the existing public SSH address on port 224; the new GPU server uses port 226 with the same existing credentials. Port 226 no longer identifies the retired secondary ingestion host.

**Why:** The user supplied these replacement access assignments for the migration.

**How to apply:** Verify the destination hostname before running operational commands. Do not reuse old port-226 worker assumptions or start the retired secondary configuration on the new host.

**Why:** The existing SSH helper was in an ignored workspace directory, so ordinary repository searches missed it and led to unnecessary requests for information the user had already supplied.

**How to apply:** Include ignored operational directories in a targeted filename search. Reuse existing credential-redacting tooling rather than displaying credentials or requesting them again. Temporary known-host files may not survive workspace recreation; distinguish a missing trust file from an actual changed host key.

Treat remote working-tree edits as intentional until compared. Do not force a deployment with a reset, stash, or blind pull.

**Why:** Earlier production fixes can be applied without advancing the checkout's commit. A dirty checkout is not proof of conflicting code: deployed files may exactly match the newer workspace baseline.

**How to apply:** Compare only the deployment's touched files against their pre-change workspace versions. Back up matching files and current images before a targeted update; investigate mismatches before replacing them. Discover active Compose override files from running container labels rather than assuming the base compose file describes production.

Nested SSH probes in a shell script supplied through stdin must use `ssh -n` (or an explicit null stdin).

**Why:** A successful probe consumed the remaining provisioning commands as its stdin, so the outer script exited successfully without starting the recorder.

**How to apply:** Detach probe stdin and verify the final service state and actual output records, not merely the provisioning command's exit status.

Inventory InfiniBand controllers as well as Ethernet controllers before declaring a high-speed NIC absent.

**Why:** The replacement Dell's ConnectX-5 Ex VPI adapter was invisible to an Ethernet-only inventory while configured in InfiniBand mode.

**How to apply:** Inspect all PCI network classes and the adapter's supported link modes before recommending replacement hardware.

Preserve Secure Boot when changing replacement-host network-card modes.

**Why:** On the GPU host, kernel integrity lockdown explicitly blocks mstconfig direct PCI access, even as root. Retrying with sudo is not a solution.

**How to apply:** Check kernel lockdown messages after an EPERM. Prefer firmware-console port configuration where supported; obtain approval before temporarily disabling Secure Boot. Do not claim a mode change succeeded without verification.

Match replacement-host network roles by permanent MAC address rather than PCI-derived interface names.

**Why:** Moving Dell cards to different slots changed names and silently detached its DAC and routing settings. Datacenter cabling also swapped which port carried the external network.

**How to apply:** Discover current leases, gateways and cable roles before changes; preserve external SSH routing and use rollback protection. Do not rerun older name-based provisioning scripts after hardware moves.

Check real CIFS mount readiness before restarting production containers after a host reboot.

Dell production containers must be replaced through the owning systemd service, not an independent `docker compose up --no-deps`.

**Why:** Independently replacing a managed container triggered the service's whole-stack shutdown and interrupted a metadata refresh, even though the first health probe passed.

**How to apply:** Stage images first, then stop the owning service, update its compose configuration, and start the service once. Run metadata repairs only after the managed stack is stable; keep backups and rollback configuration.

**Why:** Docker attempted to start API/workers before archive bind-mount paths existed; restart policies did not bring those failed starts back automatically once storage mounted.

**How to apply:** Verify the path resolves to the intended CIFS mount, not a local directory. Restore affected containers after storage is ready; treat persistent boot ordering as separate work rather than claiming a manual restart fixes it.