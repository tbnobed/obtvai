---
name: LLM JSON invalid escapes
description: Why shared LLM JSON extraction strips Python-style backslash escapes before parsing.
---

Qwen-class models emit Python-style `\'` inside JSON strings (e.g. titles quoting album names). json.loads rejects the whole object, and the truncation-repair path cannot fix it, so content-dependent assets fail every retry identically.

**Why:** two episodes failed analyze 4x with "unparseable LLM output" while the model's answer was correct.

**How to apply:** keep invalid-escape normalization in the shared extractor (analyze's `_extract_json`, imported by story/reel/identify/sentiment/social/insights/creative). Any new LLM JSON parser elsewhere needs the same tolerance; a deterministic per-asset parse failure points at content, not the model.
