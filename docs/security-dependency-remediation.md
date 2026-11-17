# Security dependency remediation

## Scope and inventory

The initial inventory used `find` from the workspace root, pruning dependency
stores, VCS directories, caches, virtual environments, and build outputs **before**
traversal. It included untracked files rather than relying on Git's index.

Application manifests:

- Root `package.json`, `pnpm-workspace.yaml`, and `pnpm-lock.yaml`.
- `artifacts/{api-server,frontend,mockup-sandbox}/package.json`.
- `lib/{api-client-react,api-spec,api-zod,db}/package.json`.
- `scripts/package.json`.
- Root `pyproject.toml` (no Python runtime dependencies or lockfile).
- `services/{api,watcher,training}/requirements.txt`.
- `services/worker/requirements.in` and its compiled `requirements.txt`.

The same walk also found `.pythonlibs/package.json` (an environment-managed
copy of the root manifest), seven JavaScript package templates under
`.local/skills/`, and a Windows `.csproj` skill template. None pinned the reported
vulnerable packages. They are not independent application deployments; the
Windows template has no NuGet lockfile or affected package reference.

`pnpm audit --fix` was invoked from every discovered JavaScript manifest directory,
including the managed copy and templates. Pnpm stores fixes in the shared
workspace overrides. Redundant automatic overrides were consolidated, conflicting
direct/catalog pins corrected, and the shared lock regenerated with `pnpm install`.

`pip-audit --fix --no-deps --disable-pip -r <file>` was invoked from each Python
requirements directory, including both worker input and lock. The initial worker
input audit rejected its non-exact CTranslate2 constraint; that input is now pinned.
The empty root Python project's audit was attempted but could not bootstrap its
temporary installer in the Nix environment. It declares no dependencies to fix.

## Reported dependency replacements

| Package | Selected replacement |
| --- | --- |
| Pillow | 13.0.0 |
| python-multipart | 0.0.34 |
| Transformers | 5.10.4 (non-yanked maintenance release) |
| SentencePiece | 0.2.3 |
| python-jose | Removed; the API uses opaque database-backed session cookies and has no jose imports |
| Torch | 2.13.0+cu130 for API/workers; 2.13.0 for dedicated training |
| Protobuf | 5.29.6 |
| esbuild | 0.28.2 |
| js-yaml | Shared override >=4.3.2 for affected 4.x versions |
| fast-uri | Shared override >=3.1.9 for affected 3.x versions |

Additional automatic fixes were retained. Accelerate was updated to 1.16.0;
remaining scanner-reported Mako, AnyIO, certifi, and idna versions were also
explicitly corrected.

## Compatibility requirements

- The patched Torch release requires CUDA 13 wheels and an **R580 or newer host
  driver**. No servers, drivers, images, or running jobs were changed by this work.
  The CUDA 12.8 container base is intentionally retained for ONNX Runtime's
  separate CUDA 12 libraries; PyTorch supplies CUDA 13 runtime dependencies.
- The worker now explicitly uses a Python 3.11 environment. Pillow 13 and
  Transformers 5 cannot run in its former implicit Python 3.10 environment.
- TorchVision 0.28.0+cu130 matches Torch 2.13. TorchAudio 2.11.1 is now a
  Python-only package supporting Torch >=2.11; TorchCodec 0.17.0+cu130 supports
  this stack. Pyannote 4.0.7 no longer hard-pins Torch 2.8.
- Coqui 0.28 supports the newer Transformers dependency. Its undeclared `six`
  import is explicitly included.
- Qwen-TTS 0.1.1 and Chatterbox 0.1.7 are installed without their vulnerable
  upstream dependency pins, with runtime dependencies constrained to the audited
  lock. The compatibility script changes Qwen's decorator invocation to the
  Transformers 5 signature, restores Qwen-local legacy configuration/rotary
  defaults, and adapts its mask calls to the renamed native arguments. It also
  replaces Perth's removed `pkg_resources` resource lookup with the same filesystem
  location. These patches fail if upstream source differs; they do not disable
  validation or monkeypatch Transformers globally.
- Florence now uses the native Transformers Florence-2 implementation, with remote
  model code disabled. Demucs uses the retained TorchAudio architecture and the
  same official weights with tensor-only loading; WAV metadata uses SoundFile
  instead of the removed `torchaudio.info` function.
- The legacy isolated lipsync environment's Torch and Transformers pins were
  updated too, so a later Docker build does not reinstall those vulnerable pins.
  Its source is pinned to the inspected upstream revision. The app runs
  `scripts.inference`, whose face detection uses InsightFace; MediaPipe is
  imported only by upstream's offline `preprocess`/`eval` tools, not this app.
  The unused MediaPipe installation was removed rather than downgrade Protobuf
  below the audited 5.29.6 pin. MediaPipe 0.10.11 requires Protobuf <4, and even
  0.10.21 requires <5; Protobuf 4.25.8 is still affected by the reported
  recursive-Any denial of service, so it is not an acceptable substitute.
  Diffusers was updated to 0.38.0 in both environments because the older
  pipelines imported Flax constants removed in Transformers 5; this also
  addresses its checkpoint-loading security advisories.

Regenerate the worker lock from `services/worker` with:

```sh
uv pip compile requirements.in \
  --python-version 3.11 \
  --python-platform x86_64-unknown-linux-gnu \
  --index-strategy unsafe-best-match \
  --index-url https://pypi.org/simple \
  --emit-index-url --no-annotate --no-header \
  -o requirements.txt
```

Do not omit the emitted CUDA index. The resolved lock can contain CPU ONNX
Runtime through upstream metadata; the existing Docker sequence uninstalls that
wheel and force-reinstalls the GPU wheel, then asserts the CUDA provider exists.

## Verification

- `pnpm audit`: no vulnerabilities.
- All five Python requirements/input files: `pip-audit --no-deps --disable-pip`
  passed. CUDA-suffixed wheels require an additional normalized-version audit,
  since PyPI does not recognize the local CUDA version suffixes. Normalized
  audits of all four services also passed with no known vulnerabilities.
- Regression tests walk nested manifests and Dockerfiles, check that none of the
  reported vulnerable version pins remain, assert worker input/lock consistency,
  and ensure the removed jose dependency has no remaining API imports.
- Root TypeScript checks and builds for the API server, frontend, and component
  sandbox passed.
- Worker suite: passed, including new audio and TTS compatibility tests.
- CPU smoke checks imported the upgraded Transformers, TorchAudio, Coqui,
  Pyannote, Chatterbox, and patched Qwen classes; a tiny causal model generated
  tokens successfully. Tiny Qwen model forward and cached decoding checks passed.
  No model checkpoints were downloaded.
- The entire isolated LatentSync dependency set was resolved together for Linux
  Python 3.11, and the actual pinned `scripts.inference` module successfully
  imported with the patched dependencies and no MediaPipe installed. This import
  and a CUDA-provider availability assertion now also run during image builds.
- With an isolated temporary PostgreSQL instance, API tests produced 376 passes,
  8 skips, and 2 failures in unchanged tests: an outdated archive migration
  assertion and a campaign fake database result missing `scalars()`.
  The source-language tests expect separately staged worker files at a hard-coded
  `/tmp` path and were excluded from that API run.
- All three preview workflows restarted successfully. API health returned 200,
  and the unauthenticated login page rendered. Signed-in UI was not visually
  verified.
- After correcting the last 18 findings from a successful full workspace scan,
  attempts to repeat that scanner failed to start (exit 127). Independent package
  audits and the filesystem regression checks were used instead; do not interpret
  that scanner failure as a clean scan.

Full CUDA inference, model quality checks, the complete GPU container build,
and end-to-end lipsync inference require the target GPU environment and were not
performed in this workspace. Container import checks are retained and expanded
to fail early when that image is built. Production was not deployed.

Detailed command output is in ignored `generated-artifacts/security/`.
