---
name: Regex security backports
description: Avoid incomplete denial-of-service mitigations when upstream has no fixed release.
---

Treat advisory payloads as examples, not the complete attack surface. For repeated
glob expressions, assess ambiguity across alternatives as well as inside one
branch, including empty branches, overlapping literal prefixes, and case folding.

**Why:** A single-branch guard passed the reported attack examples but left an
equivalent multi-branch backtracking attack possible.

**How to apply:** Keep adversarial regression execution in a subprocess with a
wall-clock timeout so a vulnerable dependency cannot hang validation. Test the
actual installed dependency paths, not just an isolated helper.
