---
name: Archive date meaning
description: User-confirmed meaning of creation-date requests in the archive assistant.
---

Some library assets are raw camera footage. They do not air independently; editors use them to build the final episode.

Praise includes both production source footage and finished aired episodes; the user states there are more than 100 aired finished assets.

**Why:** The user corrected an empty finished-episodes result. A production naming prefix alone is not a complete program collection.

**How to apply:** Validate Praise membership against program/folder metadata as well as source naming conventions. Do not treat counts from a prefix-only collection as totals for the program, or infer finished status solely from that prefix.

**Why:** The user clarified that these assets belong in the shared media library for editing, not because they are awaiting broadcast.

**How to apply:** Distinguish “air date not applicable” for known source footage from a missing date on a finished program. Do not infer asset role from a missing date, transfer the episode's date to its sources, or hide the footage from the full library.

**Curator evidence:** Direct Praise records can contain editorial folder paths (e.g. `Spot Broll`, `B-ROLL`, or camera bins) even when their catalog snapshots omit folders entirely. The generic asset type `Media` is not an editorial role. An episode's `Approved for Air` status describes approval, not transmission. Check exact-ID detail metadata before concluding evidence is absent.

Interpret requests such as “show me all media created in July 2025” as filtering by original air date.

**Why:** The user explicitly chose Original air date over archive-added date and source-file last-modified date. Visual similarity is not evidence of any date.

**How to apply:** Use original-air-date metadata and label the interpretation in answers. Exclude unknown dates instead of substituting ingest or filesystem dates. Explicit requests for different date fields must not be silently mapped to original air date.

Prioritize 2026 content for ingestion using original air date, not date added to Curator.

**Why:** The user explicitly selected “Originally aired in 2026” for ingestion priority.

**How to apply:** Rank eligible 2026 assets ahead of older or unknown-air-date assets without dropping the latter or bypassing existing eligibility, concurrency, and retry limits. Preserve in-flight work. Curator's field is `TBN_OriginalAirDate`; the Gateway accepts existence queries but rejected attempted Lucene-style date ranges, so use validated metadata rather than guessed search syntax.