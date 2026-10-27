# Stage-one source availability verification

The new source_availability table is additive and created by existing API startup
metadata initialization. No existing media or editorial rows are rewritten.
Deploy API and frontend together. Playback services retain their existing error
contract; they do not require a rebuild for this feature.

Run `test_source_availability.py` with the API Python dependencies. Its six tests
use temporary files and mocked sessions, never a live database.
Frontend tests:

```
pnpm --filter @workspace/frontend exec tsx --test src/components/archive-video.test.ts src/lib/source-availability.test.ts
TEST_SOURCE_AVAILABILITY=1 node scripts/test-theme-browser.mjs
```

The browser check uses normal mock-preview login, intercepts only the single
asset availability response, and verifies a missing source, preserved Analysis
Ready badge, and restoration through Retry. It does not delete or restore real
media. The standard preview accurately reports unknown source availability
because it has metadata fixtures, not production storage.

Preflight coverage: cut NLE export/render, clip-list export/render, single renders,
reel rendering, asset rough cuts/social cuts, and campaign promo/reel dispatch.
Checks run before mutations/queue submission and fail with filenames and reasons.
Export preflight has a finite time budget; unchecked assets fail closed.

Limitations: this is on-demand checking, not whole-library background reconciliation,
an administrative recovery queue, or revision matching. Storage may change after
preflight; worker-time revalidation and strict no-skip enforcement are separate
follow-up work. The API verifies its linked playback/processing media paths, not
every external workstation's facility-original NLE mount.
