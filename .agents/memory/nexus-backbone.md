---
name: Nexus backbone checks
description: Physical port assignments and end-to-end MTU tests for the production backbone.
---
On the AI Nexus, the Dell is on Ethernet1/50, GPU1 on Ethernet1/52, and GPU2 on Ethernet1/54. The user calls the old server the RTX worker; its 40 Gb NIC is on Ethernet1/49. Do not confuse this host with RTX containers running on GPU1.

**Why:** VLAN 3100 could learn all three ports while the existing Dell–GPU1 SSH tunnel still stalled. Both hosts advertised MTU 9000, but only small packets crossed the switch and SSH retransmitted during setup.

**How to apply:** Verify jumbo frames end to end with an IPv4 DF ping and a payload of 8972 bytes before troubleshooting SSH keys or remounting storage. Check switch MTU and interface error deltas; cumulative errors alone do not identify a current fault.

Keep the dedicated backbone on VLAN 3100 with subnet `172.30.100.0/28`, Dell `.1`, GPU1 `.2`, GPU2 `.3`, and the old RTX worker `.4`. Do not put a default gateway on the backbone. GPU2 is network-only until the user authorizes ingestion.

**Why:** The original `/30` only fit two hosts, and keeping their IPs preserved existing production bindings.

**How to apply:** Verify the actual NIC and MAC before assigning a peer, protect live changes with a timed rollback, and test both SSH reachability and jumbo frames before committing.

The old ingestion server uses two separate SSH connections to the Dell: one for the SFTP media mount and one for forwarded data services. When the backbone IPs change, update both destination addresses and both key-specific source restrictions.

**Why:** The old direct-link SSHFS mount still appeared mounted after the switch migration, but reads hung. Both clients still pointed to the retired address and the Dell denied the correct keys on the new source IP.

**How to apply:** Verify the new destination against the existing pinned host key, keep each SSH key narrowly restricted, and check a real SFTP path and a completed ingestion stage, not just a mount listing or service state.
