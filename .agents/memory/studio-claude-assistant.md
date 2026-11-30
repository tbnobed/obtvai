---
name: Claude Studio assistant boundaries
description: Scoped cloud exception for the Studio editorial assistant and how its safeguards stay aligned with the local assistant.
---

Only the Studio editorial assistant, only with STUDIO_ASSISTANT_PROVIDER=claude, may send text (transcript lines, pool/cut metadata, user messages) to Anthropic. Everything else, including brief resolution, stays local.

**Why:** the owner approved this as a single, scoped exception to the local-only inference rule.

**How to apply:** never widen the exception to other features or media types. Editorial safeguards (locks, downvotes, air-date/exclusion eligibility, source readability) must reuse the local assistant's derivations, so a change to one path must be mirrored in the other. Unknown provider values fail safe to the local assistant.

**No length means no length requirement (user decision, 2026-11-30):** when neither the message nor the project gives a runtime, the assistant must never ask for a length or refuse because one is missing. A request to find moments gets a validated list and leaves the cut unchanged. A request to make or place a cut gets a cut of any length. The user was angry when the assistant replied "tell me how long" and "set a target runtime".
