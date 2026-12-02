# Plan: make the repo the source of truth for production

Status: **proposal only — nothing in this document has been run.** Written 2026-12-01 for review.

## 1. Where things stand today

| Machine | What runs | Defined by | Code inside the images |
|---|---|---|---|
| Dell (UI, DB, API, LLM/CPU workers) | api, frontend, worker-llm, worker-cpu, postgres, redis, qdrant, catalog-runner, watcher, playback | `/srv/obtv-data/production/compose.json` (project `obtv-production`) | hand-built overlay images (`obtv-migrate:*`) |
| GPU server (RTX ×2, H100) | rtx0, rtx1, h100 | `/etc/obtv-dell-production/compose.json` | overlay images |
| Old host (ingest only) | ingest-gpu0, ingest-gpu1, ingest-cpu | `/etc/obtv-main-ingest/compose.json` (project `obtv-main-ingest`) | overlay images |

- None of these compose files are in git, and no machine builds from a git checkout.
- Each overlay image is an older image with individual files copied over it, so its code is a mix of git versions (see section 6).
- The old pre-migration checkout was renamed to `/home/obtv-admin/obtv-ai-retired` on 2026-12-01, and every compose file in it now ends in `.retired`. Its 20 stopped containers still exist and are set never to restart on their own.
- `git pull && docker compose up -d --build …` does **not** deploy production and must not be used for it.

## 2. Target

1. **A release is a git tag** (e.g. `prod-2026.12.1`) on a release branch. Every byte of code that runs in production comes from that tag.
2. **Images are built once per tag** by one build script and stored in a **private, self-hosted registry** (`registry:2`). It runs on the Dell, listens only on the internal storage network (192.168.102.1:5000), and is not reachable from outside.
   - Images: `obtv/api:<tag>`, `obtv/frontend:<tag>`, `obtv/worker:<tag>`, plus `obtv/catalog-runner:<tag>` and `obtv/watcher:<tag>` if those differ from api/worker.
   - Each image carries labels with the commit SHA and the tag.
3. **One worker image for every role.** The role-specific modules are already in git (`ops/ingestion_only_app.py`, `ops/scheduled_gpu_app.py`, `ops/gpu_offhours.py`, `ops/ingest_cpu_app.py`). The worker Dockerfile copies them in, and each role selects its module and queues in its compose command, as the overlays do today.
4. **The production compose files move into git** as `deploy/production/dell.compose.json`, `gpu.compose.json` and `old-host.compose.json`.
   - Image references become `${OBTV_REGISTRY}/obtv/<image>:${OBTV_RELEASE}`.
   - Secrets and host-specific values stay in root-only env files on each machine (`/etc/obtv/release.env`), never in git.
   - Compose project names stay exactly as today (`obtv-production`, the GPU project, `obtv-main-ingest`), so a deploy replaces the existing containers instead of creating a second set.
5. **One deploy command per machine.** All three run the same script from the tag, `ops/obtv-deploy`:
   - Dell: `sudo obtv-deploy dell prod-2026.12.1`
   - GPU server: `sudo obtv-deploy gpu prod-2026.12.1`
   - Old host: `sudo obtv-deploy old-host prod-2026.12.1`

## 3. What `obtv-deploy` does (in order, stopping at the first failure)

1. Refuse to run if the hostname does not match the named machine. This stops the Dell command from running on the old host and vice versa.
2. Fetch the tagged compose file and `obtv-deploy` itself from the registry host. No git checkout is needed on the server. Then verify that the tag's commit SHA matches the image labels.
3. `docker pull` every image for that machine. No building happens on production machines.
4. **Record rollback state:** save the current compose file and the image ID of every running service to `/var/lib/obtv-deploy/<timestamp>/`, and re-tag each running image as `obtv-rollback/<service>:<timestamp>` so pruning can never remove it.
5. For each service, one at a time:
   - Workers: stop the worker taking new tasks and wait for its running tasks to finish. Ghost tasks (dead child processes still listed as active) are ignored. Off-hours GPU gating is respected.
   - Recreate only that service: `docker compose -p <project> -f <file> up -d --no-deps --no-build <service>`.
   - Health check: API `/api/healthz`, frontend index, workers listening on their expected queues.
   - Confirm that no other container restarted.
6. If any step fails, put back the previous compose file and image for **that service only**, recreate it, and **stop the deploy**. Services already updated keep the new release; services not yet reached stay on the old one. The script prints which services are on which release. (Decided 2026-12-02.)
7. Write the deployed tag to `/etc/obtv/deployed-release` so anyone can see what is running.

**Rollback command:** `sudo obtv-deploy <machine> --rollback <timestamp>` restores the compose file and images recorded in step 4.

**Rollback to tonight's hand-patched images:** before the first tag-based deploy, every current overlay image is tagged `obtv-rollback/<service>:pre-release-20261201`. These images are never pruned, and the matching compose files are saved next to them.

**Database changes:** the API applies its startup migrations as it does today. Anything else is a one-time step listed in the release notes for that tag, and the deploy script refuses to continue until the operator confirms it (`--confirm-step <name>`).

## 4. Rollout of the new process

1. **Build infrastructure only.** Add the registry, the `obtv-deploy` script and the three compose files in git. Production does not change.
2. **First release = what production runs today, rebuilt from git.**
   - Create the release branch from HEAD and revert, on that branch only, each change from section 6 that you decide **not** to ship yet. The tag then describes exactly what will run.
   - Changes you approve stay in.
3. **Test the tag on your test server** with the same compose files and a test env file. You run these tests.
4. Deploy in this order: **old host, then GPU server, then Dell**, so ingest is changed first and the UI last. Wait at least one ingest cycle between machines.
5. Deferred changes ship later as new tags; on a new release branch they are simply no longer reverted.
6. After two clean releases, delete the `obtv-migrate:*` overlay build scripts from routine use, but keep the rollback images.

## 5. Things that must be checked before the first release

- **GPU driver on every GPU machine.** The repo's worker image uses CUDA 13 PyTorch, which needs an NVIDIA R580 or newer driver. Check the GPU server and the old host's two 5090s. If any machine is older, the dependency-stack change (group A below) cannot ship to it.
- **Database columns used by the new transcription code** (`media_assets.source_language_override`, `media_assets.language_detection`, transcript revision history). The API at HEAD creates them at startup; confirm they exist in production before workers that use them ship.
- **Meta Graph API budget:** groups B and C below add Instagram calls that share the hourly limit with Socials.
- **The catalog runner and watcher images:** confirm which code they run today, because they were outside tonight's comparison.

## 6. Where the repo and production differ (excluding the people-identity overhaul, which already matches)

"Prod version" is the git commit whose file content matches what is running.

This list comes from the read-only comparison of 2026-12-01. The overlays deployed after it (lip-sync backfill priority, source-missing auto-retry, profile sampling, duplicate names, remove name / rejected names) put the HEAD versions of their files into production, so those files are not listed. Re-run the read-only comparison (`.local/prod_repo_diff.py`) right before cutting the first tag.

Size: about 30 files in total, roughly 20 that exist in production with older content and about 10 that are new. Group A's three helper scripts were not classified as existing or new in that comparison; the re-run will give the exact split.

### A. Dependency stack upgrade (largest risk, all workers and the API)
Files:
- worker: `Dockerfile`, `requirements.in`, `requirements.txt`, `scripts/patch_tts_compat.py`, `scripts/tts_transformers_compat.py`, `scripts/smoke_qwen_compat.py`
- api: `requirements.txt`

Prod versions: worker files from `c8a46c8`/`178cdd3` (October); API requirements from `c0ac7d0`.

What it changes:
- **PyTorch:** 2.8 on CUDA 12.8 → 2.13 on CUDA 13.
- **Hugging Face libraries:** transformers 4.53 → 5.10 and sentence-transformers 3.3 → 5.6.
- **Other ML libraries:** torchaudio → 2.11 (its pretrained model bundles and `info()` were removed), pyannote 4.0.3 → 4.0.7, onnxruntime-gpu 1.20 → 1.22, coqui-tts 0.27 → 0.28.
- **Other updates:** pillow 13, huggingface-hub 1.5.
- **Worker image:** Python 3.11.14 instead of Ubuntu's 3.11 release candidate. Qwen-TTS is installed without its pinned vulnerable dependencies.
- **API:** `python-jose` removed and `anthropic` pinned.
- **Why:** security fixes (CVEs) in the pinned packages.

Must ship together with:
- `tasks/florence_caption.py`: uses the built-in Florence-2 support in transformers 5 instead of the model's own remote code, which breaks on transformers 5.
- `tasks/dub.py`, GPU-server copy: loads Demucs weights directly, because torchaudio 2.11 removed the bundle.

Risk: every model (Whisper, pyannote, SigLIP, ArcFace, Florence, TTS engines, Demucs) loads through the new stack. This needs a full test pass on your test server and an R580+ driver.

### B. Instagram trend monitoring (workers)
Files:
- `celeryconfig.py`: new schedule entry, every 2 h, cpu queue.
- `app.py`: registers `tasks.ig_trends`.
- New: `tasks/ig_trends.py`, `tasks/ig_trend_logic.py`, `scripts/rescreen_ig_accounts.py`.

What it does: every 2 hours, checks Christian-values Instagram accounts through Business Discovery (up to 120 calls per run) and computes momentum.

Prod versions: `celeryconfig.py` from `4ff3ae5`; `app.py` is the same as HEAD minus the one registration line.

Risk: Meta API budget, shared with Socials.

### C. Socials sync (workers)
File: `tasks/social_sync.py` (prod version `4ff3ae5`).

What it does:
- Fetches 50 recent posts per channel instead of 12.
- Adds Instagram Reel/video view counts, using Graph API v25.

Risk: more API calls per sync.

### D. Analysis JSON repair (GPU server and old-host workers)
File: `tasks/analyze.py` (prod version `eccd86b`).

What it does: removes invalid backslash escapes such as `\'` from the model's JSON before parsing. Without it, assets whose titles contain an apostrophe fail analysis on every retry.

Risk: low. This is a bug fix.

### E. Search index replacement (all workers)
File: `tasks/index.py` (prod version `2770875`).

What it does:
- Deletes an asset's old transcript search points before adding new ones, so a replaced transcript leaves no stale search hits.
- Waits for the writes to finish before continuing.

Risk: low. Indexing is slightly slower.

### F. Transcription language detection and revisions (all workers)
Files: `tasks/transcribe.py` (prod version `b1b4985`), plus new `tasks/transcript_store.py` and `tasks/transcription_language.py`.

What it does:
- Detects the audio language instead of assuming one, and honors a per-asset language override.
- Saves the old transcript in revision history on re-transcription.
- Keeps existing speaker assignments, and only queues diarization for first-time transcripts.
- Refuses to use Curator's subtitle file when you requested a specific language.

Risk: medium. It needs the database columns from section 5, and transcripts of non-English material will change.

### G. Translation (all workers)
File: `tasks/translate.py`.
- Dell and old-host-cpu workers run `1b86024`: no English target and the short prompt.
- GPU-server and old-host-GPU workers run an intermediate version that is not in git: it has auto-detection but the shorter prompt.

What it does:
- Allows English as a target language.
- Adds prompt rules: detect each line's source language, use idiomatic grammar, keep facts, dates and program names.

Risk: low to medium. Translation wording changes.

### H. Dubbing (Dell and old-host workers only)
Files: `tasks/dub.py` (prod version `26046ca`, October), plus new `tasks/dub_passages.py`.

What it does: brings in all dubbing work since October, including revisioned human review, same-voice passage previews and the transport fixes.

Note: dub jobs run on the `gpu` queue, which only the GPU server consumes. That server is already on `a19ccd2`, which differs from HEAD only by the group-A Demucs change. The Dell and old-host copies appear unused, but they would be updated so that every image is identical.

Risk: low where the copies are unused.

### I. Remote LLM client (API and workers)
Files: `app/services/llm_remote.py` (API, prod version `38895d7`) and `tasks/llm_remote.py` (workers, prod version `a8b280b`).

What it does:
- Adds an optional "thinking" mode to remote LLM calls.
- Workers: adds structured JSON output, and fails explicitly when the model truncates or returns invalid JSON, so an existing draft is preserved instead of overwritten.

Risk: low. These are opt-in parameters.

### J. Poster frames (GPU server, old-host GPU workers, Dell worker-llm)
Files: `tasks/proxy.py` (prod version `4158c05`) and new `tasks/poster.py`.

What it does: chooses a thumbnail from program content, skipping bars, slate and black lead-in, instead of frame 0 or the frame at 10%. The old-host CPU worker and the Dell worker-cpu already have it.

Risk: low. Only affects new thumbnails.

### K. Render source audio (Dell and old-host workers)
Files: `tasks/render.py` (prod version `79d21c5`) and new `tasks/render_source.py`.

What it does: renders take Curator's separate audio track for the exact source file, without picking up a neighboring render's audio.

Risk: low.

### L. Catalog scope limit (API)
Files: `app/catalog_service.py` (production = HEAD minus the scope block) and new `app/catalog_scope.py`.

What it does: when a scope list is configured, admissions are limited to that audited list. An invalid scope fails closed, meaning nothing is admitted.

Today the catalog runner applies this with its own copy. Shipping it to the API makes API-triggered admissions follow the same scope.

Risk: low, but confirm the scope file is mounted in the API before shipping.

### M. Scene-preview index command (API)
File: new `app/commands/index_scene_previews.py`.

What it does: a manual command that builds a database index for scene-preview lookups. It never runs automatically.

### N. Expected speaker count hint (Dell worker-llm, Dell worker-cpu, old-host cpu)
File: `tasks/diarize.py` (production = HEAD minus the hint).

What it does: passes a per-asset expected speaker count to pyannote when the QC flags carry one, which reduces cases where two voices collapse into one.

Risk: low.

### Production-only code that must be preserved
- `ops/ingestion_only_app.py`, `ops/scheduled_gpu_app.py`, `ops/gpu_offhours.py` and `ops/ingest_cpu_app.py` are in git. They must be copied into the worker image in step 3 of section 2.
- The API container's `*.backup-*` and `*.before-*` files are leftovers and are not needed.

## 7. Decisions (2026-12-02)

1. Release order:
   - **Release 1:** parity only — none of A–N. Every group is reverted on the release branch.
   - **Release 2:** D, E, H, I, J, K, L, M, N.
   - **Release 3:** F and G together.
   - **Release 4:** A on its own, only after the R580+ driver check on every GPU machine.
   - **B and C:** held until the Meta API budget has been checked.
2. The registry runs on the Dell.
3. A failure rolls back only the failed service, and the deploy stops there (section 3, step 6).

### Registry disk

Measured image sizes (uncompressed, 2026-12-02): worker 13.6 GB, API 4.7 GB (catalog runner and archive memory are the same base), frontend 62 MB, watcher 56 MB. The registry stores compressed layers, estimated at about half: roughly 7 GB worker + 2.5 GB API ≈ 10 GB per full image set. A release that only changes code adds tens of MB because dependency layers are reused; a release that changes dependencies (release 4, group A) adds another full set.

Expected use for releases 1–4: about 20–25 GB. Allocate **100 GB** for the registry volume (headroom for keeping old releases), with garbage collection of releases older than the last five. The Dell has 281 GB free on `/`.

Rollback images stay in each machine's local Docker store, not in the registry. The old host is at 86% disk (260 GB free); each new worker image needs about 14 GB there alongside the kept rollback image.

## 8. Original open questions (answered in section 7)


1. Which of groups A–N ship in the first release. Unchosen groups are reverted on the release branch.
2. Whether the registry may run on the Dell. The alternative is building the same tag on each machine, which is slower and lets builds differ.
3. Whether failed deploys should roll back only the failed service (default) or the whole machine.
