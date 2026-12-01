---
name: Person profile input sampling
description: Why person bios must sample across many assets and why hosts' bios absorb guest facts
---
Person bios (summary/speech style/topics) must sample lines across many appearances, never "first N chars".
**Why:** ordering by media id fed a single interview into Matt Crouch's bio; the LLM turned his guest's
job and book into his bio ("banker, co-author"), and every rebuild repeated it deterministically.
Hosts/interviewers talk ABOUT guests — prompts must say "you/your book" facts belong to others.
Hand-named people (name_source=manual) keep their bio until an editor presses rebuild; identification runs
must not silently regenerate it. Web results for hand-named people are trusted over a weak transcript sample.
**How to apply:** any change to profile prompting/sampling must ship to every worker that runs identify or
regenerate_profile — Dell worker-llm AND GPU rtx0/rtx1/h100 each received the same rebuild requests.
