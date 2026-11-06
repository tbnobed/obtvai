---
name: Search result truthfulness
description: Relevance and thumbnail decisions following unrelated results for a name search.
---

Short word/name lookups should return actual transcript mentions, not arbitrary semantic neighbors. Related transcript results for longer requests must be distinguished from direct matches rather than counted as confirmed mentions.

**Why:** Searching for "Obed" returned snippets such as "you", "lector.", and "Seeger?" labeled as matching moments. The user approved fixing relevance and previews.

Search previews must represent the selected moment's scene when available, not an opening color-bar poster. Missing or unusable previews should be identified honestly rather than replaced with an unrelated image.

**Why:** Asset posters were misleadingly paired with timestamps far into the program. An unavailable preview does not prove unavailable source media.

**How to apply:** Preserve literal-first lookup, scope filters, and truthful related-result labels in future search changes. Do not alter historical transcripts merely because they ranked badly; verify audio before any transcript repair.
