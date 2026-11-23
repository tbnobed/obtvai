---
name: Nexus backbone checks
description: Physical port assignments and end-to-end MTU tests for the production backbone.
---
On the AI Nexus, the Dell is on Ethernet1/50 and GPU1 is on Ethernet1/52. The user assigned Ethernet1/49 to the additional RTX worker uplink. Do not assume it replaces GPU1's existing connection or infer its IP from the switch MAC table.

**Why:** VLAN 3100 could learn all three ports while the existing Dell–GPU1 SSH tunnel still stalled. Both hosts advertised MTU 9000, but only small packets crossed the switch and SSH retransmitted during setup.

**How to apply:** Verify jumbo frames end to end with an IPv4 DF ping and a payload of 8972 bytes before troubleshooting SSH keys or remounting storage. Check switch MTU and interface error deltas; cumulative errors alone do not identify a current fault.
