# obtv-ai

A fully local AI-powered media intelligence and semantic video search platform. Users place video files into a watched media folder; the system automatically discovers, processes, transcribes, indexes, and makes the content searchable from a browser — with timecode-precise playback, speaker diarization, face clustering, scene detection, and a local AI Q&A agent.

## Run & Operate

- `pnpm --filter @workspace/api-server run dev` — run the Node.js mock API server (Replit preview)
- `pnpm --filter @workspace/frontend run dev` — run the React frontend (Replit preview)
- `pnpm run typecheck` — full typecheck across all packages
- `pnpm run build` — typecheck + build all packages
- `pnpm --filter @workspace/api-spec run codegen` — regenerate API hooks and Zod schemas from the OpenAPI spec

## Stack

- pnpm workspaces, Node.js 24, TypeScript 5.9
- **Frontend:** React + Vite + Tailwind CSS (dark-mode, broadcast-grade UI)
- **Production backend:** FastAPI (Python) + Celery workers
- **Databases:** PostgreSQL + Drizzle ORM (Node.js), SQLAlchemy (Python)
- **Vector search:** Qdrant
- **Queue:** Redis + Celery
- **AI:** faster-whisper (transcription), pyannote.audio community-1 (diarization), SigLIP-2 (visual embeddings), InsightFace ArcFace (face clustering), BAAI/bge-m3 (text embeddings), Qwen3-8B (Q&A), MADLAD-400 (translation)
- **Media processing:** FFmpeg, ffprobe, PySceneDetect
- **Deployment:** Docker Compose (NVIDIA GPU support)
- **API codegen:** Orval (from OpenAPI spec)

## Where things live

- `lib/api-spec/openapi.yaml` — Single source of truth for all API contracts
- `lib/api-client-react/src/generated/` — Generated React Query hooks
- `artifacts/frontend/src/` — React frontend (pages, components)
- `artifacts/api-server/src/routes/mock.ts` — Mock API data for Replit preview
- `services/api/` — FastAPI backend (production)
- `services/worker/tasks/` — Celery processing tasks (transcribe, diarize, scene detect, embed, etc.)
- `services/watcher/` — File system watcher for auto-ingest
- `docker-compose.yml` — Full production deployment stack
- `.env.example` — Environment variable reference

## Architecture decisions

- OpenAPI-first contract: spec gates both the React Query client and the Zod validators on the server
- Replit hosts the UI/development environment; production runs entirely via Docker Compose on a local GPU server
- The Node.js API server in Replit serves mock data so the UI can be previewed without GPU hardware
- Source media is mounted read-only; no source files are ever modified or deleted
- Self-hosting is a requirement for everything used by this application. All AI inference is local — no cloud APIs, no data leaves the network after initial model downloads. Recommend only self-hostable models and services.
- Scoped exception to local-only inference: (1) the Studio editorial assistant when `STUDIO_ASSISTANT_PROVIDER=claude` (default; `legacy` = local assistant), and (2) Analyze Social Potential when `SOCIAL_ANALYSIS_PROVIDER=claude` (default; `local` = local worker, model `SOCIAL_ANALYSIS_MODEL`, default `claude-sonnet-5-5`). Both send TEXT only (transcript blocks/lines, metadata, user messages) to Anthropic; no video, audio, frames or thumbnails ever leave the network. Everything else stays local (`services/api/app/studio_assistant.py`, `services/api/app/social_analysis.py`).
- Processing jobs are tracked individually with status/progress/logs/retry support

## Product

- **Campaign Builder:** `/campaigns` — saved marketing briefs linked to Studio projects, timecoded library selections, and editable deliverable plans for promos, reels, thumbnails, and social copy. Uses existing generation engines; editable video drafts are distinguished from completed outputs. Preview generation is simulated; production saves campaigns in PostgreSQL. Deleting a campaign preserves its project, source media, and jobs.
- **Media library:** Browse all indexed video assets with status, duration, codec info; upload video files directly from the browser (`POST /media/upload`, stored under `UPLOAD_PATH` → `/uploads`) in addition to watched-folder ingest
- **Asset detail:** Video player with timecode deep-linking, scene timeline, full transcript with speaker labels, face clusters, processing job history
- **Semantic search:** Natural language search across transcripts and visual scene content; results link directly to the matching timecode in the video player
- **Processing pipeline:** Real-time job monitoring with progress bars, logs, retry/cancel
- **AI Q&A:** Ask questions about the video library; answers cite source files and timecodes
- **External trends:** Insights page "Trending Now" — per-topic YouTube search (most-viewed past-week videos for top library topics) + self-hosted SearXNG news momentum per topic; auto-refreshes every 3 h, manual refresh queues a `trends` job (`POST /trends/refresh`)
- **Projects:** Optional `target_runtime_seconds` per project (set in New Project dialog or the detail-page header). Rule: everything created inside the project inherits it as the default duration — story builder and reels fall back to the project target when no explicit duration is given (enforced server-side in `routers/stories.py`/`reels.py` and mirrored in mock.ts); an explicit per-job duration always wins
- **Clip lists:** Build named clip lists from search results, export as EDL/CSV/JSON
- **Ratings:** Provider-agnostic audience measurement (`/ratings`) — CSV import (Nielsen/Comscore/iSpot/manual, lenient header aliases, demo_* columns → JSONB), own-station KPIs + daily trend, competitive station share ranking, top programs, per-record linking to library assets (asset detail grows a Ratings tab when linked); own vs competitive is computed at read time from `OWN_STATIONS`
- **Socials:** `/socials` page — programs (e.g. "Praise") group social channels (YouTube/Instagram/Facebook/TikTok, owned or public); channel-level follower growth (snapshots, 90d area chart, week-over-week delta) + per-post metrics; synced every 6 h by worker `social_sync` task or via Refresh (`POST /socials/refresh`, singleton job); YouTube uses `YOUTUBE_API_KEY`, IG/FB use `META_ACCESS_TOKEN` (+`META_IG_USER_ID` for IG business_discovery), TikTok stubbed until `TIKTOK_ACCESS_TOKEN` wiring; per-channel errors land in `last_error`, never fail the whole run; "AI Insights" button (`POST /socials/insights`, viewer-allowed) runs the local Q&A LLM over current metrics (heuristic fallback when the model is unavailable)
- **User accounts:** Fully local login (username/password, HttpOnly session cookie, bcrypt). Roles: `admin` (user management + everything), `user` (everything except user management), `viewer` (read-only + search/AI Q&A). Admin page at `/users`; first admin bootstrapped from `ADMIN_USERNAME`/`ADMIN_PASSWORD` (random password printed once in api log if unset)

## User preferences

- EVERY reply that changes code must END with the exact production deploy command, listing only the services that changed (e.g. `git pull && docker compose up -d --build frontend`), plus a clear summary of what changed. No exceptions — including short replies and follow-up fixes.
- There is NO compose service named `worker` — worker code changes deploy as `worker-gpu worker-gpu-2 worker-cpu worker-graphics` (all build from the same `services/worker` image).
- The deploy command must be in the FINAL user-facing chat message of the turn — never only in intermediate progress notes, and never omitted because a task tracker or checkpoint "closed" the work.
- If a change requires ANY server action beyond `git pull && docker compose up -d --build ...` (new `.env` variables, one-time commands, config edits, credentials), state those steps explicitly in the chat next to the deploy command — documenting them only in `.env.example` or elsewhere in the repo is not enough.
- NEVER attribute a problem to browser caching / stale bundle / "just refresh" — the user rebuilds and reloads properly. Find and state the real root cause with evidence (logs, DB rows) instead.
- DO NOT waste the user's time and money: follow instructions literally the first time, think through layout/UX consequences BEFORE editing (what overlaps, what loses space, what gets duplicated or orphaned), and when removing/moving UI always delete the leftover old version instead of leaving both.
- NEVER guess on anything. If an instruction is ambiguous or the intended behavior/placement/design is not 100% clear, ASK and get confirmation BEFORE making any changes — do not implement an interpretation and hope it's right.

## Gotchas

- Live voice dictation uses `/api/speech/transcribe?partial=true`: complete 16 kHz WAV snapshots about every 2 seconds, one request at a time, up to 60 seconds. Interim text replaces the owned dictated range; Stop sends a final refinement, Cancel restores the pre-dictation text, and manual editing stops dictation without overwriting edits. Local multilingual Whisper small runs on CPU in a killable cached child process; disconnected requests cancel inference. Microphone access requires HTTPS; first use downloads the public model into the existing model cache. No external speech API key is needed. The mock preview explicitly returns 503 rather than inventing a transcript; use the deployed API for real microphone transcription. Dictation never auto-submits.
- Socials channel analysis uses the credential-free n8n export in `workflows/obtv-channel-analysis.json` (import steps in `workflows/README.md`). It reports measured public-data samples and observed subscriber history, not MCN economics or forecasts. Old reports require re-analysis; the app and n8n v2 workflow must be updated together.
- Always restart the API server workflow after changing `src/routes/mock.ts`
- Auth is enforced by ASGI middleware on all `/api/*` paths (incl. the StaticFiles thumbnail mount) — allowlist only `/api/auth/login` + `/api/healthz`; viewer POST allowlist lives in `services/api/app/auth.py` (`VIEWER_POST_ALLOWLIST`) and must be mirrored in `artifacts/api-server/src/routes/auth.ts`
- `INTERNAL_API_TOKEN` env is REQUIRED in production — the watcher authenticates with the `X-Internal-Token` header; watched-folder ingest breaks without it
- Mock preview logins: `admin` / `editor` / `viewer`, all password `obtv` (in-memory, reset on workflow restart)
- Remote LLM offload: set `LLM_BASE_URL` (OpenAI-compatible, e.g. vLLM on the DGX Spark at `http://192.168.101.1:8000/v1`) and ALL LLM inference (Q&A, insights, story/reel/creative/social/identify) routes there — local Qwen never loads (api warm-up skipped too); unset = fully local as before; optional `LLM_REMOTE_MODEL` (else first `/v1/models` entry) and `LLM_API_KEY`; failures raise, no silent local fallback; `llm_remote.py` duplicated in `services/api/app/services/` + `services/worker/tasks/` — keep identical; translation (MADLAD) stays local
- Use the `bcrypt` package directly, never passlib (passlib 1.7.4 breaks with bcrypt>=4.1 and was removed from requirements)
- Re-run codegen after any OpenAPI spec change: `pnpm --filter @workspace/api-spec run codegen`
- The production stack requires a HuggingFace token for pyannote speaker diarization — see `.env.example`
- Docker Compose GPU workers require NVIDIA Container Toolkit on the host
- Voice cloning uses XTTS-v2 (coqui-tts); first run downloads ~2 GB model; `COQUI_TOS_AGREED=1` is set in docker-compose shared env; voice files live under `/artifacts/voices`
- Dub lip sync (per-dub "Lip sync" checkbox → `DubRequest.lip_sync`) is a vendored Wav2Lip-GAN pass in `services/worker/tasks/lipsync.py` — MuseTalk/LatentSync were rejected (dependency stacks conflict with the torch 2.8/cu128 pin); weights download from HF on first use (~400 MB, override via `LIPSYNC_MODEL_REPO`/`LIPSYNC_MODEL_FILE` or local `LIPSYNC_MODEL_PATH`); only frames inside dubbed speech spans with a confident face are touched; the mel input must be the speech-only mix (pre-background), and failure falls back to the audio-only dub
- Dubs keep the original background audio via Demucs vocal separation (bundled in torchaudio's `HDEMUCS_HIGH_MUSDB_PLUS` pipeline — no extra pip deps; first run downloads ~300 MB); disable with `DUB_KEEP_BACKGROUND=0`, level via `DUB_BG_GAIN` (default 0.9); failure falls back to speech-only dub
- Cloned-voice dubbing and the multilingual Voice Generator use pinned Chatterbox V3: Latin American Spanish for `es`, general multilingual V3 otherwise, with the matching V3 decoder. The official language-pack runtime is isolated under `/opt/chatterbox-v3` to protect the existing Torch/Turbo stack. Model files download to the shared cache on first use (~3 GB per variant). V3 failures are explicit, never automatic XTTS substitution; `DUB_ENGINE=xtts` remains an explicit opt-out for dubbing. Existing published dubs are not regenerated by an upgrade.
- `BASE_PATH` env var must be set when running `pnpm build` manually (handled automatically by workflows)
- After changing `EMBEDDINGS_MODEL` or `VISION_MODEL`, the search index must be rebuilt (Jobs page → "Rebuild Search Index" → `POST /search/reindex`); Qdrant collections auto-recreate on dim mismatch
- FaceNet/pyannote-3.1-era embeddings don't match the new ArcFace/community-1 stack — run People → "Re-analyze Library" after upgrading
- Picture lock: `ClipList.locked` — API returns 423 on clip/delete mutations while locked; toggle `locked` via PATCH first (the lock field itself is always writable)
- QC flags run automatically at ingest (worker `qc` task, CPU queue: volumedetect + blackdetect → `media_assets.qc_flags` JSONB)
- Second media source: `MEDIA_PATH_2` mounts at `/media2` inside containers (NOT nested under the read-only `/media` — Docker cannot create a mountpoint inside a ro mount); watcher uses PollingObserver (inotify doesn't fire on SMB/NFS) + startup scan; `POST /media` dedupes by `original_path`
- Graphics generator drives the host's existing ComfyUI over HTTP (`COMFYUI_URL`, default `http://host.docker.internal:8188` via `extra_hosts: host-gateway`); ComfyUI must be started with `--listen` (and its port open to the docker bridge) or every preset shows "ComfyUI unreachable"
- Two ComfyUI instances (user runs one for image, one for video): set `COMFYUI_URL_IMAGE` / `COMFYUI_URL_VIDEO` — presets, generation, and cancel route by preset kind; unset kinds fall back to `COMFYUI_URL`; availability is gated per instance
- Graphics presets are availability-gated against ComfyUI `/object_info` (node classes + model filenames, cached 30 s); custom presets = API-format workflow JSONs dropped into `COMFY_WORKFLOWS_PATH` (default `./comfy_workflows`, see its README) — prompt injects into the `CLIPTextEncode` node titled "prompt"
- Model filenames in presets fuzzy-resolve to the files each ComfyUI actually has (`resolve_model_files` in `comfy_graphics.py`): token-boundary matching, precision/quant suffixes ignored, version digits kept (wan2.1 never matches wan2.2, t5xxl never matches umt5); worker re-resolves against fresh `/object_info` before every submit
- `comfy_graphics.py` is intentionally duplicated in `services/api/app/` and `services/worker/` (separate Docker build contexts) — keep both copies identical
- Graphics video presets end in `SaveImage` (PNG sequence); the graphics worker assembles the MP4 with ffmpeg at the preset fps — no dependency on ComfyUI video-save nodes; worker-graphics has NO GPU reservation (ComfyUI owns the GPUs)
- Trends: SearXNG JSON output must stay enabled in `searxng/settings.yml` (`search.formats` includes `json` — it's OFF in SearXNG defaults, worker gets 403 without it); only topic keywords go out; YouTube side is per-topic `search.list` (NOT the global trending chart — zero overlap with a specialised library) at 100 quota units/call: 10 topics × 8 runs/day ≈ 8k of the 10k default daily quota, tune via `YT_TOPIC_LIMIT` in `tasks/trends.py`; trend↔library matching happens at read time in `GET /trends`, stored rows only hold the fetched external data
- Ratings are provider-agnostic by design: `ratings_records.provider` + `import_id` are the seam for a future measurement-API ingest (a worker task would create an import batch + insert rows — no schema change); `is_own` is NEVER stored, it's computed at read time from `OWN_STATIONS` (comma-separated env, e.g. `OBTV,OBTV2`) so callsign changes need no data migration; deleting an import batch cascades to its records; the CSV header-alias table exists twice — `services/api/app/routers/ratings.py` and `artifacts/api-server/src/routes/mock.ts` — keep in sync
- Curator SendToOBTV ingest: the watcher monitors only the writable `/curator-inbox` for plugin `<assets>` XML, resolves each exact `WebProxyPath` beneath the read-only `/curator` mount, and calls the durable `/media/curator-import` endpoint; completed/terminal manifests move to `processed/` or `failed/`. Broad `/curator` scanning is off by default and only enabled with `CURATOR_LEGACY_FOLDER_WATCH=1` for backfills. Direct proxy ingest still self-links; hi-res source discovery/reconstruction remains unchanged. `/curator` must be mounted in api, watcher, and ALL media workers (gpu, gpu-2, cpu); `/curator-inbox` only needs a writable watcher mount.
- IPV Curator proxy reuse: set `CURATOR_PROXY_PATH` to the WebProxy tree root — ingest matches by proxy FOLDER name (source basename + `-HHMMSS` timestamp, punctuation-normalized); the proxy is REMUXED (stream-copy, never symlinked) into a local `PROXIES_DIR/{media_id}.mp4` — Curator WebProxies are video-only fragmented MP4s with separate `_audioN.mp4` sidecars, and streaming via symlink off the SMB share stalls playback (endless tiny 206s); sidecar audio is muxed in (AAC), audio extraction also reads the sidecars; only H.264 proxies are reused (ffprobe-gated), others re-encode locally; folder index cached `CURATOR_INDEX_TTL` (900 s) in /artifacts; Curator's `<id>_subtitle.vtt` (its own STT) is used ONLY as a transcription fallback when Whisper fails (`_thumbnail.vtt` is a sprite index, ignored)
- NLE relink exports: `EXPORT_PATH_MAP` (semicolon `serverPath=editorPath` pairs, longest prefix wins, backslash targets auto-convert) rewrites original paths in EDL (`* SOURCE FILE:`), FCPXML (`media-rep src`), and OTIO (`target_url`) so Premiere/Resolve relink to hi-res
- Topic normalization is intentionally triplicated: `artifacts/api-server/src/lib/topics.ts`, `services/api/app/topic_norm.py`, `services/worker/topic_norm.py` — keep all three in sync (the two Python copies must be byte-identical); topic filter URLs use the normalized key (`/library?topic=<key>&topic_label=<label>`); coverage-gap asset counts are computed at read time in the insights endpoint, not stored

## Archive ingestion implementation and rollout

- The user designated `\\tustopd.trinity.local\ipv\OBTV-AI` (also `\\10.81.100.220\ipv\OBTV-AI`) for retained analysis files. Keep active PostgreSQL/vector-search data on local NVMe and playback sources in their existing SMB locations. This output folder must remain outside media-discovery scanning. Production child-folder mounts and API/all-worker CIFS read/write probes were validated during the September 24, 2026 rollout; any folder quota still needs confirmation.
- Use Curator `IngestCompleteDate`, not production/air/file dates. The long-term plan/default remains inclusive January 1, 2023; the user narrowed the active production test bed to **January 1, 2025 onward**, via `CURATOR_CATALOG_CUTOFF=2025-01-01`. Older indexed assets are preserved; new admissions recheck the current policy.
- Do not retain local playback proxies or a persistent playback-proxy cache. Playback media must come from SMB, delivered through the server to the browser; handle separate Curator video/audio tracks without retaining a local combined playback file.
- Archive mode defaults off in source (`CURATOR_ARCHIVE_MODE=0`) but was enabled in production on September 24, 2026. Browser playback uses RAM-only HLS segments with sidecar audio, not retained MP4s. Real browser playback/seeking and concurrent segment requests passed; multi-user capacity still needs benchmarking. Segments transcode on CPU. Legacy/nonarchive behavior remains unchanged.
- The optional `archive-artifacts.compose.yml` binds seven derived-output child directories onto SMB while preserving the local `/artifacts` volume and legacy proxies. Follow `docs/archive-artifacts-storage.md` for preflight, dry-run copy, maintenance-window migration and rollout. Never copy old proxies to IPV or delete them as part of this cutover.
- Missing/invalid cutoff dates are persisted for review. Admin controls/runner heartbeat live on `/curator`; operational commands are in `docs/curator-catalog.md`. The opt-in Compose `catalog-runner` service now runs the production 2025 test bed every 60 seconds, max one admission and one inflight asset, with storage guards and a durable failure pause. Discovery/admission rotate all three asset types. Physical GPU0 remains occupied by existing services, so `GPU_SECONDARY_QUEUES=gpu-secondary` puts worker-gpu-2 on an explicit standby queue; ordinary GPU jobs run on worker-gpu/physical GPU1 without skipping analysis stages. Existing proxies remain untouched.
- Recovery policy: isolated asset failures have three total pipeline attempts, then remain quarantined (`failed`) while other assets continue. Reconcile successful manual retries before replaying anything. Shared infrastructure/storage failures pause immediately; three distinct GPU-failed pipeline attempts within 30 minutes also pause. Failure accounting persists across manual/dry/recurring observers. Concurrent manual reruns of identical ingest stages still lack explicit root-attempt attribution; do not treat their timestamps alone as proof of ownership.

## Pointers

- See the `pnpm-workspace` skill for workspace structure, TypeScript setup, and package details
- See `README.md` for full production deployment instructions
