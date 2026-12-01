---
name: Testing ownership
description: Who runs tests for this project and what the agent should do instead
---
Do not run test suites or call the Replit preview/mock server to test. Write the change, commit, and push; the user tests on their own server.

**Why:** the user said so on 2026-11-30 ("I test on my server").

**How to apply:** applies to all code changes in this project, including production overlay deploys. Image builds must not run unittest steps either. Read-only production checks (container status, logs, SQL counts) are still needed to confirm that a deploy came up.
