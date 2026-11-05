---
name: Planned Dell main host
description: User's intended replacement application host.
---

The user is setting up a Dell server with 72 cores to be the main host of this application.

The user initially proposed two WD Red 4-TB drives, then clarified that they have two WD Blue 4-TB drives. Exact drive models and chassis compatibility are not yet confirmed.

The user is considering a separate GPU worker connected to the Dell over 100 Gb, and states they are using three RTX PRO 4500 Blackwell GPUs. The topology is under discussion, not a confirmed completed deployment.

**Why:** The user explicitly stated this intended hardware role.

**How to apply:** Treat it as a planned migration, not an already completed cutover. Confirm storage capacity, hardware health, and migration readiness before moving production.
