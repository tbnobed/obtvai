---
name: Browser test isolation
description: Repeated preview checks share backend state and must account for UI overlays.
---

A fresh browser session does not reset the long-running preview API's data.
Browser checks must own their test inputs rather than assume existing accounts
still have empty optional fields.

**Why:** Repeated account-flow verification falsely failed after an earlier run
saved a recovery email; transient toast overlays also intercepted later clicks.

**How to apply:** Use unique test values and observable postconditions. Dismiss
overlays through their real controls before clicking obscured targets. Do not
reset shared preview data merely to make assertions pass, and never introduce
production authentication bypasses to test valid invitation links.
