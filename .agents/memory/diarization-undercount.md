---
name: Diarization undercount and cloning readiness
description: Automatic speaker counts can collapse a short second voice; identity embeddings are not clone-ready samples.
---

Do not treat a successful one-speaker diarization as proof that a conversation contains only one voice.

**Why:** A known two-speaker clip with one short speech turn repeatedly produced one automatic cluster. A count-constrained diagnostic separated acoustically distinct embeddings while preserving a strong match between the dominant voice and its existing identity. This establishes undercounting, not its internal model cause.

**How to apply:** Compare automatic and constrained diagnostics when the user has confirmed the speaker count. Scope any override to that asset, preserve transcript text/timing/translations, and do not force two speakers across the library. Preserve strongly supported existing identity assignments; leave the new voice unidentified rather than guessing its face or name.

A person identity or voice embedding is not a prepared cloned-voice reference.

**Why:** Both corrected speaker assignments existed without any prepared voice samples. Merely fixing their labels would not make the resulting dub use two faithful clones.

**How to apply:** Check actual sample readiness and reference duration before promising cloned audio. Never silently represent a stock-voice fallback as successful voice cloning.
