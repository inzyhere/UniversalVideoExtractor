# Autonomous video search release gate

The current repair reuses the existing search gateway, PostgreSQL index and
demand worker. It sends a bounded, submitted search phrase (not account
identity/history) to discovery providers. Private markers and unrelated numeric
identifiers remain rejected; the filter is heuristic, not a privacy guarantee.
Disclose external query processing to users before enabling in production.

PeerTube is an initial automatic-admission lane: Sepia provides candidate
metadata, then the original instance's public API must independently confirm
identity, local/public/published status, eligible open license, non-NSFW flag,
duration and thumbnail. DNS-pinned HTTPS, robots rules, no redirects and
existing bounds remain enforced. These are provider-screening signals, not
human content review or proof of family suitability. The existing general
projection admits this distinct 24-hour evidence class; operator decisions
and origin revocation take precedence. Product safety review of this evidence
policy is required before deployment. No stream or download grants are issued.

Other discovery providers (including Google where authorized) still supply
hints; their automatic publisher eligibility and indexing are not finished.
Google full-index access is not provided by an indexing API. No paid
provider is enabled by this change. Existing disabled crawler origins remain
disabled; no blanket enable or manual index seed is applied.

On an empty first page the gateway allows a bounded three-second wait for
discovery then rereads committed eligible records; cache hits do not wait.
Longer discovery remains asynchronous within the backend. Progressive Android
refresh behavior and real response latency still require end-to-end testing.

Release: run full backend and disposable PostgreSQL tests, verify migration
090 against rehearsal and production ledger, review external query privacy
and provider safety policy, verify real public search results using
verify_live_video_search.py, then merge/deploy. Nonempty structural results
alone do not prove relevance, availability or rights. Do not deploy merely
because HTTP status is 200. No APK build, GitHub Actions or paid service.

## Owner-mandated implementation order

1. Replace manual per-publisher admission bottlenecks with automated policy-based eligibility.
2. Trigger live discovery when local coverage is insufficient.
3. Return verified results progressively while indexing eligible public video metadata concurrently.
4. Integrate authorized public discovery sources (Google where sustainable authorized access exists, public video APIs, Common Crawl and public publisher data) within hard zero-cost limits.
5. Verify actual relevant video results and failure paths, not just HTTP 200.
6. Verify schema against rehearsal and production, merge the tested PR into the canonical branch, then deploy and verify production.

No manual indexing or hardcoded query-specific seeds; no duplicate search engine.
No paid services, GitHub Actions or APK build during this repair.
Google Custom Search JSON API is scheduled to discontinue January 1, 2027
(https://developers.google.com/custom-search/v1/overview). Do not make it a
required service or claim access to Google's complete index.

## Evidence and commit discipline

Before each change inspect canonical source, relevant docs, logs and schema.
Use the existing PR and avoid unrelated or overlapping changes. Each commit
must describe what actually changed; distinguish source implementation,
static checks, executed tests, integration verification and deployed behavior.
Never invent commit IDs, counts, successful tests, database writes, live
results, provider access or deployment status. Record exact commands/checks
and observed failures; mark unexecuted tests explicitly. Do not call search
fixed until representative real queries return relevant verified results.
Never claim a background task continued when no task was running.

## Discovery URL correctness checkpoint

The web provider adapter previously rejected standard YouTube watch URLs
because the frontier rejected every query string. Normalize watch, short and
short-link identities, remove known tracking keys, reject duplicate IDs,
playlist/search navigation and arbitrary parameters. These are discovery
hints only; no provider permission or safety decision is granted.

Verification: the new canonicalization module was copied into an isolated
Python environment and its Git blob hash matched the repository:
acea22562f58dc6554a04c2d425d070291191d0c.
19 direct assertions passed (six accepted and thirteen rejected inputs).
Full integration tests were added but not executed. A direct git ls-remote
attempt failed with "Could not resolve host: github.com".
No live Google or publisher retrieval, migration, merge or deploy was run.

## Public watch-page automatic metadata checkpoint

Google, Brave and Tavily hints now have a bounded direct validation path
using the existing watch observer (robots, DNS pinning, HTTPS, no redirect,
primary video metadata and free-access requirements). The video must carry
an explicit recognized Creative Commons reuse declaration. Such a declaration
is publisher-supplied evidence, not independent proof of ownership.
Recheck relevance on the observed title. At most two web candidates are
attempted per demand, and only a current demand lease can commit metadata.

An eligible new publisher's metadata can be indexed without a manual crawler
grant. Unknown origins are not automatically trusted as editorial authorities.
No general-audience review is created, existing reviewed records are preserved,
disabled origins remain disabled. The production safe-only serving view therefore
does not expose these unreviewed records. Automatic general-audience admission,
renewal, provider availability and real query coverage remain unresolved.

Executed in this checkpoint: both new persistence SQL statements were planned
using EXPLAIN against Neon rehearsal; no rows were written. View column order
was read and matches migration 090's proposed projection. Direct git ls-remote
failed with "Could not resolve host: github.com". Regression tests were added
but not executed. No production mutation, migration application, merge or deploy.

## Provider evidence renewal checkpoint

Previously admitted PeerTube metadata expires after 24 hours; demand-only
refresh could leave results unavailable after that interval. The existing
maintenance executor now schedules bounded renewal using the original
same-origin API identity. Existing shared provider budgets coordinate a
global one-per-minute attempt and a per-item two-hour cooldown. Failed
verification never extends admission, and an observation/decision change
during network fetch prevents a stale renewal from committing. The shortlist
excludes disabled origins and recently attempted records. This initial
capacity is intentionally limited and is not a large-scale refresh guarantee.

Discovery also reranks independently observed PeerTube titles, and active
discovery is marked partial in the response. Unreviewed generic web metadata
remains outside the public general-audience projection; no universal
automatic safety classifier or Google provider access was established.

Executed verification: git ls-remote failed with DNS resolution error;
all five renewal SQL statements passed read-only EXPLAIN on rehearsal.
Regression tests for identity, renewal expiry and cooldown were added, not run.
No migrations, production writes, deployment or APK build were performed.

## Strict web-provider admission checkpoint

A distinct optional automatic admission path now requires a server-selected
Google (SafeSearch active) or Brave (strict SafeSearch) candidate, successful
original watch-page observation, an explicit recognized open-license
declaration, and publisher metadata declaring both family friendliness and
G/TV-G/TV-Y. Observed title must still match the submitted query.
These signals are automated screening, not proof of family suitability or
a human review. Tavily and unknown providers remain metadata-only.

The common screened-record persistence function preserves unrelated existing
reviews and blocks. The still-unapplied migration 090 extends disabled-origin
revocation to the new evidence source. Screened records expire after 24 hours;
this lane can renew through subsequent discovery, not the PeerTube renewal
worker. Set MOBSTER_WEB_STRICT_ADMISSION=true only after provider access,
privacy disclosure, safety-policy review and integration tests are verified.
It defaults off; no provider or deployment configuration was changed.

Google ecosystem alternative research (official documentation): YouTube
Data API has a default 100 search.list calls/day quota, requires source
attribution, and requires non-authorized metadata to be refreshed or deleted
within 30 days. It is not Google's general web index. Do not enable or add
a permanent YouTube metadata corpus without a compliant design, actual
credentials, and quota verification.
https://developers.google.com/youtube/data/determine_quota_cost
https://developers.google.com/youtube/data/reference/rest/v3/search/list
https://developers.google.com/youtube/terms/developer-policies

Executed verification: production ledger max 060, rehearsal max 089, neither
contains 090. Proposed view SELECT and all three shared screened-persistence
statements passed EXPLAIN on rehearsal; no data was written.
Direct git ls-remote failed DNS resolution. Regression tests were added
but not executed. No real search coverage, migration, merge or deploy verified.

## Season-intent correctness and actual local test checkpoint

A season-only request such as "Suits season 1" previously required literal
season tokens in lexical retrieval and could miss titles using S01E06.
The existing ranker now normalizes structured season markers, rejects
mismatched or missing season evidence, and retains exact episode matching.
PostgreSQL retrieves entity terms with matching season_number or NULL
(the latter must pass the strict title ranker). Archive discovery uses
entity terms instead of requiring a particular season spelling.

Executed locally: recovered owner-uploaded source archive at commit
57a9a8c06de81b422e44b2921ce4f1212e6b18d7 and reconstructed the relevant
current modules. Git blob hashes matched the PR for video_search.py,
video_index.py, video_provider_discovery.py, search_gateway.py and the
new season test. Ran:

    python -m unittest backend.tests.test_video_season_intent backend.tests.test_video_search backend.tests.test_video_provider_discovery backend.tests.test_video_sitemap_crawler -q

37 focused tests passed, including 3 new season tests. This is not a
full-current-checkout integration test; the remainder of the archive
was not fully synchronized. The new season SQL SELECT also passed
EXPLAIN on Neon rehearsal. No rows written.

Actual connectivity attempts from this runtime to GitHub, Sepia, Internet
Archive and the production Render health endpoint failed DNS resolution.
This does not establish production provider failure or success.
No full backend suite, live result verification, migration, merge or deploy.

## Release verification checkpoint

The smoke probe now polls pending/partial empty responses within a bounded
budget, reports observed titles and elapsed time, and rejects missing or
duplicate video identities and non-video responses. A passing smoke probe
still does not establish playback, rights or semantic relevance.

Executed on the recovered source archive with selected current modules:
- 37 previously focused tests rerun, all passed.
- 52 additional tests passed across search cursor, gateway, evaluation,
  query expansion, index, corpus, personalization and safety review.
  These do not constitute a full current branch test.
- Four new smoke-probe fixture tests passed, with the script and test
  Git blob hashes matching the PR (6b1b2f66376f17f04b8ec7baea8c8ef3fe6eb914
  and b9929cbf2bebbaab7a2ca9adf30198396026c687).
- All five actual API probes failed with URLError from this runtime.
  DNS checks for GitHub, Sepia, Archive and Render failed with gaierror -3.
  Local psycopg, pgserver and wordfreq are unavailable.
- Render's current live revision is 9b41ee903e342a23cb2805fb506396c38244b356.
  Production: migration 060, 247 indexed, zero general-visible records.
  Rehearsal: migration 089, 884 indexed, zero general-visible records.

The next release gate is a fresh checkout in an environment with network
access and backend dependencies, including PostgreSQL integration tests.
Do not equate fixture success with live discovery. No migration was applied,
no merge/deploy occurred, no paid providers or APK/CI were initiated.

## Migration rehearsal checkpoint

Verified checksums 001–060 using the owner-uploaded archive at
57a9a8c06de81b422e44b2921ce4f1212e6b18d7, the migration runner's
canonicalization (including the accepted legacy 014 checksum), and both
Neon ledgers. Aggregate SHA-256 matches:
2f6c4958b5082df3230af82350867605b252a1bfe633df9e7015e8e8f03f7ed4.
GitHub comparison shows no changed historical migrations 001–060.
Fetched exact GitHub migrations 061–089 and compared canonical SQL hashes
with rehearsal's ledger using read-only PostgreSQL SHA-256 queries:
29/29 match.

Applied migration 090 ONLY on mobster-native-migration-rehearsal
(br-shiny-sea-bdh25l2g), using one transaction with the same migration
advisory lock key, expected ledger guard, exact GitHub SQL, and ledger
insertion. Recorded canonical checksum:
ca8e26af4d696bc5bc9a66e2e56372d43e5d3a0364ce60c1bc930cd9d77ee995.
Separate readback confirmed 90 applied versions and the new view revocation
condition. Production remains at 060 with no migration 090 entry.
Both serving views currently have zero visible videos; migration success
does not establish search coverage.

Current runtime's git ls-remote failed DNS resolution; psycopg, pgserver,
and wordfreq are missing. Full branch runtime tests and provider connectivity
are not established. No merge, production migration, deploy, APK or CI run.
Migration 090 is now immutable; any further schema changes must use a new
version rather than edit its applied SQL.

## Rehearsal admission lifecycle and network checkpoint

Executed actual PostgreSQL statements, not just EXPLAIN, in a single
transaction on rehearsal using temporary copies of the three affected
tables (LIKE INCLUDING ALL, ON COMMIT DROP). The admission statements were
extracted from the current provider-admission module and the serving
projection from the applied 090 migration, with temporary-table qualifiers
and synthetic test parameters. This checks SQL behavior and copied
constraints; it is not a Python/psycopg integration test or a full foreign-key
schema test.

Observed visibility counts: metadata-only 0, screened 1, disabled origin 0,
re-enabled origin 1, blocked 0, expired 0. Attempted screened upsert against
the blocked review returned zero rows. All seven expectations met.
Separate readback: rehearsal migration 090, 884 real indexed records,
zero general-visible records, zero persisted fixture records.

Executed four existing provider-admission unit tests on the recovered local
source snapshot. The test file Git blob matches the PR
(7842c87d8d8ee2f5a443e77ca7e07485231b67a5); the exercised
verify_peer and peer_refresh_hint function bodies were compared to the
current GitHub source by length and FNV-1a fingerprint
(2615/9c978c27 and 812/7f4d8ab7). All four passed. The local admission module
contains only extracted sections, so this is not full-module or full-branch
verification.

Git ls-remote still fails with DNS resolution; local psycopg, pgserver,
and wordfreq absent. Public health and provider endpoint attempts through
the separate web retrieval path also returned inaccessible. No conclusion
about production provider reachability can be drawn from these failures.
No new provider authorization, production writes, merge, deployment, APK,
CI or paid services. Next required evidence is a full current checkout
and actual provider search from a network-capable environment.

## Owner Termux runtime checkpoint

Owner-provided mobster-runtime-verification.log records fresh checkout
84506de73f4d510ddc00bd868279ba230502175c, Python 3.14.10, PostgreSQL 18.7.
47 focused tests ran in 10.444 seconds: 46 passed, one error, no skips.
All 11 DurableTests passed using native PostgreSQL, including local migration
initialization and idempotency, and all four provider admission and three
season-intent tests passed. The smoke suite did not run because the shell
stopped on the failing test.

The error was a return-contract mismatch in inspect_public_watch: missing
open-license evidence or absent observation returned None instead of
(None, None), causing a TypeError in both tuple-unpacking callers.
Corrected in c39ff7e583337292d83f89461d7ca0fc37629d07 and verified by
GitHub file readback. Existing failing regression remains in place.
The corrected full focused suite has not yet been rerun.
The separate Android native-error log shows Linux glibc shared-library
requirements in Conscrypt/Robolectric on Android's Bionic runtime.
That is separate from Python search testing. No Android test fix or
successful Android runtime test is claimed here.
No production migration, merge, deploy, APK build, or paid service.

## Owner Termux regression rerun

Owner-provided terminal output confirms checkout
e168c7986470ae32b6b76a226bef61728430002e.
All 47 focused tests passed in 9.013 seconds; all four progressive smoke
fixture tests passed in 0.004 seconds (51 total, no failures/errors/skips
reported). This includes 11 native PostgreSQL DurableTests and the formerly
failing missing-license regression. The simulated TimeoutError warning
in the concurrent demand test is expected and the test passed.
The full backend suite and actual external-provider search have not yet
been run on this checkout. No production mutation or deployment verified.

## Global open-web architecture correction

Owner requires independent global, updated video search, not a closed set
of media provider catalogues. Google-inspired stages are discover, crawl,
validate, index, recrawl and serve; demand discovery supplements rather than
replaces a continuously maintained corpus. See:
- https://developers.google.com/search/docs/fundamentals/how-search-works
- https://developers.google.com/search/docs/appearance/video
- https://www.commoncrawl.org/get-started
- https://www.commoncrawl.org/url-index

Owner's real Termux run at db6d0c8: ten successful provider lookups,
two of five queries with results, four automatically indexed and visible
videos. Archive supplied 81 relevant hints but no indexed records. The
result is a failed coverage gate, not a successful release.

First independent bootstrap implementation: video_open_web.py samples a
bounded prefix of a rotating WAT file from the latest Common Crawl release
and extracts watch-shaped page URLs and anchor links across origins.
Reuses existing verifier, persistence, background executor and shared
PostgreSQL budget. It writes only independently verified metadata; no
automatic editorial grant or public safety classification. Off by default
(MOBSTER_OPEN_WEB_DISCOVERY); one reservation every six hours, at most two
origin validations per reservation. This is a small feasibility stage,
not a comprehensive crawl, keyword search over Common Crawl, or an
always-on global index. Three new fixture tests are committed but unrun.
No live snapshot run or production deployment yet.

Required next: measure live open-web seed extraction and indexing,
implement scalable resumable URL frontier and freshness scheduling using
existing infrastructure rather than a parallel search engine, improve
generic watch-page discovery, establish automated independent safety
evidence and authorized broad keyword discovery. Keep query intent,
video-only results, rights, robots/opt-out, zero-spend, and existing
block/revocation constraints. Google Custom Search JSON API is scheduled
to discontinue January 1, 2027; do not depend on it as the permanent
global index. Do not describe provider catalogue aggregation or a tiny
snapshot sample as global coverage. Release acceptance is relevant real
results across multiple languages, domains and fresh topics, measured
latency, recrawl/withdrawal and full regression verification.

## Docs-first global discovery checkpoint

Binding owner development order is now in docs/MOBSTER_GLOBAL_SEARCH_ROADMAP.md
and referenced by root AGENTS.md. Read it before future implementation.
Audited existing search release/replacement docs, Rust crawl-round and ingestion
interfaces, the CDX discovery probe and the current WAT sampler/maintenance
path. Existing durable frontier and index must be reused.

Stage 1: extracted shared snapshot_candidates() from the WAT implementation
and wired --wat-only into the existing verify_video_discovery.py diagnostics
and optional seed-file export. No new persistent crawler or index. This probe
only retrieves Common Crawl metadata and produces URL candidates; it does not
fetch publisher pages or write database records. Added a shared acquisition
fixture test. Current source files and commits were verified by GitHub
readback; tests and live WAT sampling have not been executed in this checkpoint.
To reproduce on Termux from the PR checkout:
    PYTHONPATH="$PWD:$PWD/backend" python -m unittest backend.tests.test_video_open_web -v
    PYTHONPATH="$PWD:$PWD/backend" python search-engine/tools/verify_video_discovery.py --wat-only
No merge/deployment, production changes or APK/CI activity. Stage 1 remains
in progress pending real seed yield and domain diversity evidence.

## Stage 1 host-diversity checkpoint

Before this change read AGENTS.md, MOBSTER_GLOBAL_SEARCH_ROADMAP.md,
the relevant replacement/release documentation, current WAT source and
tests; compared canonical HEAD 82857c21 with the active PR (77 commits
ahead, zero behind after implementation). The last actual live evidence
remains 2/5 successful queries, not a verified global corpus.

The WAT sampler previously stopped as soon as it encountered enough URLs,
so a single site could fill the entire sample. Now it scans within the
same 16 MiB expansion limit, collects at most 128 exact hosts and four
distinct candidates per host, and returns round-robin across hosts.
Candidate output is bounded at 1–128 (default 32). Exact-host fairness is
not registered-domain fairness. No change to public serving eligibility,
crawl permission, or existing index/queue contracts.

Source reference: https://www.commoncrawl.org/get-started
and https://github.com/commoncrawl/cc-pyspark/blob/main/wat_extract_links.py.
Added a regression fixture for host skew and invalid candidate budgets.
Five isolated assertions passed on the copied updated extraction function
using the recovered snapshot's watch-target validator and canonical URL
helper; not an exact full current-module or full-branch test. Fresh git
ls-remote failed DNS resolution in the current runtime. Live WAT retrieval
and the complete fixture suite must be run in the network-capable Termux
checkout before Stage 1 can be closed. No new database schema, production
writes, paid services, APK build, CI, merge or deployment.

## Owner live independent discovery checkpoint

Owner Termux output at 7c666a0c1afdfcacc59d499922039c6510e7f02b:
34 focused tests passed in 9.632 seconds, including all five open-web
tests, seven provider admission tests, and 22 demand/watch tests.
The concurrent demand timeout warning is simulated and expected.
The actual --wat-only probe returned six candidate URLs across three
distinct exact hosts in 8.53 seconds and wrote a fresh local seed file.
No provider catalogue lookup, live publisher crawl, index write or database
application was performed by this probe. This establishes independent
snapshot discovery feasibility, not global search coverage.

Docs-first review also examined the existing Rust main, frontier, crawler
and Cargo entry points and Python crawl-round/ingestion interfaces.
The Rust frontier already has durable leases, origin scheduling, robots
cache, requeue of stale observations and cross-domain link handling.
Use that path for the next candidate validation run; do not create a
second durable crawler. The seed file remains on the owner's Termux
device and its publisher URLs have not been supplied or reviewed here.
Inventory the actual discovered origins, verify crawl scope, then run
the existing bounded ingestion path on reviewed candidates with a
disposable/reusable dedicated crawler directory and dry-run snapshot
validation. The six candidates are not hardcoded results or permission
to crawl. Production remains unchanged.

## WAT inventory — URL shape false positives

Owner provided six actual candidate URLs from the previous WAT probe:
four ESPN basketball recruiting/player profiles, one library /video/
landing page, and one canonical YouTube watch URL. Only the latter is
a plausible individual video from URL evidence alone, not a verified
video or permission to crawl. The sample thus had five obvious
non-watch hints. Do not treat its three hosts as three video publishers.

Docs-first audit examined AGENTS.md, global roadmap, replacement and
release documentation, shared watch_page/target classifiers, WAT
extractor and relevant test/index/frontier paths. Root cause: a bare
player path segment or a terminal video category satisfied _WATCH_PATH.
The shared Python watch classifier now requires an item after the
video-shaped segment and no longer treats player alone as a video hint.
Explicit YouTube watch identities, numeric Vimeo and YouTube shortlink
shapes remain accepted. No provider allowlist was added; this is still
a heuristic, not independent primary-video evidence. This correction
may reduce recall for genuine nonstandard URLs; assess metadata-led
discovery before broadening it.

Code d244a8e, regression test 0ee421a. Reconstructed the updated
video_search.py from the recovered local file whose prior Git blob was
716b295d5379ca1a88ad19e34b4c41d9fc147cad; updated file matches GitHub
blob a530aecb3a43fdbd55cb411f89143d2490fa530e exactly. Executed 16
direct classifier assertions (including all six owner candidates) and
32 existing search/season/index tests on this partial local snapshot;
all passed. Newly committed test file and complete current branch
integration suite not yet executed. Fresh git ls-remote failed DNS
resolution. Repeat live WAT sampling and measure precision before
publisher validation; do not automatically authorize the discovered hosts.
No schema/production change, deployment, APK, CI or paid services.

## Stage 1 metadata-led discovery checkpoint

Reviewed AGENTS.md, the global roadmap, the relevant search replacement
and release documentation, WAT extraction, watch validation and existing
tests before editing. The prior owner inventory demonstrated URL-shape
false positives; conversely real video pages may have unconventional paths.

WAT HTML-Metadata.Head.Metas now supplies an additional discovery signal
for such pages. Require an unambiguous video Open Graph type, public
HTTPS video and image references, a bounded public page path and no
recognized archival opt-out meta directive. These archived declarations
are hints, not current page observations, verified structured VideoObject
evidence, safety decisions or rights grants. The seed export can include
these nonstandard URLs for the existing Rust crawler; the direct Python
watch validation path retains its existing target restriction.
No video or image payload is fetched by the metadata hint classifier.
Reference: https://github.com/commoncrawl/cc-pyspark/blob/main/wat_extract_links.py
and https://www.commoncrawl.org/get-started.

Implementation 561c3bb and regression fixture 48599cc pushed. New tests
not executed; live metadata-led candidate yield and downstream Rust
classification/export compatibility remain unverified. No global
coverage claim, new crawler, schema change, merge or production deploy.

## Stage 2 preparation — existing Rust classifier reconciliation

Audited AGENTS.md, global roadmap, search replacement/release docs,
Rust primary-video classification, WARC ingestion, Tantivy export,
Cargo configuration and existing Python snapshot importer. Canonical
HEAD 82857c21 and repair branch were compared before edits (85 ahead,
zero behind). The Rust classifier already supports unconventional paths
when explicit video Open Graph metadata is present, and the snapshot
importer does not require a watch-shaped path. No new crawler or importer
is needed. The shared primary marker remains unchanged.

The Rust fallback still treated any player segment and bare video
directory as watch evidence, which contradicted the recent Python
correction. Existing classifier now requires item-shaped paths, retains
explicit video metadata and canonical YouTube watch hints, and rejects
contradictory non-video Open Graph page types. This is conservative and
may exclude some valid pages with generic Open Graph page types.
Source change f594feb, regression e06da0e. GitHub readback confirmed
updated source and test. No compilation or runtime test was executed:
cargo/rustc are absent here and git ls-remote failed DNS resolution.
Run the existing Rust tests and Python discovery tests on Termux.
A passing primary classification is not a general-audience review,
playback authorization or proof of broad coverage. Stage 1 still needs
the revised sampler live retest; Stage 2 is preparation, not completed.
No production writes, schema changes, deployment, APK or CI.

## Stage 2 — persistent worker WAT integration

Docs-first audit reviewed AGENTS.md, global roadmap, replacement and release
docs, existing video_worker.py, video_lifecycle.py, video_discovery_cycle.py,
video_ingestion.py and video_crawl_round.py, including current fixture tests.
The existing worker already supervises the persistent Rust frontier and
publisher registry; a new daemon or crawler is unnecessary.

Opt-in --wat on the lifecycle/worker now uses the shared WAT sampler,
persists a bounded pending batch atomically, and retains URLs until the
existing Rust seed acknowledgements confirm queue admission. Deferred
origins remain pending. New acquisition is due after six hours; a source
failure backs off for 30 minutes without discarding existing crawler work.
Metadata-led nonstandard URLs enter the existing balanced seed path.
--no-federated on the worker permits a WAT-only discovery lane (existing
publisher sitemaps and observed-link work still run). Existing defaults,
scope expansion limits, crawl policy, local-only mode, and publication
controls are preserved. Queue admission is not video verification or
public safety approval. A permanently unacknowledged URL can hold the next
WAT batch; retry/retirement policy and real Rust acknowledgements remain
integration verification tasks.

Executed locally on the recovered source archive with all six changed
Python source/test files reconstructed to match GitHub blob hashes:
video_lifecycle 817a90ce, video_worker ac34a6a4, video_discovery_cycle
5106224e, test_video_lifecycle 5d647962, test_video_worker 7a3a0928,
test_video_discovery_cycle 30ed7f31. The prior shared video_search module
also matched a530aecb. Command:
    PYTHONPATH="$PWD:$PWD/backend:$PWD/search-engine/tools" python -m unittest test_video_lifecycle test_video_worker test_video_discovery_cycle -q
26 tests passed in 0.147 seconds, including five new tests covering
checkpoint recovery, cooldown, failure isolation, partial acknowledgement
and independent worker configuration. These are focused fixture tests on
a partial reconstructed checkout, not live WAT-to-Rust verification.
Fresh git ls-remote failed DNS; cargo unavailable. No supervisor started,
no production DB mutation, migration, APK, CI, merge or deployment.
Next: fresh Termux checkout, run focused Python and Rust tests, then
bounded local-only worker cycle with WAT and no federated catalogue.

## Stage 2 pending-discovery starvation repair

Docs-first review covered AGENTS.md, the global roadmap, search replacement
and release docs, the lifecycle, existing crawl cycle and snapshot importer.
The existing lifecycle already supports idempotent automatic projection
and pending-publication recovery; do not add another indexing pipeline.
A pending WAT hint that the Rust frontier never accepts could indefinitely
block the next snapshot sample. The lifecycle now retires unacknowledged
discovery hints after 24 hours, logs their count, and allows a fresh batch.
Legacy version-one checkpoints remain readable. This does not delete,
reset or expire any jobs already accepted by the Rust durable frontier.
The 24-hour limit is a bounded discovery policy, not a video freshness
guarantee; legitimate deferred hints can be rediscovered later.

Code 930b555 and regression 3fb6c24. Locally patched the previously
reconstructed checkout and verified exact Git blob hashes of both edited
files: d125290ff3a711fda7cf5f64e97968041cd95d96 and
08e5dddceae07969e6da0788c19ace415da9290b. Executed:
    PYTHONPATH="$PWD:$PWD/backend:$PWD/search-engine/tools" python -m unittest test_video_lifecycle test_video_worker test_video_discovery_cycle -q
27 tests passed in 0.204 seconds, including the new expiry/legacy test.
Git ls-remote failed DNS resolution; cargo was not present. Full checkout,
live WAT-to-Rust validation and current serving coverage remain unverified.
No production write, schema change, merge, deployment, APK or CI.
Do not advance to a new indexing architecture before the real worker cycle
and Rust regression gate are exercised.

## Owner native regression verification — 29ec9f6

Owner Termux log (2026-12-16) confirms exact tested commit
29ec9f6196634a3bf2d4a9aa3523e3201d1f236b. Python focused suite:
74 passed in 11.213 seconds. Rust mobster-search binary test target:
232 passed, zero failed/ignored/filtered, 5.61 seconds test execution.
Compilation completed in 8m19s with seven nonfatal warnings. Rust
toolchain package upgrade downloaded 128 MB; do not repeat package
installation unnecessarily. Revised WAT probe: one candidate, one exact
host, 9.35 seconds, seed file written, indexed=false, database_applied=false.
The actual new URL was not included in the supplied log. One candidate
does not establish improved precision across different snapshot samples.
No real WAT-to-Rust worker cycle or automatic database projection has
been observed. Test-double publication reports are not production writes.

Reviewed roadmap, AGENTS.md, replacement/release docs and current worker
and lifecycle contracts before recording evidence. Next gate: inspect
the new seed inventory and execute the existing bounded local-only
worker on permitted publisher scope; retain no production DSN or paid
services. Do not infer authorization from an archived URL or scrape
YouTube. No runtime implementation change or production deployment.

## Native node build and multi-archive discovery probe

Owner Termux output confirms the mobster-search development binary built
offline in 57.29 seconds with seven nonfatal warnings. The revised
single-file WAT sample was exactly one YouTube watch URL, also present
in the previous sample. No publisher crawl was performed. This is a
coverage bottleneck, not a Rust compilation or indexing error. Do not
crawl YouTube merely because Common Crawl references it.

Reviewed AGENTS.md, roadmap, search replacement/release docs, current
WAT sampler, diagnostic CLI and existing tests. The sampler previously
selected only one WAT file per six-hour window. An explicit diagnostic
budget now allows 1–8 distinct files spread across the same latest
manifest; catalogue and manifest are acquired once. Each sample remains
limited to 2 MiB compressed and 16 MiB expanded, with a combined maximum
128 candidates and four per exact host. Individual archive failures are
isolated, all failures report an error. Default remains one sample,
including deployed worker behavior; larger probe is opt-in only. No
change to publisher authorization, index admission or serving policy.
Code 93ffe95, CLI f688a86, fixture b068b51. New regression and live
multi-archive probe not yet executed. Next owner command is the focused
open-web unit suite followed by --wat-only --wat-samples 8 and seed
inventory. No need to rebuild Rust or reinstall packages for this
Python-only change. No production write, merge or deployment.

## Multi-file live results and WAT frontier authorization

Owner Termux at 59f1645: seven open-web tests passed (0.031 s), the
eight-file WAT probe returned 17 URL hints across six exact hosts in
40.43 s. Counts: Vimeo 4, Amateur Cinema 4, YouTube 4, Internet Archive 3,
Facebook 1, Illinois General Assembly 1. The last is a member profile,
not a plausible video. Generic details-path hint removed from the Python
classifier (434fbf0, regression 12689ac); Archive item hints preserved.
No publisher fetched or record indexed by that probe.

Reviewed AGENTS.md, roadmap, replacement/release docs, WAT sampler,
PostgreSQL watch queue, demand scheduler, Rust ingestion wrapper and
local lifecycle. The backend WAT task now nominates through existing
video_frontier.enqueue (3c0ed3b), which enforces enabled/watch_allowed
origin permissions and existing lease/retry policy; it no longer
directly fetches unregistered publishers. Local lifecycle no longer
promotes a WAT hint itself into permission to crawl (bfb9681); only
current reviewed host-file matches enter its WAT seed lane, and unknown
hints remain pending in the existing checkpoint. Other preexisting
discovery lanes and their provisional scope behavior were not changed.
Regression updates 29340b5 and d9ee348; GitHub source readback verified.
Tests not executed in this turn. Rust generic details fallback remains
to reconcile; no Rust build, database mutation, merge, deployment or CI.
Next actual crawl: use existing video_ingestion.py on the latest WAT
seed file intersected with a previously reviewed exact-host file,
dedicated local data and export directories, bounded seed-only work.
If no reviewed origins intersect, report that rather than inventing a grant.

## Live local crawler gate — zero primary-video yield

Owner log 2026-12-16: reviewed-host-file cycle visited 26 sitemap hosts.
23 reported ok, three unavailable (two TimeoutError, one ValueError).
Only www.lakewoodchurch.com emitted candidates: 300, with 753 remaining.
All 300 seeds acknowledged; three Rust rounds each processed, archived
and indexed 100 HTML documents in 111, 102 and 110 seconds respectively.
Final durable frontier done=300, pending=0, ready=0, failed=0.
All three cumulative primary-video exports and importer eligible counts
were zero; database_applied=false. No claim of successful video indexing.

Reviewed roadmap, AGENTS.md, replacement/release docs, native archive
reader, primary_video_page and html_has_video_metadata gates. The raw
response bodies were not supplied, so the specific rejection reason is
unknown (possible canonical, metadata, thumbnail, page type, or opt-out
constraints). Inspect the existing local crawl.warc.gz offline before
changing admission logic. Do not recrawl those 300 pages, relax safety
policy, or infer publisher permission from discovery. The sample is
single-origin and does not verify global coverage. No source code change,
production write or deployment in this step.

## Offline WARC diagnosis of zero-yield publisher

Owner offline diagnostic on the 300 archived pages: 300 have og:type
website, an og:image field, at least one og:video-prefixed field and an
iframe; zero native video tags and zero detected VideoObject strings.
The first five have the identical generic og:title "Lakewood Church".
The Rust classifier explicitly rejects website OG type. Separately the
Python specific_video_metadata guard rejects titles matching host branding.
The sample does not establish individual video identities or useful titles.
Do not simply relax either guard to manufacture a positive export count.
The presence of an og:video-prefixed field does not prove a valid player URL.
The next useful verification is the existing projection parser against
previously collected nonempty local snapshots, plus a diverse reviewed
publisher crawl if needed. No recrawl of this zero-yield batch, source
code change, production publication or new indexing pipeline.

## Existing real snapshot audit

Owner local audit: continuous-index snapshot 1797287321148910086 contains
760 exported records, 756 parser-eligible, across eight exact domains.
Four PeerTube instances account for 727 (96.2%) of eligible records.
Other domains: TED 20, media.ccc.de 2, YouTube 6, videos-libr.es 1.
The older broad lifecycle snapshot 1797233770939336426 contains 920
exported and 624 parser-eligible; includes unreviewed domains and must
not be blindly published. Counts are cumulative across exports, and
parser eligibility is neither a safety classification nor a playback
or current availability assertion. Prior successful exports establish
that the local pipeline can produce real video metadata, not that the
latest branch passes end-to-end release gates.

Reviewed docs and existing snapshot parser/importer, lifecycle publication
and disposable NativePostgres integration harness. Next exercise the
latest continuous snapshot using the existing exact-host configuration
and a newly initialized Unix-socket-only local PostgreSQL instance.
Import twice and check distinct canonical-key count, observation
timestamps and general-audience view count; do not create synthetic
safety reviews. Expect at most 749 records from the configured eight
hosts after filtering and cross-shard deduplication. No external calls,
production changes, migrations against Neon, or new runtime code in this
checkpoint. Actual projection verification remains pending.

## Real snapshot projection gate passed; serving gate remains closed

Owner Termux output on 2026-12-16: the latest continuous snapshot was
imported twice into a fresh disposable native PostgreSQL instance using
the existing importer and host-file intersection. First import 749 raw
records, second import 749 raw records; general-search view 0 both times.
This verifies persistence and count-level idempotence, not per-row
timestamp equality, real-world relevance, publisher permission or safety.
No production database modification reported. No reason to rebuild Rust
or repeat the same import solely to obtain a larger count.

Reviewed AGENTS, roadmap, replacement/release docs, existing publisher
rating admission, provider admission, watch frontier and search index.
The existing general-audience view requires evidence absent from plain
snapshot imports. Publisher-controlled editorial ratings can be used only
under the existing verified origin grant. PeerTube non-NSFW/open-license
metadata is not independent general-audience review; do not bulk label
these 749 records safe. Existing optional provider-screened paths need
policy review before broad activation. Next engineering gate: automate
evidence collection through the existing durable watch frontier, establish
a defensible general-audience screening policy and measure actual
search-visible results. No new index, fake safety records, source code
change, merge or production deployment in this checkpoint.

## Fair automatic validation backfill

Audited AGENTS, roadmap, replacement/release docs, current demand scan,
watch-frontier queue, observation and editorial grants, and disposable
PostgreSQL tests. Old maintenance selected the newest 128 records
globally, then truncated valid URL hints at 24; high-volume publishers
could repeatedly crowd out smaller ones. The existing frontier now owns
enqueue_indexed: enabled/watch-allowed origins only, fresh metadata,
64 candidates per origin, excludes already queued records and origins
at the 2000-job cap; a bounded 512-row shortlist ordered by backlog
and within-origin rank, then round-robin valid targets up to 24 jobs.
Demand maintenance reuses that helper. No additional worker, queue,
schema or admission policy. Existing per-origin lease, retry and
editorial rating checks still apply. A nonstandard URL rejected by
target() is still not queued; origins with only invalid hints or very
large source registries need further pagination and performance work.
New PostgreSQL regression checks a 40-record origin and one-record
origin, exclusion of disabled/unregistered origins, repeat backfill,
and zero fabricated general-audience decisions. Code a60b1f6,
ea3d66d; test a03742f. Test execution pending. This improves scheduling
of existing genuine evidence collection, not independent audiovisual
moderation, and cannot open the 749-record corpus without valid
evidence and publisher grants. No production change or CI.

## Direct rehearsal readiness verification

The owner requests independent verification rather than repeated Termux
commands. Exact scheduler SELECT from c2ccd76 was executed read-only
against Neon rehearsal: 3 candidates across one origin (including legacy
metadata); a synthetic SELECT-only CTE fixture returned 39 and 1
candidates across two permitted origins, excluding already queued,
stale, disabled, denied and unregistered records. These are SQL checks,
not full Python/PostgreSQL integration tests.

Added opt-in --readiness to existing video_safety_review CLI
(e5b8146), maintaining the existing coverage output by default. Seven
mutually exclusive counts describe the first applicable admission
blocker for fresh primary-watch records, with no raw URLs, user data,
automatic grants, new reviews or serving changes. Executed exact new
SQL read-only on rehearsal: all 624 fresh primary-watch rows fall in
origin_unregistered. A SELECT-only synthetic fixture exercised all seven
branches, one each, successfully. Added native integration regression
ffbff6b (not run). No production SQL or persistent fixture writes.
Reviewed roadmap, AGENTS, release/replacement docs and existing
frontier and safety audit. Current sandbox cannot resolve github.com
for cloning and lacks native PostgreSQL/psycopg/pgserver; connector
read-only SQL remains available. Genuine publisher authorization and
defensible safety evidence are the operational blockers, not Termux
execution. Do not label all imported records general, or equate
readiness diagnostics with automated audiovisual moderation.

## Owner-directed removal of mandatory positive-review search gate

Reviewed existing roadmap, AGENTS, replacement and release docs, gateway,
lexical/vector/semantic retrieval, demand scheduler, source registry,
and actual rehearsal view. Owner explicitly rejects mandatory registration,
editorial ratings and positive review as prerequisites for public metadata
search. Migration 091 creates a separate public metadata view, leaving
the general certification view intact. Public view requires fresh
primary-watch metadata and excludes disabled origins and all current
stored restricted/blocked decisions even if their review expiry passed.
Unknown is not labelled safe; no stream or download grant. Retrieval
source selector shared across lexical, semantic and vector lanes, and
gateway uses same policy for autocomplete and first-page refresh; raw
Rust fallback stays disabled. WSGI selects public_index=True. Existing
strict mode remains for callers requiring certification.

Read-only Neon rehearsal verification of exact migration SELECT: 624
eligible records across 20 domains, versus prior zero general-visible.
This is SQL-level candidate count, not tested API result count or content
safety guarantee. SELECT-only nine-case fixture admitted registered,
unregistered, unknown and general rows and excluded blocked, restricted,
disabled, withdrawn and stale rows. No persistent fixtures, migration
application or production change. Native regression f399702 added but
not executed. Migration 40f155b; lexical 99e8c4f, vector f6b9901, semantic
cea047b, gateway 11d4f42, WSGI 997e2aa. Explicit publisher-grant checks
for network crawling and automatic origin acquisition remain unchanged
in this step. No false approval or blanket automatic publisher trust.

## Automated open-web origin scheduling

Audited AGENTS, roadmap, replacement/release docs, WAT discovery, source
registry, watch frontier, pinned HTTPS and robots policy. Owner-directed
public crawling no longer requires prior manual registration of each new
WAT-origin candidate. Migration 092 adds discovery_source provenance
(default operator); new open-web origins are inserted with enabled/watch
scheduling flags, editorial_ratings=false, and ON CONFLICT DO NOTHING.
An existing operator denial or editorial configuration is never modified
by discovery; explicit operator registration records operator provenance.
Maximum eight distinct new-origin nominations per WAT cycle; the existing
24-URL queue, leases and robots checks remain authoritative. Known YouTube
HTML-scraping exclusion is retained in this automatic lane. WAT discovery
is on by default in enabled API maintenance; existing environment override
and six-hour shared budget remain. Public scheduling is not an editorial
certification or legal permission assertion. No new network transport.

Migration 7942646, registry be3a8d3/42697b2, WAT a652564/1984e70,
scheduler 5fa303b. Exact migration and INSERT executed against an ON
COMMIT DROP temporary table cloned from the actual rehearsal registry:
one fresh origin inserted, repeat inserted zero, disabled operator row
and enabled editorial operator row unchanged. No persistent writes or
production changes. Added durable test 9f19777 and WAT regression 10faf87;
full Python suites and actual live automatic origin crawl not run.
Migration 091/092 application and end-to-end API verification pending.
This change covers the backend WAT lane only: older local host-file
lifecycle, fresh indexed-but-unregistered rows not nominated by WAT,
metadata-led non-watch-shaped URL validation, source-specific terms,
and broader global coverage still require work. Robots compliance alone
does not establish rights. No merge or deploy yet.

## Existing index bootstrap and host-file-free worker

Owner requested continuation without additional product restrictions.
Audited existing docs, source registry, WAT lane, watch backfill,
lifecycle registry, local worker and ingestion. Added indexed-origin
nomination (1a10e76) and wired it into existing maintenance (3e8b0a2).
The SELECT considers fresh primary-watch records from unregistered
origins, excludes recorded negative decisions and the existing YouTube
HTML exclusion, and supplies up to eight candidates per domain in a
512-row shortlist to the existing bounded nomination helper. Existing
registration, revalidation and editorial policies are not duplicated.

Exact new SELECT executed read-only on Neon rehearsal: 127 candidates
from 19 domains, before Python target filtering and nomination limits.
SELECT-only fixture returned 8 and 1 candidates from two fresh origins,
excluding known/disabled origins, stale, legacy, negative and YouTube
rows. Added native regression 38162e2 (not executed).

Local lifecycle now passes WAT candidates into existing automatic
origin rotation and uses registry intersection after expansion; unknown
origins deferred by the existing per-cycle budget remain pending.
Initial host file is optional with automatic discovery; no host-file
startup enables WAT. Worker CLI enables WAT by default with an explicit
--no-wat switch. Code c05665c/1cc8cd0, tests 5a4e046 (not executed).
Existing local frontier consistency checks remain; a previously populated
frontier without its matching registry may need its original scope file.
The backend and local metadata-led nonstandard target support still
differ. No new crawler, queue or database. No migration applied, merge,
deployment, APK, or production writes. Actual live crawl and full
integration tests are pending; no Termux request at this checkpoint.

## Recrawl: distinguish missing evidence from actual removal

Audited current roadmap, AGENTS, replacement/release docs, watch parser,
durable frontier, snapshot importer and public view. Previous watch
observer returned None for every metadata mismatch, causing the durable
frontier to mark an already indexed video withdrawn even when the
publisher merely used a different metadata format. This becomes more
important as automatic origin coverage grows. Commit 812d7b6 separates
explicit opt-out/access-denial/withdrawal from inconclusive evidence.
A nonempty page with incomplete metadata now raises a retryable error;
the existing failed-job path preserves the stored observation and its
timestamp, without falsely extending freshness. Explicit robots denial,
HTML opt-out, existing HTTP denial/removal rules and explicit
access restrictions retain the withdrawal behavior. No new queue,
ranking rule or arbitrary publisher restriction.

Reconstructed the changed watch module in a disposable local copy;
git hash-object matched exact pushed blob 2ee9a83a63705a6945ba7192165497079da61c42.
Canonical URL and pinned transport blobs also matched. Executed eight
isolated watch-observer fixture scenarios, all passed (three inconclusive,
four withdrawn and one successful). Dependencies from older local
checkout were used for unrelated video-search helpers, so this is not a
full current-branch suite. Added watch and native PostgreSQL regression
73df936; native integration execution pending. No production change,
migration, APK or deployment. Still outstanding: broader structured
metadata support and actual live freshness/coverage verification.

## Broader structured watch-page metadata recognition

Audited AGENTS, roadmap, replacement/release docs, the existing watch
observer, structured metadata and video-only helpers, and regression
fixtures. The same parser now recognizes schema.org VideoObject types
expressed as arrays, full schema URLs or schema: names; ImageObject
and thumbnail arrays; relative canonical links; explicit OG video
types including bare video; and public HTTPS CDN thumbnails/player
metadata without requiring the media host to match the publisher.
Only the metadata references are parsed; no new media fetching or
playback entitlement. Existing canonical, primary-video, article,
private-address, explicit access/opt-out checks remain. Thumbnail
query strings are still excluded by the existing privacy policy.
No new dependencies or infrastructure.

Code cded8a9; regression 57b8d32. Reconstructed exact changed module
locally, verified git blob 1f8eab770c16d06405ed1ee238a01d840e4dcca6;
17 isolated parser fixtures passed (9 accepted and 8 rejected).
Unchanged dependencies are from the prior local checkout, not a full
current-branch environment. Native database integration and live
publisher verification still pending. No migrations applied, production
writes, APK or deployment. JSON-LD and explicit primary-video evidence
remain necessary; non-watch-shaped candidate routing and pages with
only other forms of evidence still require further improvement.

## Mixed-language query retrieval

Audited AGENTS, roadmap, replacement/release docs, existing tokenization,
query expansion, ranker, durable index and query-expansion tests. Native
PostgreSQL rehearsal confirmed that simple text search preserves Hindi
combining marks and Urdu words in the sampled titles. Previously the
eight-variant budget could omit combinations mixing multiple known
concepts across Hindi, Urdu, English and romanized spellings. Now
concept_groups supplies one bounded alias set per original token;
PostgreSQL combines OR within a concept and AND between concepts with
bound parameters before pagination. Python expanded_match uses the
same concept sets; exact retrieval retains priority. Unknown names and
numbers remain literal. Existing explicit season/episode and CJK paths
are unchanged. Ranker also preserves standalone decimal tokens across
partial matches. No dependency, new index, external translation,
paid service or migration. This extends known aliases, not general
arbitrary spelling correction or translation.

Code 3fd658a, 81a9a7c, f6efb99; regression updates 00fa2e9 and
subsequent numbered-query test. Actual read-only Neon rehearsal SQL
fixture exercised six titles: exact and two mixed-language positives,
wrong year, wrong name and missing concept negatives, all as expected.
SQL predicate verification only; full Python suite and real-world
search relevance are pending. No merge or production deployment.

## Bounded single-edit spelling recall

Audited AGENTS, roadmap, replacement/release docs, current query expansion,
ranker, title index retrieval, tests and actual rehearsal index definitions.
Added single-edit recall (insertion, deletion, substitution, adjacent
transposition) for one token at a time in short Latin-letter queries.
Existing literal and known multilingual concept matches precede spelling
recall; other words must match literally in the spelling lane. No silent
query rewrite, no external service, new index, schema or dependency.
Numeric, explicit season/episode and CJK queries and autocomplete retain
their existing paths. This is deliberately bounded initial recall, not
universal typo correction; longer queries, non-Latin typo variants and
multiple misspellings are not covered. Performance at large index sizes
is unmeasured; generated tsqueries can be large (8297 characters for
the two-word fixture). Python matching uses the same edit generator.

Code 66aa1a5, 27f7140, 326e100; tests 08183a1. Reconstructed exact
query-expansion blob locally (93ee12262b111adbb0d41c4450879db0afd7b036)
and executed 11/11 spelling cases. Executed equivalent generated
tsquery against six read-only Neon rehearsal fixture titles: all six
exact/spelling outcomes as expected, including literal priority and
rejection of a two-token misspelling. SQL predicate verification, not
full API or integrated regression execution. No production changes,
migration, merge, APK or deployment. Full ranking and latency regression
remain pending.

## Complete-intent ranking and personalized publisher diversity

Audited AGENTS, global roadmap, replacement/release and shared algorithm
docs, canonical/active branch comparison, query expansion, ranker, gateway,
account-profile loading and personalization tests. Partial literal matches
could previously outrank a complete multilingual or spelling match.
Complete literal, concept and spelling matches now precede incomplete
literal matches; explicit season/episode requests require the entire
requested entity, matching the existing durable lexical retrieval rule.
Numeric intent remains preserved. Existing publisher rotation extracted
into a shared diversify helper, treating bare/www aliases as one source.
Personalization reapplies that same helper after shared-model and history
tie-breaking, without changing the set of results or crossing relevance
tiers. No additional ranker, schema, service or dependency.

Code 3e17dd9/2c9a430; tests 2475833/eebb7c2. Reconstructed and hash-verified
exact changed modules (967cd9e78cffc661d9a42b80e840fba08b5f0861 and
ea50a5f2223946b22c1a13d3ad3e7483f558e8d9), and existing spelling module.
Ran nine isolated assertions successfully: concept/spelling vs partial,
two structured-intent cases, numeric mismatch, publisher alias fairness,
personalized diversity, zero strength, candidate preservation.
Personalization model ordering was mocked; unchanged dependencies from
older checkout. This is not full integrated current-branch testing.
Cross-page diversity, live relevance and latency remain unmeasured.
No migration applied, merge, deployment, APK or production mutation.

## Real corpus evaluation and rehearsal schema 092 (2026-12-16)

Audited AGENTS, roadmap, replacement/release documentation, durable
search, cursor, demand, topic scheduler, migration runner and live
verification tool. On the named Neon rehearsal branch
br-shiny-sea-bdh25l2g, checked the contiguous 90-entry ledger and the
previously verified v90 checksum, then applied exact migrations 091
and 092 in one guarded advisory-locked transaction. Readback: 92
entries, v91 3716dbb5a7b3cbcf209cdf59b5527a3e1ef8e6b270f80768c0b238d056de62f4,
v92 a91a74beab281dacc8b5a3b63aead16a09c876aae85ed96216e8f009a058ad13.
Production branch read-only check remains version 60.

The actual public metadata view has 624 records across 20 domains,
observed December 14. Ten representative queries (Shah Rukh Khan,
Python tutorials, cricket, ocean currents, classical music, Suits,
ABBA, Hindi story, Urdu cricket, Blender) return zero exact matches
and zero candidates under an independently generated equivalent
alias/single-edit predicate for these queries. Positive corpus controls:
Mindustry 44 expanded candidates across four domains, cybersecurity
15 across one, mindustyr 42 across three. These are pre-Python-rank
candidate counts, not full API outputs or verified playability.
Single read-only EXPLAIN ANALYZE control queries (LIMIT 11):
Mindustry literal predicate 0.205 ms execution, 1.123 ms planning;
mindustyr edit predicate 8.308 ms execution, 0.960 ms planning.
Small-corpus SQL only, not network latency or scalability evidence.

Fixed demand outcome accounting (0bf6226): public metadata indexed
directly by a provider now counts as progress even when no watch job
is queued, and per-provider withheld calculation includes it.
Regression 9d14ea9 added, not executed. No claim that this fixes
coverage. Actual live acquisition, integration verification,
relevance evaluation on a broader corpus and production migration
remain release blockers. No production write, merge, CI, APK or
paid service. No Termux execution requested.

## Acquisition: public metadata and demand-discovered origins

Audited current roadmap, AGENTS, search replacement/release documents,
provider validators, demand scheduling and provider configuration.
Archive public movie metadata no longer requires a Creative Commons
reuse license merely to index its source-page link (9fecef3). Existing
canonical identity, explicit access restrictions, robots, movie-file
metadata, duration consistency and negative decisions remain. No media
file fetching or playback/download rights inferred. Regression e0c3164.
Executed 12 isolated fixture cases against a reconstructed copy of the
changed verifier function with existing local dependency modules; all
passed. This is not a full current-branch test or exact whole-file hash
verification.

Permitted external web discovery hints now schedule new publisher origins
via the existing nominate_open_web helper before enqueue (9979b3b).
No new provider enabled or credit usage authorized; no editorial trust.
Native regression added, not executed. Direct live network probes of
Archive and Sepia from the working container both failed DNS resolution.
No new live records acquired or published in this checkpoint; no corpus
coverage gain demonstrated. Rehearsal remains 092, production unchanged.
Full current-branch native suite and actual acquisition verification
remain necessary. No merge, APK, deployment or paid service.

## Live Termux verification at edb702c and lease repair

Owner supplied a real empty-database discovery run. Both free catalogues
responded for all five probes (10 provider calls). Four public records
were indexed, with nonempty results for 3/5 queries; however only ocean
currents returned plausibly relevant titles. Cricket returned a Muse
concert at a cricket ground and Shah Rukh Khan returned a fighting-game
match with that player name. Python tutorials and classical music were
empty. Title-level assessment only, not watched video verification.
Elapsed ms: 18679,17096,24922,21740,20011; mean 20489.6 ms. Gate failed.
The phone's connectivity works; container DNS and production connectivity
are separate issues. The timezone warning falls back to UTC.

The 20-second discovery generation lease could expire during serial
publisher verification, explaining the null outcomes as a code-level
failure path (not a proved trace of every null). Commit e9ee786 uses a
90-second initial lease and generation-fenced renewal before each
bounded publisher validation attempt; explicit state returned on a
lost lease. Exact renewal predicate verified in a disposable temporary
table cloned from rehearsal schema: live generation renews, expired
generation cannot renew, replaced generation cannot renew. Native
regression 3f41c60 added, not executed. Archive demand lookup now prefers
downloads descending then identifier ascending (3dd632c) instead of
arbitrary alphabetical identifiers. This is a candidate-quality
heuristic, not verified topical relevance. The official public item
search API supports sorting metadata fields; no personalization or
external credit activation. Need richer metadata/topic relevance and
independent web coverage, not provider-specific title bans. No new
live run, production modification, deployment, merge or APK in this
checkpoint. No further Termux command requested yet.

## Metadata-led public page routing

Audited AGENTS, roadmap, replacement/release docs, WAT extraction, origin
nomination, indexed backfill, watch queue and live observer. A real
coverage gap was present: WAT accepted explicit video metadata at
nonstandard page paths but origin nomination and queue scheduling
discarded them by requiring a watch-shaped URL. Commits aa5e10d,
40c4c1c, 1d37354 and a8a3576 propagate metadata evidence through the
existing registry and durable queue. Ordinary hyperlink hints retain
the original URL-shape check. Fresh primary-watch index records and
explicit WAT metadata can nominate safe public page paths even without
a watch/video segment. Actual HTML revalidation, robots, origin and
access checks still apply; no stream grants. WAT metadata now recognizes
bare OG video type consistently with the live parser. No second queue,
schema change or provider-specific whitelist added.

Tests 7c6be86 and 9079056 update WAT delegation and add live observer/
native backfill regressions. Executed 12 isolated non-YouTube URL policy
assertions using the reconstructed target function and older local
dependencies, all passed. Full current-branch tests, WAT network
acquisition and native integration remain unexecuted. This fixes a
routing gap, not measured corpus growth or contextual ranking. No
production changes, migrations, APK, merge or deployment.

## Origin and validation queue starvation repair

Audited AGENTS, roadmap, replacement/release docs, existing registry,
WAT acquisition, maintenance and durable watch queue. Existing registry
entries previously consumed the eight-origin nomination budget, which
could prevent new publishers from ever being selected in repeated
discovery batches. Commit f14e451 preserves ordered distinct candidates
(up to 128 origins), excludes all existing registry entries in SQL
before LIMIT 8, and locks inserts in deterministic origin order.
Operator decisions and disabled origins are preserved. Exact inserted
SQL tested on a temporary clone of the rehearsal registry with 9
existing and 9 new origins: successive calls inserted 8, 1, 0;
disabled and editorial operator rows unchanged, final count 18.

Commit f1fbcdc filters up to 128 distinct watch candidates against
the existing enabled/watch-allowed registry before applying the
24-job budget, so ineligible origins no longer consume those slots.
Regression tests c7e5e9a added for both starvation paths; native Python
suite not executed. No schema change, new service, production write,
deployment, APK or merge. WAT batches exceeding available registration
or queue capacity may still lose deferred hints; durable preservation
of those hints and live corpus growth remain unverified. Actual
contextual relevance remains a separate outstanding issue.

## Stage 1 live host-file-free acquisition checkpoint (efcd433)

Owner Termux output: eight-file WAT sample selected six hints from three
origins, all six acknowledged by the existing Rust frontier. Five HTML
pages archived/indexed locally, one Facebook Reel deferred by origin or
network policy, zero primary-video exports, zero importer-eligible rows.
No database applied. Five completed pages comprise four apparent adult
site category paths and one product-show path; their archived head/body
metadata was not supplied, so specific rejection causes are unverified.
The crawler correctly did not manufacture video exports from them.
Stage 1 remains incomplete despite successful automatic scheduling.

Audited roadmap, AGENTS, replacement/release docs, WAT extraction,
existing local lifecycle, frontier acknowledgement and archive bootstrap.
Path-only hints previously filled per-origin slots before stronger
archived video metadata; the archive response's explicit non-video
page type could also be ignored for self-URL nominations. e1cbce8
distinguishes strong metadata and weak shape hints, prefers stronger
evidence across sampled files, replaces weak per-origin entries when
strong evidence arrives, suppresses explicit non-video self-hints,
and honors archived nofollow for link discovery. No fixed provider
list, new index, crawl system, or publication permission. Weak URL
hints still exist; no claim of filtering every category or adult page.
Aggregate WAT evidence/shape counts now logged. Regression ccd6154.
Executed nine isolated assertions on reconstructed changed functions
with prior local URL helpers; all passed. Full repository tests and
live candidate quality still pending. DNS resolution in this container
again failed for data.commoncrawl.org and github.com.

Do not repeat random WAT-only crawl as a substitute for the milestone.
Next bounded acquisition check combines the corrected WAT sampler with
the existing isolated WARC bootstrap from the owner's previously
downloaded Common Crawl Parquet partition, using the existing Rust
executable, no manual host list, no catalogue provider, local-only
publication. WARC compressed reference budget 24 MiB, WAT eight
2 MiB prefixes, live crawl 150 jobs/300-second soft budget.
Archive metadata remains candidate evidence and must be live validated.
The actual zero-export failure remains recorded. No production writes,
migration, merge, paid service or APK.

## Owner-directed consolidated Termux verification

The owner rejected manual query-by-query browser testing against the older
deployed API. Reuse the local direct-publisher acquisition strategy in the
binding roadmap. Commit a9e45a7 adds verify_independent_search.py as an
operator harness, not a new crawler or ranker. It reuses existing seed
extraction, lifecycle and snapshot import; stops before batch retrieval if
no primary-video export or public-index records exist; otherwise uses fresh
Unix-socket-only NativePostgres and ten representative queries through
the existing public index and ranker. Logs titles, relevance tiers, domain
counts, duplicates, latency and zero-result rate. Structural nonempty
results do not establish topical relevance, personalization, WSGI, live
demand polling or release readiness; the report explicitly distinguishes
these. No external catalogue query calls, Common Crawl range requests,
WAT sampling, production writes, APK or merge. Full native runtime not
executed here: container DNS for github.com and data.commoncrawl.org
returned gaierror -3, postgres/initdb/psycopg unavailable. Existing
Termux runtime required. No repeated manual searches.

## Rehearsal schema checkpoint (2026-12-18 IST)

Migration 093–095 exact SQL applied and ledger checksums verified on
Neon mobster-native-migration-rehearsal only. Independent post-commit
check: 95 entries, no null checksums, 884 raw records, 624 searchable
public records across 20 domains, 2 watch jobs preserved. Current SQL
executed against retained rehearsal metadata: 3/3 exact-title positive
controls, 0/3 natural topic queries, no matching pending-hint candidate.
The existing hourly scheduling budget reserved once, refused a repeat
and left no residual row after rehearsal savepoint rollback. No live
provider discovery, native backend integration, or production release
pass. See binding roadmap for scope, budget and remaining blockers.
