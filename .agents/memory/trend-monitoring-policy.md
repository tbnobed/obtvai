---
name: Trend monitoring priorities
description: Editorial priorities for trend discovery and library clip matching.
---

Start trend monitoring with Instagram, not YouTube or news.

**Why:** The user explicitly selected Instagram as the first platform for discovering trends relevant to Christian values and entertainment.

**How to apply:** Prioritize Instagram discovery and matching to finished library media. Validate available account access and data before promising platform-wide trend coverage.

The AI should discover relevant Instagram accounts itself; do not require the user to supply the initial watchlist.

**Why:** The user explicitly said, “The ai should be able to find these.”

**How to apply:** Design ongoing account discovery and relevance checks around the Christian-values and entertainment brief. Manual account additions and exclusions are optional controls, not prerequisites.

## Instagram data access (2026-11-24)
Live Instagram metrics come only through Meta Business Discovery (needs META_ACCESS_TOKEN + META_IG_USER_ID of an OBTV IG business account linked to a FB Page). Without them, discovery still collects candidate accounts and runs end in an explicit error.
**Why:** no authorized self-hosted alternative exposes per-post likes/comments over time; scraping was rejected.
**How to apply:** when credentials arrive, add both to the api and worker-cpu env in Dell compose.json (stop service → edit → start), then trigger a run.

- User wants every stored post of tracked accounts listed, including zero-match ones, and older-than-7-day posts scored and matched too (2026-11-24). Older posts carry momentum_state "older" — never "measuring" — because snapshots exist only inside the window.
  **Why:** the user asked; evergreen content still yields episode clips.
  **How to apply:** keep page/API caps high enough that nothing is silently truncated; per-run scoring/matching caps must keep pace with tracked-account growth.

- Only viral videos are shown: media_type VIDEO with 250K+ views (user rule, 2026-11-24). Views come from Business Discovery `view_count`; images/carousels are excluded; saved items stay visible.
  **Why:** the user asked for viral videos only.
  **How to apply:** scoring and matching are gated on the same bar to save LLM/embedding work; posts without view data are hidden, not guessed.

- Momentum (rising/steady/cooling) is measured from view-count snapshots, not likes+comments (user approved, 2026-11-24). Never mix view and engagement series; rising needs 1,000+ views/hour.

## Account screening must prove faith content (user rule, 2026-11-29)
User complaint: comedians whose *name* is Christian, with vulgar non-faith content, were tracked.
- The LLM's numeric score alone is unreliable (scored "no clear Christian content" accounts 65–75). Tracking requires explicit yes/no gates (faith content beyond the name, family-friendly) that cap the score; missing answers fail closed.
- Post-level check must be narrow ("vulgar" = explicit profanity/sexual/crude only, fail-open); a broad "family-friendly" question made the small model flag pregnancy news, Christmas humor and ads.
- Limitation: screening sees bio + captions only, not the video audio; editors can exclude/restore accounts in the Discovered accounts tab.
