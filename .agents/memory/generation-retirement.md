---
name: Generation and BAGEL retirement
description: User prohibits BAGEL and image/video generation on the active application servers.
---

The user said: "get rid of bagel and comfyUI, we are not using BAGEL or any IMage/video generation on these servers. Primary server should also be ingesting".

**Why:** These services are not being used and were occupying GPU memory needed for ingestion.

**How to apply:** Keep BAGEL, ComfyUI, and the graphics-generation worker out of the active server deployment and automatic startup. Do not restore them during maintenance or ingestion recovery without new authorization. Preserve historical media/model files unless deletion is separately requested. Florence remains the ordinary ingestion captioner. Primary and secondary GPUs should participate in the bounded 2026 catch-up.
