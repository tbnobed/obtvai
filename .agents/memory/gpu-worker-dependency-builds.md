---
name: GPU worker dependency builds
description: Target-image checks for the GPU worker's Python interpreter and optional TTS dependencies.
---

Test the complete Docker build on a target-like environment and verify the actual stable Python patch release, not only the `python3.11` executable name.

**Why:** The Ubuntu 22.04 CUDA base's distro Python 3.11 was `3.11.0rc1`, missing a string-limit API that modern Mako uses. This surfaced as a Transformers import failure when importing Chatterbox. Also, Qwen's demo-only Gradio install made pip backtrack through releases that disallow the audited Pillow 13 pin.

**How to apply:** Pin a supported stable interpreter and check its version and required APIs inside the image. Exclude Gradio from the headless inference worker if only the optional demo entry point imports it. Validate imports, CUDA providers, actual target-model inference, and the isolated lipsync build before rollout.

The tiny Qwen talker test is not sufficient for production voice synthesis.

**Why:** Transformers 5 stopped passing `cache_position` into generation. The Qwen talker then reapplied the full prompt's rotary positions as the cache grew; the real checkpoint failed with an attention shape mismatch although the tiny model passed. Returning audio is also not enough: a capped test returned 20 seconds for a short sentence.

**How to apply:** Exercise a cached checkpoint from prompt through first cached generation to actual audio, and check duration and recognized words. Keep compatibility changes local to Qwen rather than patching Transformers globally.
