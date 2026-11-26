---
name: Meta Graph app rate limits
description: How Instagram Trends and Socials sync share Meta's rolling-hour app budget and how limit hits should be handled.
---
Meta's app-level budget (X-App-Usage / X-Business-Use-Case-Usage, throttled at 100%) is a rolling hour shared by every Graph caller using the same token (Instagram Trends Business Discovery and Socials sync). Code 4/17/32/613/80001/80002 are expected throttles, not failures.

**Why:** with ~230 tracked accounts, a 2-hourly Trends run (~140 Business Discovery calls) started hitting code 4 mid-run (Nov 2026) and every run showed as an error.

**How to apply:** read the usage headers on every Graph call and stop near 75% to leave headroom for Socials; treat throttle codes as "paused until next run" (run succeeds with a note); keep auth codes (10, 190) as real errors. Polling rotates by oldest last_checked_at, so deferred accounts are picked up next run.
