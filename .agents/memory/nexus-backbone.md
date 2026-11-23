---
name: Nexus backbone checks
description: Physical port assignments and end-to-end MTU tests for the production backbone.
---
On the AI Nexus, the Dell is on Ethernet1/50, GPU1 on Ethernet1/52, and GPU2 on Ethernet1/54 (matched to the host NIC MAC). The user assigned Ethernet1/49 to an additional RTX worker uplink; do not assume that is GPU2 or infer its IP from the switch MAC table.

**Why:** VLAN 3100 could learn all three ports while the existing Dell–GPU1 SSH tunnel still stalled. Both hosts advertised MTU 9000, but only small packets crossed the switch and SSH retransmitted during setup.

**How to apply:** Verify jumbo frames end to end with an IPv4 DF ping and a payload of 8972 bytes before troubleshooting SSH keys or remounting storage. Check switch MTU and interface error deltas; cumulative errors alone do not identify a current fault.

Keep the dedicated backbone on VLAN 3100 with subnet `172.30.100.0/28`, Dell `.1`, GPU1 `.2`, GPU2 `.3`, and `.4` reserved for the old server when it has a dedicated link. Do not put a default gateway on the backbone. GPU2 is network-only until the user authorizes ingestion.

**Why:** The original `/30` only fit two hosts, and keeping their IPs preserved existing production bindings.

**How to apply:** Verify the actual NIC and MAC before assigning a peer, protect live changes with a timed rollback, and test both SSH reachability and jumbo frames before committing.
