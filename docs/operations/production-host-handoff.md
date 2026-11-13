# Production host migration handoff

Application/data cutover completed November 13, 2026 UTC. The public hostname
is unchanged: `https://ai.obtv.io`.

## Current ownership

- **Dell:** application/frontend, PostgreSQL, Redis, Qdrant, CPU jobs, remote
  inference dispatcher, catalog runner, watcher and archive-memory consumer.
- **GPU server:** self-hosted H100 inference and two RTX PRO 4500 Blackwell
  processing workers, connected to Dell over the dedicated DAC.
- **Old primary:** dedicated ingestion CPU and two GPU workers only.
  Its former application, database, broker, index and general
  processing containers remain stopped. Ingestion uses Dell's authoritative
  services, dedicated queues and shared media over DAC. Original data and
  backups are retained; they are no longer authoritative.
- **Public Nginx Proxy Manager:** user-managed and now points directly to Dell.
  A uniquely tagged public request appeared in Dell's access log and not the
  old relay's log. The old relay was stopped with automatic restart disabled;
  public API health remained good. The old primary stays on for ingestion.

## Final Nginx Proxy Manager change

For the existing `ai.obtv.io` proxy host, preserve its domain and TLS settings.
Change its backend to:

| Setting | Value |
| --- | --- |
| Scheme | `http` |
| Forward hostname/IP | `192.168.201.159` |
| Forward port | `5000` |

If NPM reaches the Dell through the internal storage-side network instead,
the Dell also listens at `10.10.1.93:5000`. Use the address reachable from NPM;
do not change the Dell's gateways or public DNS to make this switch.

After changing NPM, verify a normal public login, library search, video playback
and logout. Confirm NPM uses Dell directly before stopping only the old relay.
Do not shut down the old ingestion server as part of that network handoff.
Only port 5000 is the application entry point; do not expose database, broker
or index ports.

## Service locations

Dell:

- `/srv/obtv-data/production/compose.json`
- `/srv/obtv-data/production/backup`
- `obtv-production.service`
- `obtv-production-storage.service`
- `obtv-dell-preview-inference.service` — retained name, now also used by
  production for the restricted H100 relay.

GPU:

- `/etc/obtv-dell-production/compose.json`
- `obtv-production-gpu.service`
- `obtv-dell-production-storage.service`
- `obtv-dell-production-tunnel.service`

Old ingestion host:

- `/etc/obtv-main-ingest/compose.json`
- `obtv-main-ingest.service`
- `obtv-main-ingest-tunnel.service`
- One CPU consumer for `ingest,cpu-ingest`; two GPU consumers for `gpu-ingest`.
- No embedded beat, catalog runner, watcher, local database, broker or index.
- The Dell CPU consumer uses only `cpu`; interactive GPU consumers remain on
  the new GPU host's `gpu,gpu-interactive` queues.
- The catalog runner uses `obtv-catalog:production-2026`, which preserves the
  original role-specific scope code and audited CSV. Merely setting the scope
  environment variable on the generic API image does not enforce the scope.

## Post-NPM ingestion verification

The previous remote-model failure pause was acknowledged after successful real
generation probes. The migrated catalog image was corrected to preserve its
2026-only scope, then production services were restarted once. Intake resumed
with the existing oldest-first scope and two-asset in-flight limit.

Two real assets, `HD-MNTG2606` and `HD-PMC0657R`, entered processing. Proxy/audio
preparation succeeded, and the old host was observed executing transcription
and scene detection. The catalog heartbeat was fresh, its pause was cleared,
and the latest admission had no errors. Both assets were still processing at
verification; this is not a claim that their complete analysis had finished.

The only running containers on the old host are its three ingestion workers.
Public API health passed after the old relay was stopped.

Runtime configuration files contain credentials and must remain root-only.
Do not paste or publish their contents.

## Verification completed

- Final database counts matched: 11,072 media assets, 11 users, 176 projects
  and 1,746,992 transcript rows, before the labelled migration canary was added.
- Source backups passed SHA-256 verification after DAC transfer.
- Exact restored search-index counts and real vector lookups passed.
- Login/session/logout passed both directly and through public HTTPS.
- Filename, transcript and visual searches passed.
- Hour-long playback and seeking passed.
- A real Dell-to-GPU Spanish dubbing job succeeded, and its output was playable
  through the Dell API. This is not certification of full-hour dubbing quality.
- Curator client-credential authentication and H100 completion passed.
- SendGrid sandbox validation passed; no actual test email was sent.
- CPU, remote-inference and both GPU workers answered.

## Recovery precautions

The Dell has accepted new writes. **Do not switch users back to the old
database as a rollback**: it would omit those writes. Quiesce the current
application, preserve fresh backups, and reconcile authoritative data before
any recovery switch.

The old primary's frozen backup/configuration directory is
`/opt/obtv-preflight/final-migration-20261113`. Preserve it and the old volumes
until recovery retention is explicitly decided.

Short functional and five-user concurrency checks are not sustained capacity
certification. Off-server recurring backups and a controlled, sustained load
and reboot rehearsal remain appropriate follow-up work.
