# TeraBox creator storage

**Release status — disabled by default, live provider validation outstanding.** Mobster has a TeraBox Open Platform adapter, Android client and PostgreSQL integration tests. The tests simulate TeraBox HTTP responses. The provider documentation site was inaccessible from the development environment. API fields were inferred from the Open Platform portions of a [public third-party client](https://github.com/icecandy-bot/terabox). Confirm each operation with [TeraBox's integration documentation](https://www.terabox.com/integrations/docs) and the registered application before enabling even a pilot. No third-party client is installed or called.

## Data flow

A creator signs in to Mobster normally. In **My uploads → Connect storage → TeraBox**, the creator uses the TeraBox app on a second device to scan a private code and approve access. The backend polls only on authenticated requests from that creator. Android receives a PNG and opaque attempt ID. Each attempt expires within ten minutes. One active TeraBox account may be connected per creator and vice versa.

The backend obtains the subject and regional hosts from token info, encrypts credentials with AES-GCM and serializes refresh under a database row lock. HTTPS requests reject redirects and restrict provider hosts to terabox.com and its subdomains. No browser credentials, account passwords or session cookies are used. An explicit invalid refresh grant clears local credentials. Disconnect cancels pending consent, erases credentials and hides publications. It leaves the files in the creator's account. Revoke the upstream grant in TeraBox as well. Reconnecting does not automatically republish hidden media.

Mobster generates a unique path under the registered app folder. The creator chooses media and attests to rights. Android records the provider, connection ID, upload ID, source URI, SHA-256 and consent in the existing recovery journal. It uploads bounded parts and resumes acknowledged parts after interruption. TeraBox MD5 values are transport checks only. Before publication, Mobster reads the exact file ID and path back, checks length and format, verifies the complete SHA-256 and stores a SHA-256 for each 1 MiB block. The standard catalogue transaction publishes with the existing unscanned policy. Moderator actions, reporting and owner withdrawal remain available.

The shared player receives an encrypted, short-lived Mobster URL. Each GET and HEAD checks the original publication, connection, visibility, blocks, rights and moderation again. A viewer needs no TeraBox login. GET checks the remote identity and verifies every requested block before sending it. A changed block or mismatched file metadata hides the publication. Temporary provider errors fail the request. A provider error without definitive removal evidence can leave a listing visible. A stream already in progress can finish after withdrawal. Each new request requires a valid grant.

**Traffic goes through Mobster.** Open Platform download links may require the creator's bearer token. The backend relays upload and playback bytes so neither the token nor the private link reaches viewers. There is no permanent Mobster media copy. This design supports original quality and single HTTP byte ranges. Adaptive bitrate, public CDN delivery, listener downloads and thumbnail generation are outside this adapter. Do not assume free or unlimited storage, concurrency or bandwidth.

## Deployment prerequisites

1. Confirm device-code authorization, signing, app-only file permissions, API and upload hosts, refresh/revocation responses, quota units, 8 MiB block support, temporary part retention, create-only conflict handling, file IDs, links and 206 responses against the registered app. Check whether the part endpoint returns errno together with md5. Validate rapid upload and duplicate-file behavior. Ambiguous initiation/completion is held for manual reconciliation. Never retry by overwriting a file.
2. Obtain explicit provider approval for third-party playback without viewer login, commercial use including ads, and the proposed delivery volume. Verify actual free-only eligibility, provider-enforced spending controls, request and concurrency limits, and hosting costs. No flag or test constitutes provider approval. Do not activate paid fallback or subscriptions.
3. Rehearse the normal backend migration runner through **050** on a disposable database. Back up and review the production migration ledger separately. Use TLS, redact inbound grant paths and all outbound query strings, disable body logging, and configure app-only storage permissions. Limit request size, timeouts and worker concurrency. A single synchronous worker can stall seeking while a previous stream is open. Load-test concurrent streaming and full-file verification against the deployment's memory, timeout and bandwidth limits before setting any file limit.
4. Configure the following variables on the **backend only**. Use a server secret manager for signing and encryption keys. They must be available to the Python process for local cryptography. A proxy placeholder cannot compute a signature. Never put secrets into the APK, source, logs or chat.

| Variable | Requirement |
| --- | --- |
| MOBSTER_CREATOR_CLOUD_KEY | Dedicated URL-safe base64 encoding of 32 random bytes. Preserve it across restarts and plan rotation. |
| MOBSTER_TERABOX_CLIENT_ID | Registered client ID |
| MOBSTER_TERABOX_CLIENT_SECRET | Registered client secret |
| MOBSTER_TERABOX_PRIVATE_SECRET | Registered private signing secret |
| MOBSTER_TERABOX_APP_ROOT | Assigned app directory under `/From: Other Device/` |
| MOBSTER_TERABOX_ENABLED | Set to `true` only after confirming the consent protocol. By itself this permits connection and quota checks only. |
| MOBSTER_TERABOX_PUBLIC_ORIGIN | Mobster HTTPS origin that serves `/v1`, without a trailing slash |
| MOBSTER_TERABOX_PUBLIC_PLAYBACK_APPROVED | `true` only with permission for anonymous public playback |
| MOBSTER_TERABOX_COMMERCIAL_USE_APPROVED | `true` only with applicable commercial and ad permission |
| MOBSTER_TERABOX_FREE_ONLY_VERIFIED | `true` only with independently verified no-charge controls |
| MOBSTER_TERABOX_APPROVED_SUBJECT_HASHES | Comma-separated lowercase SHA-256 hex digests of UTF-8 provider subject IDs for individually approved accounts. Obtain the subject from the server-verified connection record. Remove eligibility promptly if terms change. |
| MOBSTER_TERABOX_MAX_FILE_BYTES | Positive integer bounded by verified provider and processing limits |
| MOBSTER_TERABOX_DAILY_RELAY_BYTES | Positive global budget in bytes per UTC day across workers |

The budget counts part payloads sent to TeraBox and aligned bytes requested for verification or streaming, including failed or abandoned requests. Playback starts with a single 1 MiB integrity block and fetches subsequent windows of at most 4 MiB only as the response consumer advances. This bounds abandoned seeks and avoids charging an entire open-ended Range up front; full watches still consume relay bandwidth. It excludes framing, metadata, retries outside Mobster and non-TeraBox services. It is **not** a billing guarantee. Capacity preflight subtracts held reservations and limits new files to half the remaining traffic budget. Other transfers can exhaust the budget during an upload. A confirmed completion releases its storage reservation because the provider quota counts the resulting file. Cancellation stops new transfers without deleting cloud files. Reconcile expired, aborted and uncertain sessions against provider evidence before releasing held reservations.

## HTTP contract

All paths below use the existing `/v1` prefix. Control requests require the owner’s Mobster bearer token. Use JSON except for raw chunks.

| Method and path | Request and result |
| --- | --- |
| GET /me/storage/connections | Provider availability and authorized connection IDs |
| POST /me/storage/terabox/connect | Empty object → attemptId, qrPng, intervalSeconds, expiresInSeconds |
| POST /me/storage/terabox/poll | attemptId → pending, expired or authorized with connectionId |
| POST /me/storage/terabox/cancel | attemptId → cancelled |
| POST /me/storage/terabox/preflight | connectionId → availableBytes, effectiveUploadLimitBytes, publicUploadAvailable |
| POST /me/storage/terabox/disconnect | connectionId → revoked locally |
| GET /me/uploads/policy | Existing platform option plus eligible creatorConnections |
| POST /me/storage/uploads | uploadId, connectionId, sizeBytes, mimeType, blockMd5 array in 8 MiB order |
| GET /me/storage/uploads/{id} | State and one-based completedParts |
| POST /me/storage/uploads/{id}/chunk | application/octet-stream, exact Content-Length, one-based X-Part-Number |
| POST /me/storage/uploads/{id}/complete or /abort | Empty object. Completion is private. |
| POST /me/storage/uploads/{id}/publish | title, lowercase sha256 and attested=true |
| GET or HEAD /media/terabox/{grant} | Short-lived feed grant, optional single Range header |

## Verification

Run from the repository root after installing backend requirements. Set `MOBSTER_AUTH_TEST_DATABASE_URL` to a **disposable PostgreSQL instance** for integration coverage. The tests create and remove isolated schemas.

```sh
PYTHONPATH=backend python -m unittest discover -s backend/tests -v
```

Before release, repeat with approved real accounts on Android. Check denial, expiry, cancellation, token rotation, switching accounts, quota exhaustion, interrupted uploads over 100 MiB, backgrounding and restart, replay, wrong hashes, removal, anonymous seeking, playback after grant expiry, moderation, withdrawal and disconnect. Measure egress and latency. Keep live use disabled if any required capability is missing.

## Direct delivery investigation and provider composition

TeraBox's [official integration documentation](https://www.terabox.com/integrations/docs/japanese) describes an OAuth-authorized HLS playlist endpoint with 480p, 720p and 1080p variants and an audio variant. The documented source-file download API still requires account authorization. Do not deliver an OAuth access or refresh token to viewers or substitute an unofficial resolver. An HLS playlist endpoint is not proof of anonymous, commercial or free CDN delivery.

The target architecture is a shared Mobster control plane plus independent provider data planes. Enabling TeraBox must preserve any separately verified existing provider's capacity, transfer and publication adapters. An unsupported provider fails closed rather than switching storage silently.

Before enabling a direct HLS path, use registered test accounts to establish whether provider-issued segment URLs are independently authorized for viewers, their lifetime, supported CDN hosts, renewal behavior, revocation guarantees, permitted advertising and delivery volume. A direct-delivery implementation must validate the playlist and segment origins, never expose owner credentials, recheck publication eligibility when renewing, and account for the fact that transcoded HLS bytes cannot be compared against original-file SHA-256 blocks. Treat direct upload as a separate capability requiring scoped, object-specific grants; never give the creator application broad backend credentials. If these properties cannot be verified, keep the relay pilot bounded and disabled for general public use. The current patch does not implement HLS or change approval flags.

### Internal HLS capability validation

`mobster.terabox_hls_probe.probe(transfer, target, version, media_type, rendition)` is an internal operator-only helper, not an HTTP endpoint. Use a real approved creator connection and its completed, verified upload in a disposable rehearsal environment. It first verifies the original file metadata, then requests only the documented rendition playlist. A strict parser accepts a limited unencrypted VOD subset on the documented CDN host, rejects bearer credentials and unknown URI-bearing tags, and returns only rendition, segment count and duration. A successful response still reports `directDeliveryVerified: false`. It never requests the segment URLs or sends them to a viewer. Additional hosts or playlist features require separate review.

Run offline coverage with `PYTHONPATH=backend python -m unittest discover -s backend/tests -p test_terabox_hls_probe.py -v`. Real CDN authorization, expiry and revocation must be proven independently before enabling playback.

### Same-device authorization gate

The [official authorization-code contract](https://www.terabox.com/integrations/docs/chinese) documents a registered application URL scheme and a short-lived single-use code. The publicly available example does not establish support for an unpredictable returned state, PKCE or a verified HTTPS callback. Do not implement a code-only custom-scheme callback or silently connect an unbound creator account. Ask the provider to confirm an attempt-bound, interception-resistant redirect protocol for the registered application. Retain the existing device-code flow until that protocol is established; do not use an embedded credential form or session cookies.

### Continuous public playback

Standalone public catalogue media now uses a stable, encrypted, revocable media reference rather than a time-limited playback session. Every GET or HEAD rechecks the current publication, moderation, creator connection, exact upload identity and applicable viewer blocks before returning media bytes. No two-hour cutoff, redirect renewal or user login is needed just because time has elapsed. Withdrawal, disconnect, block and integrity failure remain enforceable. A previously issued bounded grant can upgrade while its original deadline is still valid.

This reference is not a Mobster account session or a TeraBox access token. It is replayable for public media only; restricted social grants keep short expiry. Provider OAuth access tokens continue to refresh server-side where supported, and a genuinely revoked provider authorization still requires creator consent. No credentials are sent to viewers. Key rotation may require resolving a fresh reference. Verify Media3 playback, seeking and account switching on a real device before enabling production. Provider quotas and spending controls remain enforced.
