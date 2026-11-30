---
name: Alerts and report emails runtime
description: Where down alerts and daily report emails run, and pitfalls when writing their SQL.
---
- Monitor and daily reports run in the API process's lifespan loop, not Celery.
  **Why:** only the api container has the SendGrid key; the API runs a single uvicorn worker, so no duplicate loops.
  **How to apply:** do not move sends into workers without adding the mail env there; report slots are claimed with ON CONFLICT DO NOTHING before sending, so a crash never double-sends.
- A whole-Dell outage cannot be reported by the Dell itself. An off-Dell watchdog (GPU host) is planned but NOT built; the narrow-token `/api/watchdog/recipients` endpoint exists for it. Don't claim coverage in UI copy until it exists.
- asyncpg + text(): `:param - interval '3 hours'` fails ("timestamp < interval") because the bind is untyped; compute datetimes in Python and bind them.
