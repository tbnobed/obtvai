---
name: Archive search cost
description: Why unified Library search uses explicit submission instead of search-as-you-type.
---

Keep expensive archive search separate from draft text editing. Enter or Search commits a query; changes to its filters may rerun that committed query.

**Why:** Unlike the former filename-only filter, unified search requests can run GPU text/visual embeddings. Debouncing keystrokes still produces repeated inference work during pauses, and ignoring stale browser responses does not stop upstream inference.

**How to apply:** Preserve explicit submission when polishing the Library search experience. If adding live suggestions, use a cheap metadata-only path or a proven server-side cancellation and caching strategy rather than sending draft text to semantic search.

Keep network-filesystem thumbnail validation out of the API event loop, including when attaching new search previews.

**Why:** Production thumbnails reside on SMB storage. Synchronous existence checks and image decoding across visual candidates can block unrelated users, even when embedding inference is already offloaded. A live incident showed roughly 59 seconds without health-check responses followed by queued responses completing together; the exact blocking stack was not captured.

**How to apply:** Prefer persisted preview-quality metadata; otherwise use bounded background work rather than unbounded per-candidate file reads in async routes. Verify concurrent health and ordinary API requests during search, not just search completion.