# Mobster backend

This is the Mobster-owned API package. It brings the existing Neon-backed media
catalogue, discovery feed, creator uploads, social publishing, moderation, private
media delivery and recommendation engine into the Mobster repository.

## Runtime

- Host: Render web service, Python/Gunicorn.
- Database: existing Neon project (currently named `FluxHub`), production branch.
- Storage: existing private Neon bucket `fluxhub-private`; existing object keys are
  retained to avoid breaking stored media references.
- Identity: Firebase Authentication project `mobster-cac5b`. The API verifies
  Firebase ID-token signatures and project claims, then maps the verified Firebase
  UID to a stable Mobster account UUID in `mobster_firebase_identity`.
- Android sends Firebase ID tokens. The server never trusts a client-supplied UID
  or account UUID.

Historical SQL table names `fluxhub_*` are retained as an internal compatibility
layer for already-migrated production data. They are not public product names.
Do not rename or drop these tables during this migration.

## Environment

Required:
- `DATABASE_URL`: Neon PostgreSQL runtime connection.
- `FIREBASE_PROJECT_ID=mobster-cac5b`.
- `MOBSTER_CURSOR_SECRET_HEX`: at least 32 random bytes encoded as hex.
- `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_ENDPOINT_URL_S3`,
  `AWS_REGION`, and `MOBSTER_STORAGE_BUCKET=fluxhub-private`.

Optional:
- `MOBSTER_APPLY_MIGRATIONS=true` and `MOBSTER_MIGRATION_DATABASE_URL` for a
  controlled one-time migration run. Leave disabled during normal service starts.

## Routes

- `GET /health`: process liveness.
- `GET /ready`: database and private object-storage readiness.
- `POST /v1/me/account-profile`: resolves the Firebase-linked Mobster account
  immediately after sign-in.
- `GET /v1/topics`, `GET /v1/feed`, `POST /v1/feed/events`,
  `GET /v1/feed/feedback`: discovery feed and bounded feedback.
- `POST /v1/uploads`, `POST /v1/uploads/{uploadId}/finalize`,
  `GET /v1/me/uploads`: private upload sessions and finalization.
- `GET /v1/catalogue/assets/{contentId}`,
  `POST /v1/catalogue/assets/{contentId}/rights-declarations`,
  `POST /v1/catalogue/assets/{contentId}/publish`: creator asset lifecycle.
- `POST /v1/social/posts` and moderation/rights-review routes: social publishing
  and independent review.

## Deployment boundary

Creator publication is fail-closed. The source includes a separate ClamAV/FFprobe
outbox worker, but no production worker is assumed to be running. Until a trusted
worker processes scan and metadata jobs, newly uploaded media must remain private
and non-publishable. Never fake a clean scan or bypass rights, safety, moderation
or availability gates.

The API migration is complete only after `/ready` passes, the authenticated
account-profile route is verified, and Android uses the Mobster API URL for the
migrated route.

## Native posts and client playback

Apply migration `060_native_posts.sql` with the existing migration runner before
deploying this API. It retains the original first attachment for older clients,
adds ordered image IDs and a parent comment ID, and permits feedback on published
catalogue assets. Check `/ready` after deployment.

| Authenticated route | Contract |
| --- | --- |
| `POST /v1/social/posts` | Send an `Idempotency-Key`, `postType`, `body` and `visibility`. For a public gallery send 1–10 distinct, already published image UUIDs in `attachmentContentIds` in display order. A single image, MP3 or video can use `attachmentContentId`. |
| `GET /v1/feed` | Use `surface=home` or `surface=shorts`. Continue the same feed session with the returned opaque cursor. The response includes viewer reactions, author details and visible media IDs. |
| `GET /v1/community/posts/{id}` | Resolve a shared post or catalogue asset with the current viewer's access checks. Share the HTTPS landing path `/post/{id}`. |
| `POST /v1/community/media/{id}` and `POST /v1/community/assets/{id}` | Request a temporary media grant when a post or asset is displayed. Use the post route for the primary attachment and the asset route for additional images. Keep grants out of history, shares and persistent caches. |
| `POST /v1/community/likes` | Send `postId` and one of `reaction` (`like`, `dislike`, `none`), `notInterested` (boolean) or the legacy `liked` boolean. Player library writes to the liked and disliked collections can include `postId` and the stable media reference to update both records atomically. |
| `GET /v1/community/comments` | Send `postId`, optionally `parentId` for a thread and `cursor` for the next page. Reply counts respect moderation and account blocks. |
| `POST /v1/community/comments` | Send `action=create`, a client-generated `commentId`, `postId`, `body` and optionally an approved top-level `parentId` from that post. Reuse the comment UUID for retries. The author sees a pending comment until review. |

Both platform upload finalization and creator storage publication accept optional
`videoMetadata` with integer `width`, `height` and `durationMs`. Use display
dimensions after rotation. Portrait clips up to 180 seconds qualify for Shorts.
Clients without dimensions can still upload ordinary videos.

Android uses the existing discovery bridge to query public indexes concurrently.
It validates Instagram, Facebook and X video routes with the bundled yt-dlp
extractors before ranking them. X uses public syndication. A video must be
accessible without credentials and pass the public media checks. A provider
can disable extraction or embedding. A missing result is never proof of playback.
Direct search and playback can offer the platform's HTTPS embed on user action.
The app keeps platform attribution and requests playable streams on demand.

## Schema release gate — migrations 061–089

Read-only audit (2026-12-15, canonical source `33f4a2d`): the repository contains
89 consecutive migrations. Both the FluxHub production branch and
`mobster-native-migration-rehearsal` record 001–060 with identical ledgers.
All 60 production checksums match the canonical migration bodies under the
existing runner's normalization (including the explicitly permitted legacy 014
digest). No missing historical version, unknown version or unchecked checksum
was found. Versions 061–089 are pending; do not rewrite or mark them applied.

| Versions | Scope |
| --- | --- |
| 061–066 | Comment reactions, attachments, discussion targets and retention |
| 067–073 | Video posters, captions, renditions and HLS |
| 074–075 | Native and external Pulse scopes |
| 076–080 | Realtime journals, producers, scopes, presence and follower notices |
| 081–087 | Notification defaults, push devices/outbox, comment, publication and Live notices |
| 088–089 | External subscriptions and native Music relevance |

The pending files contain constraint/index replacements, trigger definitions and
data backfills. Migration 085 explicitly updates notification preference rows.
Migration 089 requires pg_trgm and defines
`mobster_music_search_tier(text,text,text,boolean)`, currently absent on both
audited branches. Do not enable the new backend on the old schema.

Rehearsal and release procedure:

1. Confirm the intended isolated Neon rehearsal branch, its current ledger and
   a direct, non-pooled migration DSN. Do not print or commit credentials.
2. Run the existing `mobster.migrations.migration_status` against the checked-out
   canonical source. Require no unknown, unchecked or checksum-mismatched
   versions and no out-of-order gap. Do not manually insert ledger records.
3. After explicit approval for the rehearsal target, call the existing
   `apply_migrations` on its dedicated connection. It holds a session advisory
   lock and applies each validated file and ledger record atomically. On failure,
   inspect the actual ledger; previously committed versions remain applied.
4. Require `migration_status` to report ready, expectedVersion=89,
   appliedVersion=89, and empty pending/unknown/unchecked/checksumMismatch lists
   for this source snapshot. Run a second apply and require an empty result.
5. Run database integration and feature smoke tests covering comment threads,
   attachments, media derivatives, Pulse, realtime events and notifications,
   external subscriptions, and Music relevance. Verify account isolation and
   preservation of existing data. Keep external push delivery disabled in
   rehearsal. Validate the pool separately against the intended runtime DSN.
6. Production migration and deployment require separate explicit approval,
   a recovery checkpoint and verification of /ready and authenticated routes.

Audit completed; rehearsal execution, feature smoke tests and production release
are not complete. No schema or data changes were made by this audit.

### Rehearsal result (2026-12-15)

With explicit approval, migrations 061–089 were applied on the existing
`mobster-native-migration-rehearsal` branch only, using four guarded
transactional batches with ledger checks, transaction advisory locks and
checksums calculated from the canonical SQL bodies. The rehearsal ledger now
contains 001–089; all 29 new checksums independently match, and historical
001–060 match the previously audited production ledger. No missing or unknown
versions, unchecked checksums, invalid indexes, unvalidated constraints or
disabled user triggers were observed. Production remains at 060.

Subsequent real PostgreSQL smoke probes passed using synthetic, transactionally
rolled-back fixtures:

- Discussion target creation, attachment-only comment creation and retirement
  after attachment deletion; comment-like notification creation, visibility,
  self-notification rejection and blocked-actor exclusion.
- Follow invalidation staging; publication queue admission, follower-only
  visibility, scheduled-to-trusted-broadcast transition and Live job admission,
  and rejection of ended rooms. The initial probe without a trusted ingest
  receipt correctly did not create a Live job; the corrected probe supplied
  the existing monotonic start receipt.
- Native and external Pulse scopes, participants and 90-second expiry
  constraint; external subscription relationship event; 300 journal emissions
  retaining the latest 256 consecutive events without cross-account leakage.
- Native Music relevance query before/after bounded topic hydration returned
  identical rows with real SQL fixtures: exact title (tier 6) precedes a newer
  partial title (tier 4), and a matching video is excluded.

Post-probe checks confirmed zero synthetic probe accounts/content, nine
existing catalogue rows and the original disabled realtime producer setting.
The probes did not commit test rows or send external notifications; identity
sequences can advance even when a transaction rolls back.

This is database-level validation, not execution of the Python backend
integration suite. No API deployment, device playback, WebSocket transport,
push delivery or pool reuse verification was performed. Production migration
and deployment still require explicit approval and the release gates above.

### Application pool runtime gate

The optional Psycopg pool uses session-level reset (`DISCARD ALL`); Neon
transaction-mode pooler hosts (the `-pooler` suffix) are incompatible with
that session-affinity assumption. When the real application pool is enabled,
the libpq connection-string parser now requires an explicit hostname and
rejects known pooler hosts, indirect service configuration and explicit
host-address overrides. This is a configuration guard, not a proof that an
arbitrary proxy provides session affinity. Keep `MOBSTER_DB_POOL_ENABLED=false`
until the direct rehearsal endpoint passes the real integration tests.
The existing direct-connection fallback is unchanged.

From the repository root in an environment with the runtime dependencies,
set `MOBSTER_TEST_DB_POOL_DSN` to the **direct, disposable rehearsal** database
connection string using a secret environment variable (never commit or log
it). Run:

```sh
python -m unittest discover -s backend/tests -p 'test_db_pool.py' -v
```

Require both real-database tests to run, not skip. They check physical backend
reuse, reset of a committed session GUC and temporary table, rollback of
uncommitted work, 24 requests across four threads with a two-connection cap,
recovery after a failed statement, bounded checkout exhaustion and recovery.
Do not point this test at production.

The exact updated pool source (Git blob
`9578bbc4d544ffd40c2971f2178b99c59a51cc0b`) passed 19 isolated assertions
covering host validation, mocked DSN parser decisions, lazy initialization
under concurrent callers, lease lifecycle, exhaustion and reset invocation.
The pinned Psycopg packages could not be installed in the isolated execution
environment; the real parser and pool integration tests were not executed.
Read-only rehearsal inspection confirmed schema 089 and one current client
connection at the time of the probe (server max_connections 901, not an
application capacity or performance benchmark). No production configuration
or database mutation, deployment, APK build or CI dispatch was performed.

## Optional external video maintenance scheduler

The existing search maintenance worker remains responsible for autonomous
discovery, durable watch jobs and refreshes. A host with only cron capability
can request a bounded wake after the release has passed its gates. The
optional internal route is `POST /internal/video-maintenance`. It is
disabled unless the existing search gateway is enabled and a separate
`MOBSTER_VIDEO_MAINTENANCE_TOKEN_HEX` (64 lowercase random hexadecimal
characters) is provisioned securely on the backend. Never reuse the cursor
secret or account credentials. Send this value as an Authorization Bearer
header over HTTPS, with no query string and no request body. Keep the
scheduler credential in an access-restricted configuration outside all
website document roots, not in a URL, repository, shell command or cron
job listing. Configure one wake every two hours initially once the backend
and least-privilege deployment are verified. A global database reservation
permits at most one accepted scheduled wake per hour. 202 means scheduled,
not completed; 429 means cooldown, 503 means unavailable. Do not use
health requests to keep a sleeping free hosting service awake, or treat
this trigger as a persistent Rust hosting solution. Monitor the worker's
actual durable queue progress and search results. No new search engine,
duplicate index, or manual indexing is required.
