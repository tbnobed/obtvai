---
name: Library poster frames
description: Why library thumbnails must avoid frame 0, and how archive-mode thumbnails are chosen.
---

Library thumbnails come from program content. They are never taken from frame 0, which is the bars, slate and black lead-in of broadcast masters. The user asked for this on 2026-11-30 for every clip, new and existing.

**Why:** frame 0 produced color bars or a TBN slate on almost every card. The bars detector must test the top half of the frame only: the SMPTE bars here occupy about 60% of the frame, so a 60% window falsely passes them.

**How to apply:** create_proxy runs on the old host's ingest-cpu (cpu-ingest queue), not only on Dell worker-cpu, so thumbnail changes must deploy to both. Poster files use a new `_poster.jpg` name, so changes appear without a cache dependency. Backfills are resumable and skip rows that already have a poster.
