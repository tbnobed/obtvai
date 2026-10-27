---
name: Translation language policy
description: Mixed-language library; English is a target, not an alias for Original.
---

The library includes non-English originals. English must be an available translation
target, and source language should be detected automatically.

**Why:** The user requested English translation for a Spanish commercial and explicitly
said it should autodetect language.

**How to apply:** “Original” means the source transcript, never an English default.
Keep original text intact, preserve target-specific translations, and do not
introduce a blanket English source-language assumption.
