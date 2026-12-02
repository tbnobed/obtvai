---
name: People naming decisions
description: Rules for bulk renaming/merging auto-identified people (e.g. the "Alan Jackson" auto people)
---
Never bulk rename, unname or merge auto people based on voice similarity. The user handles mislabeled auto people
(e.g. the 79 auto "Alan Jackson" people vs the manual "Allen Jackson") through the face-names report after the
lip-sync backfill, plus their own Review and confirm.
**Why:** voice matching is how those faces got mislabeled in the first place; a voice-based rename (Dec 1 2026)
was reverted at the user's request. The user had chosen "Leave them for review".
**How to apply:** when offering cleanup options, re-read the user's actual choice before any people data change.

## Duplicate names job rules (user-approved 2026-12-02)
- Face vs confirmed person's face only: all clips >= 0.55 → merge (merged clips NOT confirmed, anchor unchanged); all clips <= 0.11 → remove name (kept as name_hint, source "legacy_transcript_guess", never applied or matched); anything between or mixed → list only.
- Voice-only people go to the Same person? queue for a manual decision.
- Spelling variants: approved per group; approval records the equivalence (confirmed person's spelling canonical) and then applies the same face rules; never rename to a variant.
- Every transcript-guessed (name_source auto) person can be bulk-moved to Not reviewed (review_required flag).
**Why:** the user's explicit spec. **How to apply:** keep these thresholds and semantics in any later people cleanup.

## Remove name / rejected names (2026-12-02)
- Remove name (Select mode or a duplicate-names group's "None of these are this person") = Unidentified placeholder + old name as legacy_transcript_guess hint; recorded per batch for undo (batch or per person).
- Confirmed people lose the anchor flag on removal (Unidentified excludes anchors); undo rebuilds the centroid from the kept samples.
- A rejected name key (canonical via equivalences) is never given from a transcript by identify; only kept as a legacy hint. Hand-named/confirmed group members are never touched by the group action.
**Why:** the user asked for these exact semantics, and starts with Max Locato (36 auto-named, none confirmed).
