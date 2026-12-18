# Mobster global video search — binding development order

Owner direction, 2026-12-16. Build a Google-inspired independent, global,
continuously refreshed video search engine, not a provider-catalogue
aggregator. Providers are optional discovery inputs, not coverage boundaries.

## Development order

Complete the stages in this order; fix blockers and shared-contract defects
before dependent features. Existing implementations count only after audit
and verification, not merely because their files exist.

1. **Independent open-web discovery** — discover diverse public video URL
   candidates from web snapshots, links, sitemaps and authorized indexes.
   Measure actual yield and domain diversity. No manual video indexing or
   hardcoded results.
2. **Scalable autonomous crawler** — reuse the existing Rust persistent
   frontier and robots-aware transport; durable scheduling, host fairness,
   checkpoints, failure isolation and bounded resource use. Reconcile with
   the existing PostgreSQL watch-validation frontier; no competing crawler.
3. **Continuous global indexing** — validate primary video evidence, dedupe,
   retain provenance, index verified metadata automatically. Keep Mobster's
   existing serving index authoritative. Coverage and safety admission are
   separate; never invent a safety decision or rights grant.
4. **Intelligent recrawling and freshness** — adapt revisit priority to
   changes, popularity, staleness and availability. Respect opt-outs and
   removals. Preserve last verified data where appropriate; don't serve
   withdrawn or expired evidence.
5. **Multilingual query intelligence** — recognize names, language,
   spelling, structured intents and exact episode/season constraints.
6. **Relevance and personalized ranking** — intent first, freshness,
   source quality, diversity and user signals second. Keep one canonical
   search API, ranker and pagination contract.
7. **Real-world coverage verification** — representative multilingual
   queries, changing topics, unrelated-domain discovery, measurable
   relevance and latency, durable indexing and recrawl/withdrawal tests.
   Full backend and cross-component regression checks. Never substitute
   provider hint counts or HTTP 200 for relevant serving results.
8. **Production deployment** — rehearsal migrations and release gates
   verified, merge into the canonical branch, deploy and verify live
   results. APK only with explicit owner permission.

## Mandatory audit before every change

Read this roadmap, root AGENTS.md, docs/MOBSTER_VIDEO_SEARCH_REPLACEMENT.md,
search-engine/AUTONOMOUS_SEARCH_RELEASE.md, and any relevant feature docs.
Inspect canonical branch and active PR head, trace existing implementation
and callers (crawler, queues, index, ranking, API, UI, schema, tests),
review latest logs and evidence, and identify overlap. Fix actual defects
first. Document what was audited, the reason for each change, the exact
verification performed, and outstanding blockers. If docs conflict, follow
this owner direction for the goal while preserving existing security,
privacy, revocation, rights and budget constraints. Record reconciliations
explicitly; don't silently rewrite historical evidence.

## Constraints

Zero paid services; no manual indexing, hardcoded results or mandatory
fixed provider list. No duplicate crawler, index, backend, or ranker.
Respect robots, access controls, publisher permissions, privacy and
content safety. Do not bypass platform restrictions. Google's full index
is not freely available; independent broad coverage grows with the
available crawl budget. No claim of Google-scale completeness or real-time
freshness without measured evidence.

## Current audited checkpoint — milestone execution

Stage 1 remains the active milestone. Subsequent-stage code exists but no
stage is declared complete by implementation alone. Native metadata
verification at 12b520c passed 144 Python and 234 Rust tests. Latest
retained-corpus acquisition at 242309e passed 110 Python tests, acknowledged
404 + 329 seeds across two cycles, and produced 256 eligible primary
identities (+42 compared with the previous 214), two new indexed domains.
Combined with historical snapshots: 1020 public records, 24 domains,
20/20 exact-title controls, 1/26 nonempty original probes (only historical
matches), 0/8 optional mixed-language probes. WAT unavailable, global CDX
zero candidates. Final round archived zero pages after widespread DNS
failures; final logged frontier 0 ready, 1198 pending. Mean original
workload latency 39.49ms, predominantly SQL. Semantic not configured
in the preceding metadata run. No production modification. See detailed
native evidence below for scope and limitations.

| Stage | Current disposition |
| --- | --- |
| 1 | ACTIVE: isolated CI #9 passed 111 native tests, 9/9 live lookups, 31 origins/59 jobs incl. 12 durable metadata jobs; actual deferred verification succeeded. 0/3 immediate and 0/3 late serving; independent-only #5 also 0/3, Google live access unverified |
| 2 | PARTIAL: native frontier demonstrated; scaling/recovery integration outstanding |
| 3 | PARTIAL: native snapshot projection demonstrated; continuous coverage not proved |
| 4 | PARTIAL: existing recrawl scheduling; longitudinal verification outstanding |
| 5 | PARTIAL: lexical/contextual fixtures passed; real multilingual effectiveness unproved |
| 6 | PARTIAL: shared ranker exists; real relevance/personalization verification outstanding |
| 7 | NOT PASSED: structural batch false; relevance and full cross-component checks outstanding |
| 8 | PENDING: rehearsal schema 095 verified (2026-12-18); production last checked 060. Native integration and live search gates remain unpassed; no merge/deploy |

Hosted Buildkite cold-start build #5 at 05da8a7 compiled the native
Rust node and acquired 13 parser-eligible identities. Build #6 at
93a1a1e restored the exact private checkpoint and generated Cargo.lock
(checksums passed, both SQLite quick checks passed, 16 done / 4 queued,
WAT state and cooldown preserved). Resumed one bounded native cycle:
222 seeds acknowledged (200 video sitemap, 5 ordinary sitemap, 17
observed links); 100 processed, 99 archived, 97 general-indexed; 81
primary snapshot records and 81 distinct eligible identities versus 13
before (+68, all 13 retained, 3 new export domains with 56 identities).
Seven nominated origins, frontier 123 ready / 127 pending / 115 done /
0 failed. WAT not resampled due to persisted cooldown; global CDX zero.
New private checkpoint artifact uploaded. Build #7 at 71cb100 restored
only both saved exports (checksum verified) and ran the existing
snapshot-only verifier against disposable local PostgreSQL 16, C.UTF-8,
UTF8. All 81 rows became unique public projection records across 5
domains, all with descriptions. Migrations ready; planner statistics
refreshed. Exact-title controls 5/5, original 0/26 and optional 0/8
queries nonempty; all 34 returned zero retrieved candidates. Mean
2.18ms across 34, 2.06ms across original 26, 1.94ms mean SQL; small
corpus and empty results are not a comparable latency improvement over
the retained native workload. Verifier exit 3 (structural gate false);
hosted job completed successfully because the measurement executed.
No relevance or release pass. No production connection or network
acquisition. These hosted-corpus records are separate from the retained
Termux baseline of 1020 public records / 24 domains / 1 of 26 original
probes. Public-view eligibility does not certify general-audience
safety or playback authorization.

Owner correction (2026-12-17): prioritize actual demand-triggered
search. Independent background acquisition is complementary, not a
manual indexing task or a substitute for query-driven coverage.
An insufficient first-page search automatically dispatches relevant
discovery, validates original publishers, stores crawl/index evidence,
and returns newly indexed ranked videos progressively. Publisher and
topic diversity must grow autonomously with real demand. Use existing
Google public video-result adapter when authorized, zero-cost access is
available; no Google HTML scraping, bypass, paid activation, or fixed
publisher boundary. Existing providers remain optional discovery hints,
not source-of-truth replacement.

Build #8 at 3a63da6: native demand/admission regressions 50/50 passed
in 1.616s; real SearchGateway + Discovery + maintenance against initially
empty disposable PostgreSQL returned results for all five live queries
(5/5, each initially zero, first response zero). First verified result
elapsed 5.033/9.037/11.046/5.024/5.021s; mean 7.03s. Ten actual free
provider calls (Archive and Sepia). At last query response nine public
records, one automatically nominated background origin and four durable
watch jobs; final count after worker cleanup not measured. No seeded
results or manually registered publishers, no runtime Google credentials
or live Google calls, no independent objective relevance judgments.
This establishes actual cold-start demand path on a small workload,
not universal coverage or a release pass. Prior historical corpus metrics
remain separate. Continue verifying diverse long-tail queries and actual
open-web demand acquisition, improve response time and publisher/topic
breadth with existing durable frontier and only permitted free sources.
Retain build #6 autonomous background checkpoint; do not use snapshot-only
growth as the main demand-search milestone. Standard Free plan 2000
monthly Linux AMD64 vCPU minutes; actual subscription and remaining
allowance not directly verified. Recheck raw usage before more jobs.

### Independent demand-frontier expansion (implementation checkpoint)

Owner reiteration: do not restrict discovery to a static list of video
providers. Search requests must drive independently discovered publisher
and topic coverage; no manual URL seeds or text-document search results.
This change adds migration 095 to the existing watch frontier (not the
serving index): independently discovered public WAT page/anchor/URL-slug
terms are retained only as unverified scheduling hints, with a GIN lookup.
Insufficient searches promote matching due jobs ahead of unrelated work,
including when no catalogue is configured. The existing live observer
must establish primary video evidence before canonical index projection.
Verified watch pages can nominate bounded new cross-origin video links
into the same frontier, preserving denied origins and robots policy.
Generic authorized web discovery routing now uses an adapter capability
rather than a hardcoded Google/Brave/Tavily name list; Google remains an
optional authorized input. Backend WAT acquisition uses up to eight
samples, reusing existing bounds and backoff. Anonymous Firecrawl web search is also an optional URL-hint input via the
same web capability, not a publisher list. Its official keyless REST
allowance is free and per-IP capped; no credentials, billing activation,
scrape options, or quota circumvention. See https://docs.firecrawl.dev/rate-limits
and https://www.firecrawl.dev/search. Availability and result quality must be
measured in live gateway requests with the catalogue lanes disabled.
No new service, manual
publisher registry, ranking engine or duplicate index. Build #9 at e5272d4: 66/66 native demand, provider admission and WAT tests
passed. Two live gateway queries with video catalogues disabled got 9
and 8 web hints (5/6 relevant according to the shared ranker), 2 and 0
eligible direct publisher candidates, zero verified visible results in
25.103s and 7.039s. Eight actual WAT files, no failures, zero strong
evidence hints, 16 shape hints; six origins nominated and 12 jobs queued.
At the second response seven origins, 14 typed frontier jobs, zero public
domains. Build process passed; release gate failed. Thus do not declare
Stage 1 complete. The measured bottleneck is between search hints and
original-publisher observation. Generic web candidates with opaque public
paths may enter the bounded existing validator without being called
structured evidence; explicit content/access/robots checks and independent
primary-video evidence remain binding. The web-only search request skips
the hosts already excluded from direct HTML crawl by the pre-existing
YouTube policy, not from the overall engine; no included publisher list.
Build #10 at c768283: 66/66 native tests passed. Same failed Hindi Python
query produced 8 hints / 7 relevant, 7 distinct eligible publisher
domains (versus 0 previously), and 7 added jobs; actual WAT 8/8 samples
again, 16 hints, 6 origins, 12 jobs. At 25.108s there were 13 origins,
19 typed jobs (14 pending, 3 retry, 2 withdrawn outcome), zero indexed
and zero public results. Build passed execution but serving gate failed.
Publisher discovery breadth improved; video-result coverage did not.
The next repair puts public web hints directly into the existing
transactional frontier, removing duplicate direct HTML verification and
delayed batch enqueue. Three bounded workers claim different origins via
the existing per-origin leases/cooldowns, not three new crawlers. Strict
screened and provider API evidence lanes remain unchanged. Build #11 at a7eed82: 67/67 focused native tests passed (including
concurrent distinct-origin leases and deferred web validation). Repeated
the same actual general-web-only Hindi Python query without catalogue
providers or seeded index: 8 hints, 7 relevant across 7 publisher domains,
7 eligible queued. WAT 8/8, 16 hints, six additional origins, 12 jobs.
At 26.667s 13 origins and 19 durable typed jobs: 4 pending, 6 retry,
9 withdrawn outcomes, 15 processed versus 5 processed in #10; no
verified visible records. The upstream search call took 419ms vs 5745ms
in #10, not an attributable latency improvement or serving success.
The native lease parallelism is verified and the observed pending queue
drained faster; release gate is still false. Next fix actual primary-video
acquisition: discover relevant video links from public nonvideo candidate
pages through the existing observer/frontier, without promoting articles,
course navigation or embeds as results, and preserve publisher access
policy. Do not repeat catalogue-only or snapshot-only tests as a primary
milestone. No production mutation, merge or paid activation.

Historical checkpoint (retained): Stage 1 is in progress, not complete. The existing repository already has
Rust crawl/recrawl, SQLite frontier, WARC/Tantivy, snapshot export/import,
Common Crawl CDX/Parquet sampling and ingestion tooling. The new WAT source
must complement those components, not replace them or create another
durable crawler. Existing PostgreSQL watch validation remains the serving
admission path. The observed Termux run at db6d0c8 returned 2/5 queries and
four visible records; broad coverage failed. Rehearsal schema 090,
production 060. WAT live feasibility, automated eligibility, source policy,
full regression and release remain unverified. No production deployment
or paid service authorized by this document.


Reference: https://developers.google.com/search/docs/fundamentals/how-search-works

## Owner correction — public metadata search (2026-12-16)

Do not require manually registered publishers or a positive general-audience
review merely to return independently verified public video metadata links.
Public discovery and general-audience certification are separate policies.
Keep explicit publisher opt-outs, known restricted/blocked decisions,
withdrawals, freshness, video-only evidence, URL checks, legal/access
restrictions and privacy. Unknown is not certified safe. Do not invent
publisher grants, rights, ratings or playback guarantees. Existing strict
general-audience view remains available for that distinct purpose. Replace
manual-only origin acquisition with automated policy-aware eligibility,
not automatic editorial trust. Migration 091 and all serving lanes implement
the public metadata policy in the active PR; source acquisition policy and
full release verification remain outstanding. This correction supersedes
conflicting earlier mandatory positive-review serving requirements.

## Reconciled execution checkpoint — 2026-12-16

The binding development order remains 1–8 above. The active PR #161 at
57b656c is 194 commits ahead of the canonical feature/mobster-discovery-feed
branch, zero behind. Prior iterations implemented dependent ranking and
query features before acquisition was proven. These implementations are
retained but do not advance the verified milestone.

| Stage | Evidence and disposition |
| --- | --- |
| 1 | INCOMPLETE. Live eight-file WAT sample at 59f1645 produced 17 hints across six hosts, including a false positive subsequently corrected. Latest autonomous nomination/routing not yet verified against live acquisition. |
| 2 | PARTIAL. Existing Rust frontier and automatic local lifecycle implemented. Prior native Rust suite 232 passed; previous single-origin live crawl processed 300 HTML pages but exported zero primary videos. Host-file-free latest lifecycle unverified. |
| 3 | PARTIAL. Previous real snapshot 749 raw rows after two imports; rehearsal public view now 624 records/20 domains, schema 092. Fresh independent acquisition-to-serving not demonstrated. |
| 4 | PARTIAL. Recrawl/retry/withdrawal changes have isolated evidence, not current end-to-end verification. |
| 5 | PARTIAL. Multilingual aliases and bounded typo recall implemented; full integration pending. |
| 6 | PARTIAL. Intent-first and personalized diversity changes implemented; contextual relevance unproven. |
| 7 | FAILED. edb702c live demand run: 3/5 nonempty, only 1/5 plausibly satisfactory on title review, four indexed, mean 20.49 s. Rehearsal representative corpus query coverage 0/10. |
| 8 | PENDING. Rehearsal schema 092, production 060. No promotion. |

**Resume at stage 1, not another ranking or scheduler refinement.**
Use the existing WAT sampler and Rust lifecycle in a fresh local-only
work directory, without a manual publisher file, catalogue providers,
or production DSN. Sample eight WAT files with the existing function;
measure actual candidate/domain yield, automatic registry expansion,
seed acknowledgement, processed frontier jobs, and primary-video export
count. Reuse the existing native executable: compare 59f1645 to 57b656c
shows no Rust node changes. Zero verified export is a failed acquisition
checkpoint, not a reason to manufacture metadata. A successful bounded
run establishes a path, not worldwide completeness. Then prove durable
resume, projection and recrawl, and only then repeat contextual search
evaluation and release tests. Fix only measured defects blocking the
earliest unfinished milestone. Keep historical release records intact.

Independent execution blocker rechecked in this environment:
DNS resolution for data.commoncrawl.org, index.commoncrawl.org,
archive.org and github.com fails with EAI_AGAIN; local native PostgreSQL,
Cargo, psycopg, pgserver and wordfreq are unavailable. Existing Termux
native runtime has worked. Use one consolidated runtime check when
needed, no dependency reinstall or Rust rebuild merely to repeat tests.
Rehearsal readback: 624 eligible records, 20 domains, one registry row,
two watch jobs. No production mutation in this audit.

### Stage 1 measured follow-up

At efcd433 the automatic, host-file-free WAT lifecycle nominated three
origins and acknowledged six seeds, processed six jobs (five archived,
one deferred), and exported zero primary videos. Stage 1 remains
INCOMPLETE; Stage 2's automatic nomination/queue-admission subcheck
passed, but live primary-video acquisition did not. At e1cbce8 the
sampler now distinguishes archived video evidence from weak URL hints;
nine isolated assertions passed, native/live tests pending. Next use
the existing Common Crawl Parquet/WARC bootstrap alongside WAT, with
the same local-only lifecycle and no catalogue or manual publisher list.
Measure actual live export and eligibility. No dependent feature work,
production promotion or claim of global completeness.

### Stage 1 acquisition follow-up — 1d0fe68 (2026-12-16)

The owner ran the combined Parquet/WARC + WAT local-only lifecycle.
Archive manifest: 119 references/119 hosts, 3,128,267 compressed bytes.
Two archive records imported; range fetch at line 4 returned HTTP 503,
checkpoint retained, archive status deferred with retry_at 1797402930.
Zero archive primary-video candidates. Eight WAT samples, one failed,
zero evidence-led hints, eleven shape hints; seven eligible seed URLs
after filtering, three origins, seven acknowledgements, five archived
HTML pages, two pending, zero primary-video exports/eligible rows.
No DB applied. Stage 1 is still incomplete.

Both WAT runs occurred in the same UTC six-hour sampling window; the
sampler deterministically chooses its manifest offset by that window.
Assuming unchanged manifest contents, restarting a fresh workspace
during that window selects the same file paths. Repeating that probe
is not an independent coverage experiment. Do not increase the sample
budget or loosen admission merely to get nonzero counts.

The existing archive checkpoint is at
mobster-global-n0h9_ya1/work/archive-bootstrap/a4e405a74bf6d19b86309ce2.
Reuse its immutable manifest and native node after its recorded
cooldown; do not recreate a fresh archive workspace. If the retry
again returns 503, retain checkpoint and report upstream unavailability;
no alternate endpoint or repeated immediate retry. Continue to distinguish
archive candidates from live-verified video records. No ranking changes,
new crawler, paid API, or production promotion justified by this log.

### Stage 1 strategy correction — repeated archive 503 (2026-12-16)

Owner resumed the immutable archive checkpoint at 559e985. Import
resumed after line 3, imported/indexed three further HTML records, then
HTTP 503 at line 7. Five total imported across both attempts; zero
primary-video candidates. Checkpoint recovery worked. Do not retry
archive range reads again as the next milestone check. Retain the
archive checkpoint and its cooldown.

Separate the URL-index input from archived-response retrieval. Reuse
the existing open_web_video_seeds.py Parquet URL extraction (local
DuckDB), then video_lifecycle.lifecycle with automatic scope, candidate
file input, WAT=False, federated=False, no archive_parquet and no DSN.
This directly validates automatically extracted public publisher URLs
under existing crawler network/robots policies, without a Common Crawl
range request, fixed host list or new implementation. Use a bounded
1000-candidate extraction, up to 8 per registered domain, and existing
150-page/300-second live cycle budget. Keep the existing data/work
directories; no re-download or rebuild. Existing registry policy needs
multiple candidate observations or linking-publisher evidence for
ordinary URL hints; do not label URL references as verified metadata.
If no new publishers are selected or exports remain zero, record
failure rather than relaxing the policy or repeating blindly.
This is a different acquisition experiment, not proof of global
coverage or permission to publish. The current container DNS check
for Common Crawl data/index hosts and GitHub returned gaierror -3.
Live execution requires the owner's existing runtime. No source-code
change or production mutation.

### Stage 1 automatic direct acquisition — d1a070a

Owner log: 1000 candidate URLs across 563 registered domains, 12 new
origins (15 total), zero sitemap candidates, 83 acknowledged seeds
including 59 observed-link candidates, 83 processed, 79 HTML archived,
77 general HTML indexed, 85 seconds; 86 done/4 pending cumulative
frontier, zero primary video exports and zero projection eligible.
Batch search correctly did not run. No production write. Counting
archive log host prefixes gives 58 of 79 pages from one previously
nominated origin, mostly collection and sort routes. This confirms
weak-link amplification, not a PostgreSQL or ranking failure.

Audited AGENTS, roadmap, replacement/release docs, active PR (203 ahead,
zero behind before changes), inventory, lifecycle, seed merger, URL
filters and automatic verification harness. Commit 9d69666 prioritizes
independent seeds before observed-link hints, bounds weak candidates
to eight per host group per cycle (four observed links per exact host),
rejects explicit collection browse/sort patterns in weak hints and
applies existing public/document checks. Evidence-led metadata lane
unchanged. Budgets defer candidates, not permanent domain limits.
Regression fixtures 5fcbe2c added. Seven isolated assertions executed
on reconstructed changed functions with previous local URL helpers;
passed. Partial wrapped-log URL replay reconstructed only 33 of 79
URLs; not a full replay or measured crawl improvement. Native suite
and live acquisition unverified. Stage 1 remains incomplete; no
ranking changes or production promotion. Next inspect archived HTML
evidence offline before another live run; do not blindly repeat the
same candidate crawl. Existing checkpoints preserved.

### Stage 1 offline diagnosis and evidence-led bootstrap

Owner offline WARC inspection at 1e53dce: 85 archive records, 82 parsed
HTTP 200 pages, 3 non-success responses, 11 publishers, largest 62
pages, one structured VideoObject, zero explicit video OG types, zero
OG video fields, two native video tags, 13 iframe pages, 68 self-canonical
matches, ten denied by Python parser, zero opt-outs, zero parser errors,
zero accepted Python observations. Archive data not modified. This is
aggregate Python evidence, not an exact Rust rejection trace; the one
structured object is not known to be a valid primary public video.
Do not relax admission on this evidence.

Read-only Neon rehearsal inventory: 624 public records across 20
domains, including five earlier primary records at two origins from
the failed direct crawl. The earlier individual video URLs differ
from the recent browse/landing routes. This supports using historical
video evidence for discovery, not treating the old records as current
or assuming every page on those origins is a video.

Commits fd4c3f4 and 0e95798 add optional prior-snapshot bootstrap to
the existing automatic lifecycle/verification harness, reusing
directory_batches and the existing metadata-candidate lane, four
historical fetched URLs per exact host, total up to 128, retaining
existing non-YouTube HTML policy. No manual publisher list, extra
archive download or source API. Live validation remains necessary;
old records are not directly imported to manufacture a positive gate.
Fixture b210375 added, not run here. Compare current live exports
separately from historical hints, and distinguish revalidated URLs
from newly discovered ones. This is a warm-start experiment, not proof
of independent new-publisher discovery. Stage 1 remains incomplete.
Production unchanged. Use the owner's already exported continuous
snapshot 1797287321148910086 and existing automatic Termux command with
--bootstrap-snapshot; no Rust rebuild or dependency installation.


### Stage 1 warm-start result and offline retrieval isolation — 2026-12-16

Owner Termux verification at 561fb4e: 23 historical hints, automatic
scope 27 hosts, 14 sitemap hosts, zero sitemap/WAT/public-topic
candidates, 76 combined seed acknowledgements, 55 processed, 52 archived
and general-indexed pages, 25 primary-video snapshot records. Disposable
PostgreSQL projection: 25 eligible/raw/public records across eight
domains. All ten representative queries returned zero results (mean
20.73 ms); release and structural gates failed. No production mutation.
WAT was disabled for this run, so zero WAT candidates is not a new
live WAT failure. Snapshot export is not proof of 25 newly acquired
identities or new-publisher discovery; provenance and overlap remain
unverified. Six pending frontier entries remained. Adult-oriented URL
pages reached the general crawl archive; their serving eligibility was
not established by the log. Timestamp variants of a YouTube watch URL
also reached the archive; investigate normalization independently of
serving deduplication.

Audited active draft PR #161 (561fb4e, 210 ahead/zero behind canonical),
AGENTS, roadmap, replacement and release docs, lifecycle and historical
hint tuple contract, snapshot bridge, serving search_index and ranker.
Commit c204670 adds a snapshot-only verification path and exact-title
positive controls using one real projected record per domain, bounded
to 20 controls. It records retrieval and post-rank identity matches,
and the pre-rank returned count for each representative query.
No changes to serving policy, ranking or crawler admission. A failed
positive control requires investigation of the retrieval/normalization
or ranking stage, not a blanket relaxation; a passing control plus
zero representative matches calls for corpus coverage investigation.
Positive controls do not satisfy broad topical coverage. Replay the
existing snapshot 1797407898132227421 in disposable local PostgreSQL;
no new crawl or native rebuild. Native PostgreSQL/Cargo unavailable in
this environment and git ls-remote failed DNS resolution; connector
source edit succeeded, runtime verification pending. Stage 1 remains
incomplete. No production change, merge, APK or paid service.


### Stage 1 dependent retrieval defect — offline positive controls

Owner snapshot replay at 324dec0: 25 public rows / eight domains.
Four of eight actual indexed-title controls retrieved and ranked their
expected identity. The other four returned no candidate at all. All ten
representative queries also returned zero, mean 5.49 ms. No network
acquisition or production mutation. Retrieval failure is now isolated
from ranking for the failed controls; broad corpus coverage remains
unproven independently.

Audited AGENTS, roadmap, prior replacement/release audit, current
verification harness, snapshot bridge, video_index, video_search,
query expansion, native PostgreSQL bootstrap and index unit tests.
Read-only Neon rehearsal confirmed title_tokens is generated by
to_tsvector('simple', title) and database datctype is C.UTF-8.
Using the four failing log titles in a SELECT VALUES expression, the
existing Python-split term form failed three of four native FTS
matches: HTML numeric entities are skipped by the document parser,
while slash-separated dates are stored as single lexemes. The
original raw title passed all four native FTS predicates. Cyrillic
matched in Neon; the local native bootstrap uses --no-locale, so its
locale is a separate unverified cause. No database writes.

0cb7216 adds a bounded raw-query plainto_tsquery alternative to the
ordinary and expanded lexical retrieval paths, retaining the existing
index, eligibility/freshness constraints, strict episode/CJK/suggestion
paths and Python ranker. 159dcab adds mock SQL regression assertions;
not executed here. 23f8dab and 4a93a196 make local locale explicit and
report actual locale and failed-control lexemes. No schema or admission
changes. Native local PostgreSQL absent and direct Git DNS failed.
Replay the same immutable snapshot with --postgres-locale C.UTF-8
if supported by Termux, and run the focused index unit tests. Native
end-to-end pass, full regression and corpus growth remain pending;
do not proceed to ranking refinement or merge on a partial result.


### Focused index test follow-up — 2026-12-16

Owner Termux at 65abfbd: 12 index unit tests executed, 10 passed,
two failed. The new native-parser recall mock test passed. The
exact-title priority test expected the ordinary lexical parameter
tuple, although both words select the existing one-edit expansion
branch. The multilingual test expected a whole-query alias, although
the current implementation uses separately bound concept groups.
These failures do not establish a native SQL failure. The shell's
&& prevented snapshot replay and locale testing from running.

17f7ace corrects both assertions to check the actual bound concept
groups, native raw-query alternative, spelling predicate, original
query, ranking-order checks and pagination parameter count. No
serving-code change, no weakened eligibility or ranking gates. Re-run
the focused suite and snapshot-only verification independently so
both outputs are available even if one fails. Direct Git DNS still
fails in the assistant environment; local PostgreSQL unavailable.
Updated assertions have not been executed here. Stage 1 incomplete;
production unchanged.


### Retrieval gate passed; resume independent acquisition — 2026-12-16

Owner Termux at 8b798dc: 12/12 index unit tests passed (exit 0);
disposable PostgreSQL C.UTF-8 collation and ctype, UTF8 encoding;
25 eligible/raw/public records across eight domains. All eight sampled
exact-title identities retrieved and ranked, versus four previously.
All ten representative queries still returned zero, mean 5.08 ms.
Snapshot exit 3, structural and release gates failed. No acquisition
or production mutation. This verifies the sampled retrieval correction,
not full multilingual relevance or representative coverage.

Reaudited AGENTS, roadmap, replacement/release docs, active draft PR
#161 at 8b798dc, lifecycle scope and publisher registry, Parquet seeds,
inventory, seed merger, ingestion and verification harness. Inventory
previously counted a URL separately when present in both the observed
frontier and candidate input. Equal-evidence hosts were sorted
alphabetically; the warm-start log showed adjacent Kristin-prefixed
names among new hosts. f9bf16b deduplicates exact URL evidence across
inputs and uses a stable host digest to break ties, retaining evidence
priority and admission rules. This removes an ordering bias, not a
guarantee of relevant publishers. ea773cf adds regression fixtures.
2f70c76 adds bounded snapshot comparison with explicit baseline union,
new identities, new domains and strictly newer observation timestamps;
eef3cf2 adds comparison regression fixture. Baselines are currently
parser-eligible records only, not an exhaustive historical inventory.

Next: use the existing 1000-URL candidate file, persistent registry,
frontier and native executable for one bounded 150-job/300-second
cycle, without historical bootstrap seeding; compare the resulting
cumulative export against both the 25-video snapshot and the older
continuous-index snapshot. No new WAT/WARC/Parquet download, manual
host list or provider API. Distinguish identities absent from these
baselines from truly first-ever discovery; inspect live acquisition
evidence. Existing lifecycle may still process known pending jobs.
The new tests have not been executed here: direct git ls-remote
again failed DNS; postgres and initdb not installed. Stage 1 remains
incomplete; no ranking/serving changes, production writes, merge or APK.


### Independent publisher expansion verified; low-yield frontier follow-up

Owner Termux at a73a9e1: 40/40 focused tests passed. Without historical
bootstrap hints, registry grew from 27 to 39 hosts; 18 sitemap hosts,
zero sitemap candidates, 89 seed acknowledgements, 61 processed,
55 archived, 66 general-index operations, 47 seconds. Cumulative
export 27 records, nine public domains, nine of nine sampled title
controls retrieved and ranked. Comparison against 758 distinct
parser-eligible historical identities found two absent identities,
both on kritikoi.com, 25 overlaps and one strictly newer observation.
This demonstrates bounded new-domain acquisition and local serving,
not a first-ever global discovery or scale guarantee. All ten
representative queries remained empty, mean 6.30 ms. Production
unchanged. Eight pending jobs remain.

Reaudited AGENTS and binding roadmap, previous replacement/release
audit, current inventory/seed merger, lifecycle and ingestion,
verification harness and existing lightweight CDX sampler. The log
shows recurring YouTube time variants and collection/trending routes.
Direct candidate files were also spending the weak per-host allowance
on seeds already owned by the persistent frontier. 2df4c48 filters
active and recently completed depth-zero direct hints before budget
selection, leaving due recrawls to the existing frontier, preserving
source-specific acknowledgement lanes; extends weak collection
rejection. 78d8603 adds regression coverage. 51c55f3 normalizes
numeric time offsets on weak observed www.youtube.com watch links
through the existing canonical helper, deduplicates them and skips
aliases whose canonical depth-zero job is already active/completed.
No change to source access, explicit metadata lane or serving policy.
33e24dc adds regression fixtures. Existing already queued timestamp
jobs are not deleted. No Rust rebuild, schema or ranker change.

Next run one bounded continuation on the existing candidate pool,
with all three prior snapshots as comparison-only baselines, and
check new direct-hint suppression counts alongside actual live
identity/domain gain. No repeated archive range requests, no manual
publisher list or forced query results. If yield remains low, the
next acquisition experiment must broaden independent inputs rather
than repeatedly refine this fixed sample. New unit tests and live
yield not yet verified. Local git ls-remote failed DNS resolution;
postgres unavailable. Stage 1 remains incomplete, no merge, deploy,
APK or paid service.


### Broaden independent input after fixed-sample coverage plateau — 2026-12-16

Owner Termux at f975c6a: 43/43 focused tests passed, 51 registered
origins (up from 39), 21 sitemap hosts, zero sitemap candidates,
82 combined seeds/acknowledgements, 54 redundant direct hints
suppressed, 58 observed link candidates, 84 processed, 75 archived,
119 general-index operations in 62 seconds. Cumulative export 37
raw records, 32 eligible/visible records on nine domains, versus
27 previously. Relative to 760 parser-eligible baseline identities,
four identities absent, 28 overlapping, one newer observation, zero
new domains. Nine of nine sampled title controls retrieved and ranked.
All ten representative queries empty, mean 5.49 ms. Production
unchanged. Eleven pending jobs. The approximate 4/75 new-identity
yield is not a per-page classification rate. This establishes limited
coverage growth but not a useful global search corpus.

Reaudited AGENTS, roadmap, replacement/release docs, active draft
PR #161, existing downloader/rotation, lifecycle and extraction
contracts. The prior verification uses a fixed local Parquet
partition and cached candidate file. A hash tie-break cannot diversify
the underlying domain distribution. Stop repeating this sample.
92f9ccf makes single-partition rotation prefer sampled manifest
positions farther from excluded partitions, subject to existing
HEAD size checks and hard byte cap; ffa6c4d covers the selection.
Manifest position is a heuristic, not proof of geographic, language
or topic diversity. 1e68390 exposes the existing dataset rotation in
the independent verification harness as an explicit mutually exclusive
source; uses the prior download plan as exclusions, no old candidate
file or historical seeds unless explicitly requested. 0aa4f29 adds
a mocked lifecycle contract test. New code/tests not run here.

Next use a separate disposable local crawler root to isolate the
new partition's acquisition from old pending frontier jobs. One
partition, up to 768 MiB explicitly requested by the operator,
existing resumable transfer, 5000 candidate extraction limit,
150-job/300-second soft live crawl budget, existing PostgreSQL
projection and comparison against the latest and older snapshots.
No provider-specific seeds, WAT/WARC sampling, production writes,
merge, paid service or APK. New download can fail on storage, network
or size bounds; never bypass those bounds. Reuse checkpoints if
interrupted. Existing crawler data preserved. The representative
query evaluation is on this run's snapshot alone, not the union of
all historic corpora. Stage 1 incomplete.


### Distinct partition acquired; drain existing candidate pool — 2026-12-16

Owner Termux at ffb4d41: 54/54 focused tests passed. Distinct
CC-MAIN-2026-47 partition downloaded (584.3 MiB), interrupted
at 465.5 MiB and successfully resumed. Extracted 3221 URL hints
across 566 registered domains. In isolated mobster-global-broad-v1
root, 12 provisional origins added, 94 sitemap candidates from
one host, 183 combined seeds acknowledged, 40 processed, 28 archived,
24 general-index operations, 42 seconds. Frontier ready 0, pending
155, done 28, failed 0; the trace reports origin/network cooldowns.
Snapshot 1797411017217336223 contains three public eligible records
from www.packingmach.com, all absent from 764 parser-eligible
comparison identities. One of one sampled title controls passed;
all ten representative queries empty, mean 7.83 ms. No production
change. The candidate pool is not exhausted; no additional partition
download is warranted on this evidence. 566 refers to registered
domains in extracted hints, not validated publishers.

Reaudited AGENTS, roadmap, replacement/release notes, draft PR #161
at ffb4d41, scope expansion, cycle/ingestion, lifecycle, dataset
rotation and verifier/test contracts. Keep origin cooldowns, robots,
existing 12-origin per-cycle nomination budget, 150-job/300-second
soft crawl budget and all admission rules. 62ac6b3 exposes cached
automatically extracted seed files and one-to-six existing lifecycle
cycles with 300-second spacing in the local-only verification harness.
1001613 retains the last actual export from the same invocation
when a later cycle is idle, without changing publication decisions
or reading stale results from prior invocations. 40ea096 and
6ed2c73 add regression fixtures. New tests have not been executed:
direct Git DNS resolution failed; postgres/initdb/duckdb not installed
in the assistant runtime.

Next: three bounded cycles against the same broad-v1 data/work root
and its existing dataset partition-000/seeds.txt, not the old K/L
partition, with no dataset redownload, no historical bootstrap,
no new crawler build or additional service. Compare against the
current broad-v1 snapshot, latest old-root snapshot and historical
continuous-index snapshot; evaluate the cumulative broad-v1 export
in disposable C.UTF-8 PostgreSQL. Report per-cycle frontier states
and actual eligible identity/domain gain. Multi-cycle continuation
is a bounded acquisition experiment, not a completed autonomous
production scheduler. Stage 1 and representative search coverage
remain incomplete. No production writes, merge, APK or paid service.


### Bounded exploration of single-candidate publishers — 2026-12-16

No new Termux multi-cycle output supplied; do not infer a successful
run. Latest observed result remains 54/54 tests and three indexed
videos from the broad-v1 partition. Audited AGENTS, active draft
PR #161 at 3bbc7bb, roadmap, replacement/release notes, publisher
inventory and lifecycle registry, candidate extraction, sitemap
checkpoint/acknowledgement and affected tests.

The provisional registry required at least two distinct weak URL
observations or a linking publisher, except for stronger archive
hints. An origin with one otherwise eligible video-shaped URL could
therefore never be explored; the 200-entry inventory could also hide
all such origins. 600f0da exposes a bounded extra singleton sample to
the existing nomination path, without expanding the normal review
inventory. 956955d reserves up to three of the existing 12 new-origin
slots per cycle for singleton exploration when stronger evidence is
available; remaining slots can be filled from either lane if the
other is exhausted. Strong archive hints retain precedence, exact
origin/alias checks and sitemap/robots/network policies remain
unchanged. This changes provisional crawl selection only, never
index admission. 425d7e7 adds fixtures for more than 200 multi-URL
origins and for a singleton-only pool across cycles. No new crawler,
provider list, download, database or ranker. The new tests are not
executed here; checked container DNS for github.com, which failed;
postgres and duckdb executables absent.

Use the already requested three-cycle broad-v1 cached candidate
verification after pulling this update, if it has not started.
If the earlier invocation is already running or complete, preserve
its log and do not launch overlapping crawls. Measure actual eligible
video/domain gain before further acquisition changes. Stage 1 remains
incomplete; production unchanged, PR remains draft, no APK or paid
service.


### Projection rejection accounting — 2026-12-16

No new multi-cycle runtime log supplied. Last measured 54/54 tests,
three eligible broad-v1 records and zero of ten representative queries.
Reaudited AGENTS, roadmap, release/replacement notes, draft PR #161
at 7ec3e34, crawl-round export validation, ingestion, snapshot parser,
actual URL/row/specific-metadata helpers, verification and projection
tests. The older fixed sample exported 37 records but only 32 were
parser eligible; the reasons for those five losses were not reported.
This does not establish that rejected records ought to be admitted.

9bdb9a8 adds optional aggregate first-rejection counters directly
to the existing projection parser and directory iterator, also printed
by its local CLI. Categories distinguish malformed records, invalid
public URL, document/navigation, cross-origin, invalid thumbnail,
observation time, freshness window, invalid video row, nonspecific
metadata, invalid identity, and per-shard duplicates. No URLs or
titles are added to diagnostics. Admission predicates, freshness,
newest duplicate selection and database upsert remain unchanged.
7d70b0a tests reconciliation and equality with diagnostics disabled.
64a2c67 reports projection counts, raw manifest records, distinct
database rows and public view rows in the existing verifier.
Counters are per-shard and do not establish global distinctness;
the report also gives actual database row count. Rust-side HTML
classification failures before export are not measured by these
counters; do not equate them with crawler-wide rejection reasons.

New tests not executed here: actual container check returned no
github.com DNS result and no postgres/initdb or DuckDB/psycopg
Python modules. Use the same pending cached three-cycle experiment,
not a new download or competing crawler. A read-only replay of a
known export via mobster.crawled_video_snapshot can obtain counts
without PostgreSQL or network. Stage 1 remains incomplete; no
production mutation, merge, APK or paid service.


### Latest focused regression verification — 2026-12-16

Owner Termux fast-forwarded ffb4d41 to cb91b29 and ran
test_common_crawl_index_sample, test_video_dataset_rotation,
test_video_discovery_cycle, test_video_lifecycle,
test_verify_independent_search, backend.tests.test_video_index
and backend.tests.test_crawled_video_snapshot. All 65 tests
passed in 2.670 seconds. This verifies the new singleton nomination,
cached continuation, same-invocation export retention and projection
diagnostics fixtures, alongside the existing regression suite.
No live acquisition was invoked in this command. The simulated
publication and network errors in unit test fixtures are expected
and do not establish real network or database access. The last
measured broad-v1 live corpus remains three eligible records from
one domain; ten representative queries still empty. No new
production evidence.

Next run the previously documented three-cycle cached continuation
on broad-v1 with its existing 3221 seed URLs and persistent frontier.
Do not redownload a partition or repeat the now-passed test suite
unless code changes. If acquisition is already underway, retain
that run's results instead of launching a competing worker.
Stage 1 remains incomplete; no deployment, merge, APK or paid
service. No crawler or serving code change in this checkpoint.


### Three-cycle live continuation and media evidence bug — 2026-12-16

Owner log after 311bab1: three cycles completed with 150/145/150
processed jobs, 146/134/129 archives and 144/129/120 general
index operations. Scope 24/36/48 origins; cumulative exports
22/28/48; pending 127/117/136; final 76 ready, 439 done, zero
failed. Zero sitemap candidates across these cycles. Final snapshot
1797413877938308932: 48/48 parser eligible and public rows on five
domains, 45 identities absent from 767 comparison identities and
three previously unseen domains; five of five exact-title controls
passed. All ten representative queries empty, mean 6.07 ms.
An explicitly adult-oriented result was retrievable in disposable
public search. Podcast domains also contributed results; the log
alone cannot distinguish audio-only versus video episodes.
Production unchanged. No new product content restrictions inferred.

Reaudited AGENTS, roadmap, release/replacement notes, draft PR #161
at 311bab1, Rust metadata classifier, primary admission, export,
rebuild-index and existing tests. Found a concrete classifier flaw:
any absolute HTTP(S) src on an HTML source tag was accepted as
video evidence, including audio and picture sources. 470f06b
requires explicit video MIME or a recognizable video path for
otherwise untyped source tags, rejects explicit audio/image MIME
and common audio extensions, and retains native video src evidence.
Regression fixtures cover audio, pictures, ambiguous source tags
and legitimate video. JSON-LD, iframe and OG evidence unchanged;
this is not proof that all podcast results are false positives or
that all media URLs play. Extensionless untyped source-only video
may now require other evidence. No publisher-specific exclusion or
policy change. Rust compiler/cargo absent here and Git DNS lookup
returned no result; new Rust tests not executed.

Existing primary markers are not retroactively reclassified by
the code change alone. Build the updated node in the existing
Termux build cache and replay the already downloaded WARC using
the existing rebuild-index path, preferably in an isolated local
data directory. Export and compare the reclassified corpus without
network acquisition; do not replace the original live frontier or
production index. Stage 1 incomplete, no merge/APK/paid service.


### Owner clarification: universal video search, not editorial curation — 2026-12-16

Owner explicitly rejected category-based product restrictions.
A result from a particular content category, genre or podcast publisher
is not by itself a search-engine defect or release blocker. Continue
universal public video discovery, relevance and coverage, with existing
explicit legal/access/safety policy, opt-outs and real video evidence.
No new category filters or provider restrictions.

Reaudited latest draft PR #161 at fd71596, AGENTS, roadmap,
release/replacement notes, native media classifier and its fixtures,
and cached dataset extraction. The prior 470f06b change was too
narrow for genuine native video elements with extensionless nested
sources. 5ed6fa5 follows native video/audio/picture context in the
existing classifier; recognizes extensionless sources inside video,
including HLS MIME hints; ignores commented or script-literal tags
in the tag scan and does not treat audio/picture sources alone as
video evidence. Existing JSON-LD, Open Graph, iframe and explicit
source evidence lanes remain. Added regression assertions; compiler
and cargo absent, github.com DNS resolution returned no address
in this runtime. No new test execution claimed.

Existing 48-record export remains the last measured live corpus.
Next offline WARC replay in an isolated local index using the
updated Rust node, then resume broad acquisition as previously
documented. No new dataset download for replay, no change to
production index or original frontier, no merge or APK. Existing
category-related policy and heuristics not changed by this patch.


### Verified native replay; accumulate coverage rather than isolate each sample — 2026-12-16

Owner Termux at f7f688b: all 233 Rust node tests passed, zero
failures (7.45 seconds test execution); debug binary built.
Isolated archive replay root mobster-replay.sy7fgu reported 416
document indexing operations and 48 video exports. All 48
parser-eligible and public, five domains, all 48 identities overlap
the prior broad-v1 snapshot, no new identities or observations.
Five of five title controls passed; all ten representative queries
empty, mean 9.75 ms. No network acquisition or production mutation.
Build warnings and local timezone fallback did not prevent replay.
No new classifier change justified by this run.

Reaudited AGENTS, roadmap, release/replacement notes, draft PR #161,
lifecycle, cached source extraction, existing projection upsert and
verification tests. Earlier coverage comparisons counted identities
across samples but retrieval evaluated only the current sample.
d6f19b3 enables repeatable cached candidate files and explicit
additional snapshot inputs for cumulative disposable evaluation.
No historical snapshot becomes a crawl seed via --include-snapshot.
The existing importer preserves observed timestamps and canonical
upserts, no new serving index or ranker. Reports primary and
additional input counts separately; coverage_delta remains primary
snapshot only, batch_summary identifies combined evaluation scope.
5c329ab and b29a709 add input validation and regressions. New Python
tests not yet executed. No new Rust code, no native rebuild required.

Next evaluate existing broad-v1 and previously acquired exports
together in disposable PostgreSQL, without downloading anything or
treating old observations as newly discovered. Continue live
acquisition from the cached candidate pool afterward; no category
curation, production change, merge, APK or paid service. Stage 1
remains incomplete pending useful real-world search coverage.


### Cumulative retrieval attribution — 2026-12-16

No new cumulative-run log received. Reviewed the latest PR at
f4911f0, existing parser canonical identity, upsert and retrieval
contracts. A combined nonempty query alone cannot show whether
the primary crawl corpus contributed any matching video.
67b28b4 reports ranked identity membership in the primary snapshot
versus included snapshots only, per query and in an aggregate
summary. The primary membership set is collected in the existing
projection pass only for combined evaluation; no new database table,
ranker, source fetch, admission policy or serving changes. A shared
identity counts toward primary membership regardless of which
snapshot contributed the newest metadata; this is not a measure
of newly discovered identities or metadata provenance.
a397609 adds canonical-URL attribution fixtures.
New tests not run in this environment; no native PostgreSQL or
GitHub DNS resolution available. Existing running acquisition
does not need to stop or restart; use its original output, and
apply this reporting change in the next evaluation. Last observed
48-record corpus and 0/10 representative queries remain unchanged.
No production mutation, merge, APK, new download or category filter.


### Cached autonomous continuation — 2026-12-16

Reviewed AGENTS, roadmap, release/replacement notes, current draft PR
at 39033d8, lifecycle, CLI and lifecycle tests. The existing lifecycle
CLI forced WAT on whenever no manual host file was supplied, even when
the operator already had cached candidates. 4153a98 fixes the CLI
default: cached or other configured discovery inputs do not implicitly
trigger WAT; host-free cold start without inputs retains WAT by default.
Explicit --wat/--no-wat is supported. Automatic scope growth, robots,
origin scheduling, persistent frontier, existing publication boundaries
and video admission remain unchanged. No extra worker or scheduler.
64d5f56 covers six CLI configurations without live acquisition.
Tests pending: current container has no cargo or PostgreSQL and no
GitHub DNS resolution. Last observed native replay and coverage remain
48 records, five domains, 0/10 representative queries. No new user log
received; if cumulative verification is running, do not start another
worker against its data. No production changes, merge, APK, category
filter or paid infrastructure.


### Cumulative live verification and network slowdown — 2026-12-16

Owner Termux fast-forwarded f7f688b to 3bf030b; all 24 focused
lifecycle/verifier tests passed in 1.868 seconds. Same cached 3221
candidate URLs, no dataset download. Three live cycles: scope
60/72/84, processed 150/150/84, archived 142/126/2, exports
61/81/81. Final frontier ready 117, pending 488, done 721,
failed 0. Third cycle log includes 80 explicit deferrals and
two archived responses (one 200 and one 404); elapsed 220 seconds.
Final snapshot 1797416891026286727 has 81 primary records,
33 identities absent from 812 historical baseline identities,
three new domains. Combined evaluation 878 input records,
869 parser eligible, nine nonspecific metadata, 845 distinct
public records across 16 domains. All 16 exact-title controls
passed. One of ten representative queries returned results
(Blender, ten results, all included-snapshot-only). Zero primary
query matches, 14.97 ms average, release false. No production writes.

Audited AGENTS, roadmap, release/replacement notes, PR #161
at 3bf030b, crawler retry/robots paths, frontier cooldown logic
and Python frontier status/ingestion tests. Third-cycle log does
not distinguish robots, HTTP fetch, DNS/TLS or publisher status
failures; the existing frontier persists last_error. Before
altering scheduler/cooldown behavior, obtain read-only aggregate
error categories from the local SQLite frontier and inventory
cached candidate files for broader acquisition. No new Rust or
Python serving changes justified by this log alone. Preserve
robots, Retry-After, existing frontier and all local exports.
Stage 1 incomplete; no merge, APK, production changes or paid
services.

### Frontier diagnostics and realistic query evaluation — 2026-12-16

Owner read-only frontier report: 370 no recorded error, 65 HTTP fetch failures, 39 robots endpoint failures, 12 DNS resolution failures, 2 HTTP 520, total 488. Underlying HTTP failure details unavailable; no evidence to weaken politeness or retry handling. Owner confirmed two cached primary inputs: broad-v1 partition-000/seeds.txt (242966 bytes) and global-n0h9_ya1/work/direct-publisher-seeds.txt (71444 bytes). Use both in existing lifecycle, no new dataset download. Other generated combined/sitemap files are not independent inputs.

Owner rejected generic-only testing. b3af1a2 separates ten smoke queries from sixteen synthetic natural-language intent probes, supports a bounded independent UTF-8 --query-file, and reports per-workload coverage and latency without claiming judged relevance. cdae088 adds regression fixtures. These are evaluation-only; no query-driven corpus seeding, hardcoded serving results, category filter or ranking change. Synthetic examples are not real traffic; independently collected consented or labeled workloads remain necessary for true relevance evaluation. New tests pending; native runtime unavailable here. Resume existing broad-v1 frontier using both cached inputs and previous cumulative exports. No production changes, APK, merge or paid service.


### Real-world workload result and ready-frontier draining — 2026-12-16

Owner Termux at 219b561: seven verifier tests passed in 0.041 s.
Two cached inputs 4221 distinct candidate URLs, scope 96, 35
sitemap candidates, 184 combined acknowledged seeds. One crawl
round processed 150 jobs, archived 137, 139 general document
indexing operations, elapsed 154 seconds. Final frontier
ready 456, pending 531, done 858, failed 0. Snapshot
1797418729436796990: 103 raw, 102 parser eligible identities,
21 absent from the immediately previous 81-identity baseline,
three new domains, two reobservations. Combined 900 raw input
records, 890 eligible within shards, 866 distinct public
records, 19 domains. Exact title controls 19/19; smoke 1/10
(Blender only, included historical snapshot), synthetic intent
0/16, mean 10.06 ms overall; release false, no production changes.
The verifier exercises lexical search plus rank, not the optional
multilingual E5 semantic recall or full demand-serving route.
Absence of candidates cannot alone distinguish content absence
from retrieval weakness. Existing semantic module requires
local model and runtime; do not claim semantic failure from this run.

Reaudited AGENTS, roadmap, release/replacement notes, PR #161
at 219b561, lifecycle, ingestion, crawl round, lexical/semantic
retrieval and tests. 844c0c6 and 76af890 expose the existing
ingestion rounds through the lifecycle and verifier so ready
work can drain without repeating sitemap discovery or waiting
five minutes between every 150-job batch. Existing ingestion
stops when no ready jobs remain, keeps persistent frontier,
disk checks, per-origin cooldowns and per-round immutable
exports. Default remains one round; next verification uses two
rounds and one discovery cycle, no sleep between rounds.
5aac690 and ce39bdd add/extend regression assertions.
No new scheduler, crawler, provider restrictions, Rust rebuild
or dataset download. Tests pending. Stage 1 remains incomplete,
no production mutation, merge, APK or paid infrastructure.


### Multi-round verification and incremental dataset rotation — 2026-12-16

Owner Termux run: 32 focused tests passed in 2.182 seconds.
Two cached input files yielded 4221 candidate URLs; automatic
scope 108, 32 sitemap hosts, one sitemap candidate, 189 seeds
acknowledged. Two consecutive ingestion rounds exported 118 and
135 raw records respectively. Final snapshot
1797420723314391801: 134 parser-eligible identities, 32 absent
from the prior 102-identity baseline, no new indexed domains.
Final frontier ready 418, pending 453, done 1125, failed 0.
Combined 932 raw input records, 922 eligible within shards,
898 distinct public records across 19 domains. Exact-title
controls 19/19, smoke 1/10, synthetic intent 0/16, overall
mean lexical retrieval/ranking 10.07 ms, release false. No
production changes. The multi-round continuation works; more
records from the same cached inputs did not improve query
coverage or indexed domain diversity.

Reaudited AGENTS, roadmap, release/replacement notes, draft
PR #161 at 83e6d54, cached Parquet extraction, dataset rotation,
existing downloader and verifier tests. The verifier previously
made rotation mutually exclusive with cached candidates and
always passed target total partitions=1, which prevents further
rotation in a root that has completed its first partition.
094ea97 permits cached candidate files alongside explicit
rotation, repeatable exclusion plans from the same collection
and an explicit total partition target. It reuses the existing
rotation checkpoint, crawler data and frontier, preserves
completed samples, and acquires at most one partition per cycle.
8321309 adds regression coverage; latest changes not yet
executed in Termux.

Next optional live run: same broad-v1 root, existing two
cached sources, one cycle with target two completed partitions
and a 768 MiB maximum new partition download. This is a
material network/storage cost even though no paid service is
used; do not claim it is a no-download run. Previously consumed
partition plans supplied by the operator are exclusions; all
completed entries in this root are also excluded. Earlier
separate samples are not automatically identified by their
seed text files. Manifest spread is a heuristic, not proof
of domain diversity. Preserve old frontier and exports, no
query-specific seeding, category filters or new crawler.
Stage 1 remains incomplete; no production change, APK or merge.


### Second dataset partition and observed-link discovery fairness — 2026-12-16

Owner log Transfer Dock_Text_20261216175445.txt at 366dd17:
9/9 focused tests passed in 0.120 s. New Common Crawl partition
554.8 MiB, 4561 candidate URLs across 688 registered domains;
rotation reached two completed partitions. Automatic scope
120, no sitemap candidates from 32 attempted hosts. Two rounds
exported 155 and 181 raw video records. Final snapshot
1797423695368097517 contains 180 parser-eligible identities,
46 absent from prior 134-identity snapshot, two new indexed
domains. Combined input 978, eligible within shards 968,
944 distinct public records across 21 domains. Exact-title
controls 20/20; smoke 1/10, synthetic intent 0/16, overall
8.77 ms, zero-result rate 96.15%, release false. Frontier
ready 301, pending 371, done 1408, failed 0. No production writes.

The owner explicitly objected to repeated manual Termux testing.
Consolidate independent verification and avoid requesting a
device run after each small change. Reaudited AGENTS, roadmap,
release/replacement notes, PR #161, discovery cycle, lifecycle,
ingestion, snapshot parser and regression tests. a5b8da0 gives
observed links priority inside the existing weak seed budget
and shares their four-slot cap across base/www aliases, leaving
capacity for direct inputs. Weak path hints representing explicit
pagination, cookie settings or email-like malformed relative links
are rejected; metadata-backed routes retain their existing lane.
Examples of wasted requests occur in the actual owner log.
This is structural URL triage, not an editorial topic restriction.
6df0d0e adds two regression tests. Eight isolated local Python
predicate/quota assertions passed; these are not the full repo
suite. Container git access failed DNS for github.com, cargo and
postgres unavailable. Full regression/live verification deferred
to a consolidated milestone, not another owner command now.
Stage 1 incomplete; no new dataset download, production change,
merge, APK or paid service. 


### Existing explicit-seed quota ownership — 2026-12-16

Audited current draft #161 at 8f70912, AGENTS, roadmap,
release/replacement docs, discovery and test helpers, native
Frontier::enqueue, requeue_stale_done, seed-file acknowledgement
and crawl-run recrawl paths. Explicit depth-zero re-enqueue
does not change an existing job, including old done and failed
states. The previous weak direct-hint filter let those no-op
entries consume discovery slots. ed47082 suppresses all exact
existing depth-zero jobs from direct weak selection; stale
recrawl remains owned by the existing native scheduler. Depth-
positive promotion and new seeds remain available, and source
acknowledgement inputs retain their original path. Known
observed timestamp aliases also skip canonical explicit seeds
in every state. No frontier rows changed, no retry bypass,
no new category filter. 593706a updates regression fixtures.

Executed four isolated Python/SQLite tests here using the
changed helper and exact alias lookup SQL: all states plus
promotion, read-only DB byte comparison, 1205 input URLs across
multiple query batches, duplicate/order preservation, empty
or missing frontier, and alias lookup across all four states.
All four passed (0.026s). This is not a full checkout or
native integration test; git DNS failed, cargo/postgres absent.
Do not request another owner Termux run for this patch. Retain
prior live 944-public-record / 21-domain checkpoint, release
false; no production changes, merge, APK or new download.


### Exact-origin discovery within shared publisher budgets — 2026-12-16

Audited AGENTS, roadmap, release/replacement notes, draft PR #161
at f5d0ad6, discovery cycle, lifecycle registry, sitemap discovery
and affected tests. Found a structural coverage gap: weak
candidate inventory and nomination excluded every host in an
already registered base/www group, although merge_seeds requires
the exact origin. Genuine observed or cached watch links on the
other origin could therefore remain permanently unselected.

d437a16 retains candidate-backed exact alternate origins in
inventory, while novel groups retain priority and bounded
exploration. 368eee8 gives existing-group alternate origins a
two-slot reservation within the existing twelve-origin cycle
budget and allows remaining capacity when novel groups run out.
No speculative host synthesis, no permission or robots transfer,
no change to group-level seed and politeness budgets. Strong
archive hint priority is preserved. 6e8f00d and ebfc43d add
regression cases for saturated new-group inventory, no invented
aliases, observed-link evidence and exact seed admission.

Executed six isolated Python selection fixtures reconstructed
from the changed logic with simplified URL predicates; all
passed in 0.011 seconds. This is not execution of the repository
test suite or a native crawl. Container has no cargo/postgres
and github.com hostname resolution failed. Consolidate full
verification; no additional owner Termux command now. Last
live checkpoint remains 944 public records, 21 domains, 1/26
nonempty queries. Stage 1 incomplete. No production changes,
merge, APK, dataset download or new content restriction.


### Automatic reuse of completed local dataset inputs — 2026-12-16

Audited AGENTS, development order, release/replacement docs,
canonical branch lifecycle and draft #161 at 94d2d03, dataset
rotation, lifecycle, verifier and affected tests. Found that
completed URL-index inputs stopped participating in subsequent
runs unless the operator explicitly repeated the seed-file
paths or opted into dataset rotation again. This is contrary
to durable autonomous discovery and wastes operator effort.

29a34b1 adds read-only completed-cache discovery using the
existing rotation.json checkpoints. 889e4f0 rejects symlink
dataset roots. Incomplete/uncommitted partitions are not read,
invalid or missing committed checkpoint inputs are reported
rather than silently discarded. 78789b4 and 91a331d combine
completed cached inputs with explicitly supplied/rotated files
in the existing lifecycle and deduplicate paths and URLs.
Host-free CLI continuation defaults to no new WAT acquisition
when a completed cache exists; explicit WAT and dataset
rotation choices still work. 676e1b0 permits the verifier
to resume a root with completed dataset inputs without
repeating discovery source flags. No additional state store
or crawler. External standalone seed files are still explicit
inputs; this change does not infer paths in other workspaces.

5e7e418, e2787f7 and 274402d add repository regression cases.
Seven isolated local unittest fixtures executed in 0.019s
using the copied changed cache helper and input union logic:
missing cache, uncommitted files, multiple collections and
read-only contents, invalid paths/missing entries, symlink
seed/root, and duplicate explicit/cache inputs. All passed.
Full repo and native integration tests not run here; git
hostname resolution failed, cargo/postgres absent. Live
coverage not remeasured. Last verified checkpoint remains
944 public records across 21 domains, 1/26 query coverage.
No new owner command, data download, production mutation,
APK, merge, category restriction or paid service.


### Optional dataset transfer failure isolation — 2026-12-16

Audited AGENTS, roadmap, release/replacement docs, active draft
#161 at b7c39b3, existing cache resume, lifecycle, Common Crawl
downloader and affected tests. A temporary failure in explicitly
requested optional dataset rotation could terminate otherwise
available cached discovery and frontier processing. 3e6bf47
introduces DownloadDeferred (RuntimeError subclass) for exhausted
transfer retries and long server backoff. 001e131 distinguishes
temporary connection/HTTP failures from local integrity,
permanent HTTP, storage and configuration failures. After a
temporary failure, committed cache inputs and existing frontier
can continue; no further rotation attempt in that invocation.
Dataset deferral is logged and retained in cycle status.
Partial files, conditional range/ETag validation, retry policy
and disk checks are unchanged. Restart still requires observing
the server's backoff; no persistent cross-invocation cooldown
added. a174787 and 1f1d413 add regression cases.

Locally executed six isolated fixtures (copied transfer loop,
cache helper and simplified lifecycle flow), 6/6 passed in
0.023s, including backoff, exhausted retries, unchanged partial
bytes, fatal ETag, cache continuation and error classification.
Also reran prior cache (7/7) and alias (6/6) isolated fixtures.
These 19 checks are not the repository/native integration suite.
Current container git hostname resolution remains unavailable;
cargo and postgres absent. No live remeasurement, download,
production change, merge or APK. Last measured search remains
944 records, 21 domains, 1/26 nonempty queries; Stage 1 incomplete.
No further owner Termux command at this checkpoint.


### Durable dataset retry deadline — 2026-12-16

Audited AGENTS, roadmap, release/replacement notes, draft #161
at f82259d, lifecycle, rotation and Common Crawl downloader.
e55320e preserves Retry-After duration in typed transfer
deferrals, including HTTP-date values. 73112dc persists a
workspace-local next-due checkpoint atomically under the
existing lifecycle lock. Optional dataset acquisition is
deferred across lifecycle invocations until the deadline;
cached discovery and frontier processing remain independent.
The default deferral is at least one hour, never shortening
a longer recorded server delay. No new scheduler or network
source. 2cbff61 and 6a95dc3 add date parsing, partial retention
and restart regression cases.

Actually executed seven isolated Python unittest checks in
the local container, using copied retry parser, deadline
helpers and existing atomic_write code: seconds, HTTP dates,
malformed/missing headers, persistence, no deadline shortening,
invalid checkpoint and HTTP-derived deadline. 7/7 passed in
0.025 seconds. The new full lifecycle restart regression
was added but not executed here. cargo/postgres absent and
github.com hostname lookup returned no address.
The cooldown applies to dataset acquisition within the same
lifecycle workspace, not standalone downloader invocations,
other workspaces or independent discovery adapters. No live
query measurements, downloads, production writes, merge or
APK. Stage 1 remains incomplete; no owner Termux run requested.


### README and video-shaped candidate coverage — 2026-12-16

Owner requested README update before further development.
ccf5d17 documents the independent video search architecture,
latest actual rehearsal measurements (944 public records,
21 domains, 20/20 title controls, 1/10 smoke, 0/16 synthetic
intent, 8.77 ms local mean), limitations and draft release
status. Existing product vision and license retained.

Audited AGENTS, roadmap, release/replacement notes, canonical
extractor, draft #161 at 353cb41, shared Parquet/CDX candidate
predicates, discovery cycle and native/backend primary-video
admission. The shared weak-hint extractor excluded every
podcast path even when the route had explicit episode/video
shape, and omitted on-demand routes supported by native
primary-video validation. 3e73a56 and corrective 536681c
(final source checked exactly against the intended small diff)
retain those candidate shapes. 074b878 was an intermediate
correction to a malformed replacement; the final extractor
restores the original body. Bare podcast and on-demand
collections do not become watch-shaped solely by this change.
Existing document exclusions, access/safety rules and actual
primary-video admission remain unchanged. No audio-only result
admission is authorized. 6d10bb5 updates regression fixtures.

Five isolated Python unittest checks executed in the container
against copied final regex literals and export helper; all five
passed (0.005 s). GitHub direct DNS lookup failed; DuckDB, Rust
and native PostgreSQL are unavailable, so the actual Parquet
SQL and full repository tests remain pending. Previously
committed seed files are not retroactively re-extracted by this
patch. Live corpus size and yield are not remeasured.
Stage 1 remains incomplete; no production write, merge, APK,
new download or owner Termux command.


### Expand existing local samples before new downloads — 2026-12-16

Audited AGENTS, binding roadmap, release/replacement docs,
draft #161 at 4c9c0a9, rotation checkpoints, shared Parquet
extractor, lifecycle caller, input bounds and tests. Existing
completed partitions retain only the first bounded candidate
sample; updating discovery predicates alone does not revisit
those files. 7160612 adds an optional exclusion list to the
existing balanced extractor before per-domain ranking.
4630cd7 adds an atomic supplemental seed file per committed
local partition, at most one extraction per lifecycle cycle,
up to 5000 additional candidate URLs per partition. Original
seeds, Parquet and rotation checkpoints remain untouched.
Local plan identity, size and Parquet magic are checked.
Missing local Parquet/CLI or insufficient disk does not
trigger a download. 148d3bf integrates this into the existing
lifecycle. No new crawler or publication route; candidates
still require normal validation. 4980e07 and 500c040 add
SQL and rotation regression cases.

Executed 6 isolated Python unittest fixtures in the local
container (0.023s), with the copied supplement function,
fixture cache/export dependencies and injected extractor:
novel-only output and no repeat, empty result checkpoint,
missing Parquet, invalid magic, extraction failure and disk
reserve. All passed. Actual DuckDB SQL, full repository
suite and native crawler verification were NOT run (DuckDB,
cargo, PostgreSQL unavailable). No real dataset was scanned
or downloaded here. Last measured corpus remains 944 records,
21 domains, 1/26 nonempty queries. Stage 1 remains incomplete.
No production modification, merge, APK or owner Termux command.


### Isolate unavailable retained archives during supplemental discovery — 2026-12-16

Audited AGENTS, binding roadmap, release/replacement docs,
draft #161 at d013d41, cached rotation and supplement
helpers, extractor SQL/CLI, existing lifecycle, downstream
watch-route selection, ingestion input rules and regression
fixtures. Optional retained Parquet files with incorrect
size/header/footer previously raised a fatal ValueError
before later committed partitions could be considered.
170f207 skips missing or structurally damaged optional
Parquet, reports collection/partition and reason, and
continues looking for a usable retained partition. It
preserves original seed files and rotation checkpoints and
does not download replacements or extract from invalid
archives. Invalid plan identity, unsafe paths and malformed
checkpoints remain fatal. At most one SQL extraction attempt
per cycle remains unchanged; a DuckDB failure is reported and
the existing crawl can continue, but repeated SQL failure on
the first eligible partition can still delay subsequent
supplements. 5690c43 adds the regression case.

Executed four local unittest fixtures against a manually
copied supplement/cache helper and Parquet checks, with
injected extractor and simplified seed export/read helpers.
All four passed (0.022s): missing/corrupt followed by healthy
partition, incorrect size rejection, plan identity mismatch,
and SQL failure preserving original seeds. Actual DuckDB,
full repository and Rust/PostgreSQL integration were not run.
Container check confirmed no DuckDB Python module or CLI,
cargo, postgres or psycopg; github.com DNS failed. No live
data was acquired. Last measured checkpoint remains 944
public records, 21 domains and 1/26 nonempty queries.

Do not equate further helper patches with search quality
progress. Prioritize consolidated execution of the changed
discovery and serving paths on an available native runtime
and measure actual new video identities and independent
query coverage before declaring Stage 1 complete. No
production changes, merge, APK, new download or owner
Termux command in this iteration.


### Consolidated exact-source Python checkpoint — 2026-12-16

Audited AGENTS, binding roadmap, replacement/release notes and
active draft #161 at 9446698 (canonical base 82857c2). Reopened
the actual latest retained-archive rehearsal log: its final
batch summary still reports 1/26 nonempty queries, 96.15% zero
results, 8.77 ms mean, structural/release false.

Instead of adding another runtime patch, staged the complete
current extractor and rotation modules and their complete
repository test files in a disposable local directory. All
four local git hash-object values matched the fetched GitHub
blob IDs exactly:

- video_dataset_rotation.py: cbe956b3a758827802191b673c6e32409ac6f670
- test_video_dataset_rotation.py: 08c16b5e3b1784b5e463b6b74767b302e1df628d
- open_web_video_seeds.py: d3215b6610aa05fdc135fa9bb7dd4c209cce5785
- test_open_web_video_seeds.py: 414a15dd1b56259a211ef8f97abe42583e3ac86e

Copied the actual read_lines, atomic_write and verify_parquet
dependency functions; the network acquire dependency was a
deliberately unavailable stub (rotation tests inject downloads).
Executed python -m unittest test_video_dataset_rotation
test_open_web_video_seeds -v: 11 cases, 9 passed, 2 skipped
(DuckDB unavailable), zero failures/errors, 0.070s. This is
a targeted run of exact source/test files with staged dependency
helpers, not a full checkout or native integration run. Real
Parquet extraction, lifecycle orchestration, Rust crawl and
PostgreSQL serving remain untested at current head.

Confirmed direct GitHub DNS fails and DuckDB CLI/Python, cargo,
postgres/initdb and psycopg are absent. No code changes, live
acquisition, APK, production write or merge. Do not count
synthetic test fixture candidates as new indexed videos. The
next substantive gate is consolidated native execution with
retained local data, not additional small speculative patches.


### Consolidated native rehearsal outcome — 2026-12-16

Owner-provided Transfer Dock_Text_20261216185926.txt was read
in full (2,000 wrapped lines). The supplied fragment starts
during sitemap discovery, omitting the checkout/test summary
and supplemental extraction diagnostics; neither the exact
tested revision nor a full unit-suite pass can be certified
from this fragment. Active draft #161 head at review is
090e138.

The lifecycle reports 132 approved origins, 32 sitemap hosts
with zero candidates, 580 acknowledged combined seeds, 9541
fresh direct hints, 929 suppressed direct hints, 149 reviewed
link candidates. Two native rounds processed 150 jobs each,
archived 124 and 104, indexed 118 and 94 general documents,
elapsed 193 and 233 seconds. Exports grew to 203 then 215
raw records. Final snapshot 1797427211947542034 has 214
parser-eligible identities, 34 absent from prior 180-identity
baseline, one new indexed domain, zero reobservations.
Final frontier ready 436, pending 719, done 1640, failed 0.
Combined snapshots: 1012 raw input, 1002 eligible within
shards, 978 unique public records across 22 domains, up
from 944 across 21. Exact-title controls 20/20; smoke 1/10,
synthetic intent 0/16, zero-result rate 96.15%, mean local
lexical retrieval/ranking 10.63 ms. All returned probe
results came from included historical data; none from
primary corpus. Structural pass false, topical relevance
unverified, release false, production modified false.
Dataset rotation disabled; this log does not establish
whether supplemental extraction ran or yielded new URLs.

Stage 1 remains incomplete. Candidate count and exact-title
retrieval are not evidence of broad intent coverage. The
next substantive audit must distinguish corpus coverage
from title-only retrieval failure, improve independently
discovered domain/metadata diversity and evaluate the
existing semantic and serving paths without benchmark
seeding or new arbitrary topic restrictions. No further
owner command requested for this log review; no runtime
change, merge, deployment or APK.


### Complete native verification log reconciliation — 2026-12-16

The owner supplied the original mobster-consolidated-verification.log,
rather than the truncated Transfer Dock excerpt. It confirms a
fast-forward from 366dd17 to 090e138 and the consolidated six-module
unittest execution: 78 cases in 3.637 seconds, 76 passed, two skipped
(optional Python DuckDB module absent), no failures or errors.

Actual native DuckDB CLI supplemental extraction completed on
CC-MAIN-2026-47 partition-000: 3221 previous candidates, 1688
additional candidates, no skipped partitions. Three committed local
seed files plus the explicit cached input produced 10470 distinct
combined candidate URLs. No new dataset download. The earlier
rehearsal entry's missing checkout, unit-suite and supplement evidence
is therefore resolved. The original log confirms the same 214 primary
eligible identities, 978 combined searchable records, 22 domains,
20/20 exact-title controls, 1/26 nonempty probe queries, 0/16 complex
probes, and false structural/release gates. This confirms the
supplementation and existing native crawl/projection path, not broad
search relevance or end-to-end serving. Stage 1 remains incomplete.
No further owner command, runtime code change, merge or production
modification is requested for this reconciliation.


### Ordinary publisher sitemap discovery — 2026-12-16

Audited AGENTS, binding roadmap, release/replacement notes,
active draft #161 at d6d4bbf (canonical base 82857c2),
native consolidated log, existing sitemap importer,
policy-aware harvester, publisher checkpoint/acknowledgement,
and weak seed merge contracts. The actual last run attempted
32 sitemap hosts and obtained zero candidates. This does
not prove why each host yielded zero. Source inspection
identified that ordinary sitemap URL sets could never supply
crawl hypotheses, even for watch-shaped paths, and a successful
robots response without advertised maps ended discovery.

a042cc4 adds opt-in conventional /sitemap.xml probing after
successful robots retrieval when no maps are advertised,
prioritizes video-named child maps within the existing map
budget, and collects up to 64 same-origin, robots-allowed
watch-shaped URLs lacking video declarations. The existing
strict metadata importer does not ingest these weak hints.
fbef3df excludes explicit video declarations from this weak
lane across maps in the same harvest. This is not an
override of explicit restrictions or access policies; it
does not establish cross-invocation negative evidence.

bad679d and dde9fda retain weak evidence in the existing
publisher checkpoint, backlog and acknowledgement path,
with downstream watch-shape validation before persistence.
c59de23 shares the existing eight-per-publisher-group weak
seed budget with observed/direct hints, not a new crawl
quota or admission lane. Existing strict metadata
candidates retain their separate priority; only normal
native video validation can publish crawl results. Per-host
diagnostics now expose sanitized failure stages and weak
candidate counts. No fixed publisher list, new index,
crawler, paid API, or arbitrary topic filtering.

46ceed2, ed688e6, c6387ef and e6f26d0 add regression cases
for ordinary sitemaps, duplicate explicit declarations,
checkpoint replay/acknowledgement and shared seed budget.
Executed six isolated local unittest cases in 0.007s
against reconstructed candidate selection and checkpoint
bookkeeping with simplified URL/robots fixtures. All six
passed. These were NOT the full repository tests or real
sitemap network requests. Latest measured corpus remains
978 public records across 22 domains, 1/26 nonempty queries.
Stage 1 incomplete; live sitemap yield and complete
integration verification pending. No merge, production
change, APK, bulk download or new owner Termux command.


### Preserve existing publisher video descriptions across snapshot boundary — 2026-12-16

Audited AGENTS, binding roadmap, replacement/release notes,
canonical node source, draft #161 at 8c197f2, latest complete
native log, Rust video metadata extraction/storage/export,
Python snapshot importer, lexical retrieval and relevance
ranker, semantic encoder and affected verification tests.
The actual latest run remains 76/78 tests passing with two
skipped; 978 searchable records and 1/26 nonempty queries.
It does not measure metadata completeness. The Rust node
already extracts and stores publisher descriptions, but its
primary-video export drops that field. The PostgreSQL bridge
and ranking currently use titles; this is a verified data
contract gap, not proof of the sole cause of empty results.

258cf34 exports existing video descriptions (up to 1024 UTF-8
bytes, not arbitrary body text) on the current admitted
primary-video snapshot format, without requiring a new
Tantivy index or changing freshness/admission. 93d2e94 adds
the existing Python importer 10 MiB byte limit to snapshot
serialization and a WARC-to-export multilingual regression.
38a0284 and 2fb6b37 add optional completeness counters for
the selected eligible records per shard, separately from
projection rejection counts; old snapshots lacking a
description remain valid. No duplicate database or ranker.
35227c1 adds a Python regression for malformed/oversize/
missing descriptions and selection by observation time.

Executed seven local unittest cases (0.001s) against a
manually copied description_status helper, covering legacy,
blank, multilingual, byte bounds, invalid type, NUL and
invalid Unicode. All passed. The new Rust WARC regression,
full Python projection regression and native integration
were not executed here; rustc/cargo/PostgreSQL unavailable.
Description export and measurement are implemented in source;
description persistence in PostgreSQL, lexical/semantic
recall and ranking are NOT implemented by this change.
Language metadata beyond Unicode description text is not
added. Next complete the serving schema and shared retrieval
contract, keeping title/episode constraints and freshness,
before testing quality. Old native binaries cannot export
the new field; updated binary build/re-export necessary at
consolidated verification, not requested from owner now.
No production write, merge, APK or new download. Stage 1
remains incomplete.


### Persist publisher descriptions in existing serving index — 2026-12-16

Audited AGENTS, roadmap, replacement/release notes, canonical
comparison (base 82857c2), draft #161 at 7fe23fc, latest complete
native log, migrations 090–092, snapshot importer and callers
(verification, lifecycle and live watch frontier), provider
admission, legacy imports, lexical/semantic retrieval contracts
and affected tests. Default-branch code search returned no
matches; audit of other writers was based on fetched relevant
modules, not a complete repository checkout.

444124c adds migration 093: nullable bounded video_description
on the existing serving table, appended to both existing
projection views without changing their predicates. b7e3bce
retains validated publisher text (1024 UTF-8 bytes maximum) in
the existing snapshot upsert, accepting both older eleven-field
live-watch rows and enriched twelve-field rows. Same-observation
legacy replay does not erase known metadata when key source
fields agree; an explicit empty description clears it; newer
observations replace or clear it; older observations and
cross-domain conflicts remain rejected. a989d1c allows an
otherwise identical record to fill missing description within
a shard. Observation remains the final tuple field.

33c909a, 16c8590 and c23384b clear stale descriptions in audited
provider replacement, definitive withdrawal and legacy import
paths. No new index, backend, provider requirement or admission
criteria. fc8becd updates regression coverage including a
disposable native PostgreSQL migration/upsert/view case.

Actually executed eight unittest fixtures in 0.086s in the
container, using manually copied normalization and import
functions and their actual upsert SQL with only bind-marker
translation against in-memory SQLite. All eight passed:
legacy enrichment, identical replay, old observation rejection,
newer missing metadata, explicit empty, changed title, domain
conflict, malformed metadata/row. This is a SQL behavior proxy,
NOT PostgreSQL execution. Native PostgreSQL/psycopg and Rust
toolchain unavailable; migration 093, actual projection views,
new native regression and full repository suite not executed.
No production or rehearsal database was modified.

Description persistence implemented in source; lexical and
semantic retrieval still title-only. Next integrate description
recall into the shared retrieval/ranking contract without
relaxing exact title, episode/number constraints or access
policy. No owner command, new download, merge, deployment or
APK. Last measured 978 public records, 22 domains and 1/26
nonempty queries unchanged. Stage 1 remains incomplete.


### Contextual lexical recall on the existing public index — 2026-12-16

Audited AGENTS, roadmap, release/replacement notes, draft
#161 at 1933985 (canonical base 82857c2), migrations 093,
the current shared search_index/relevance/rank contracts,
gateway cursor and personalization calls, and existing title,
CJK, expansion and episode regression cases. Latest measured
native corpus is still 978 public records, 22 domains and
1/26 nonempty queries; no new live quality measurement.

b69fe88 adds a contextual relevance tier to the existing
ranker. Every literal normalized query token must occur in
the title and/or trusted publisher description, with at
least one missing from title. Tier 28 ranks below full
title/concept/spelling matches and above optional semantic
tier 25; it may promote incomplete title matches. Internal
publisher text is removed from final ranked output. No
provider result gains this tier merely by claiming a
description. 48cd1b3 integrates retrieval into the same
public-index query, ordering title matches before context,
with bound parameters and existing page bounds. 443f20d adds
migration 094's partial GIN expression index on the existing
serving table; no new service or independent search index.
Existing strict projection, numbered/season/episode,
explicit full-work, CJK and suggestion routes remain
title-only. Context matching supports literal Unicode
tokens including Hindi and Urdu, not semantic translation
or fuzzy expansion inside descriptions.

05baffd and 0043615 add mocked SQL/ranking regression and
disposable native retrieval/pagination tests. c02d4b8 reports
description coverage on the actual public projection and
contextual eligibility/tier counts per evaluation query.
Executed seven isolated local unittest cases (0.003s) with
copied contextual helpers, tokenization and SQL construction,
fixture intent classifiers/expansion inputs and a mock
cursor. All passed; checks covered combined/description-only
matches, partial/substring rejection, internal-field
requirement, strict routes, multilingual tokens and SQL
parameter counts. These are not full repository tests,
PostgreSQL execution or end-to-end ranking verification.
Native PostgreSQL/psycopg and cargo unavailable here.
Migrations 093–094 and the new native regression remain
unexecuted; semantic encoder still title-only, context
recall for CJK and complex/structured intents not added.
Do not claim measured relevance or corpus growth. No
production writes, merge, APK, additional dataset download
or owner Termux command. Stage 1 remains incomplete.


### Publisher context in existing multilingual semantic retrieval — 2026-12-16

Audited AGENTS, binding roadmap, release/replacement notes,
draft #161 at 20fee99 (base 82857c2), canonical semantic
module, original semantic schema commit ce6e843, current
optional schema, both E5 runtimes, gateway and lifecycle
backfill callers and semantic regression cases.

e148831 updates the existing OPTIONAL semantic schema with
nullable source_description provenance, bounded to 1024 UTF-8
bytes. No mandatory vector extension or new vector table.
After mandatory migration 093, rerun this idempotent optional
schema if semantic retrieval is explicitly provisioned.
042a055 combines title and publisher description in the
existing E5 passage input (title first, maximum 512
characters; existing 128-token model limit retained).
Missing/empty descriptions preserve the title-only input.
Backfill selects changed title, description or model ID,
and checks source metadata again at write time. Recall
requires matching title and description provenance, current
admission and freshness, and the existing visibility view.
Existing title-only embeddings for NULL descriptions remain
valid; stale vectors with newly available descriptions
are excluded until refreshed. Existing numeric/episode
guards, rank fusion, model ID and batching bounds retained.

6aad5ea adds regression cases for Unicode passage bounds,
backfill parameters and recall provenance. Actually ran
/tmp/mobster_semantic_context_check.py in the local container:
six unittest cases passed (0.013s) with copied changed
functions, mock encoder/cursor and fixture search helpers.
No actual E5 inference, pgvector SQL execution or full
repository test was performed. Container inspection found
no psycopg, onnxruntime, sentence_transformers, pgserver
or cargo. The optional schema and mandatory migrations
093–094 remain unapplied. Real cross-language relevance,
threshold calibration, memory/latency, actual embedding
refresh and integrated verification remain pending.
Semantic retrieval remains disabled by default, no model
download or production flag change. Next add consolidated
evaluation of the actual lexical and optional semantic
serving paths on independently supplied queries, then
measure on native runtime. No production write, merge, APK
or owner command. Last measured corpus remains 978 public
records across 22 domains and 1/26 nonempty probes.


### Mixed-language and spelling tolerance improvements — 2026-12-16

Owner clarification: users often mix languages, transliteration and
misspellings in ordinary search phrases. Treat support as incremental
search intelligence, NOT a new core requirement or additional release
blocker. Do not amend AGENTS to impose such a requirement. The example
"AAI ko hindi translation kya hai aur iske maayne batao" should retain
AAI without guessing its expansion.

Audited AGENTS, roadmap, release/replacement notes, canonical comparison,
draft #161 at 92cdc3b, existing tokenization, lexical expansion,
contextual ranker, bound SQL, optional E5 and evaluation workload.
2f3f733 extends existing one-edit ASCII spelling recall from three
words to bounded mixed-script phrases (maximum 12 words, up to four
editable positions, 5–12 letter editable words). Other scripts remain
literal and quoted in the bound tsquery. Numeric intent, unsafe
lexemes and excess expansion are excluded. The original query stays
unchanged. This does not guarantee arbitrary spelling corrections;
"ophen" to "often" is two edits and is not solved by this lane.
32c7c30 and 022a630 reuse existing known concept groups across title
and description, assigning contextual alias matches tier 27 below
literal contextual matches at tier 28. All original concepts must
match; no arbitrary names or acronyms are translated. No new index
or provider, arbitrary translation API or language restriction.

7618198 adds eight separately reported mixed-language/typo diagnostic
queries, including the owner's AAI wording and an "ophen" example,
without using them for discovery or expanding the established
26-query structural gate. Operator workloads remain unchanged.
80746a4, 4d0a15b and fcbd21a add regression cases.

Executed eight local unittest cases against the complete fetched
video_query_expansion.py staged at /tmp/mobster-language-check;
git hash-object exactly matched GitHub blob
5201b2b36cdfb9ba34107baa97dd51000a692d88. All eight passed
in 0.004 seconds, including mixed script, one edit, missing
concept, known aliases, numeric/unsafe inputs, expansion bounds,
short acronym and the negative two-edit control. Actual PostgreSQL
tsquery behavior, contextual ranking integration, E5 inference and
full repository suite were not run. No additional native test
or production write, merge, dataset or model download, APK.
Latest measured 978 public records, 22 domains and 1/26 nonempty
queries unchanged. Combined lexical/semantic evaluation still
requires native execution and a provisioned local model.


### Optional lexical / semantic component comparison — 2026-12-16

Audited AGENTS, roadmap, release/replacement notes, canonical
comparison (base 82857c2), draft #161 at 34fdf94, current
independent verifier, gateway lane allocation, semantic module
and optional schema. Existing verifier only measures lexical
retrieval. 994d61d adds explicitly requested --semantic-evaluation:
reuse configured local E5 and existing pgvector optional schema
in the disposable native PostgreSQL instance, bounded backfill
(default 64 batches of 16; soft 180 seconds, configurable within
100 batches/600 seconds), count current public embeddings and
compare semantic and fused top ten against lexical results.
Preserve raw lexical candidates when invoking the existing
ranker so contextual evidence is not lost. Report added unique
identities, recovered empty queries, per-query comparison time
and unavailable status. No new discovery seeds, model downloads,
provider calls, user settings, or runtime search implementation.
f4e4073 and ce223fe isolate optional SQL errors and statement
timeouts from lexical checks. The mandatory lexical structural
gate and separate non-gating mixed-language diagnostics remain
unchanged. This is a component comparison using up to ten
candidates from each lane, NOT actual gateway page allocation,
latency, relevance judgments or release verification.

c688278 adds three repository regression cases. Executed seven
local unittest cases in 0.011 seconds using copied current
prepare_semantic and semantic_comparison helpers, mocked
configuration, database/encoder retrieval and a fixture ranker:
missing configuration, bounded backfill, setup failure, raw
context preservation, empty-query recovery, identity dedup and
optional recall failure. All passed. This does not execute the
actual E5 encoder, PostgreSQL, pgvector, full ranker or main
verifier. Container check confirmed no postgres, cargo, psycopg,
onnxruntime, sentence_transformers or pgserver. Mandatory
migrations 093–094 and the optional schema remain unapplied.
Latest real measured result remains 978 public records/22 domains
and 1/26 original probes. Next consolidate native tests and
re-export richer metadata from retained data before another
live discovery run. Optional model absence is not a new core
requirement. No owner command, production changes, merge, APK,
dataset or model download in this iteration.


### Consolidated native verification checkpoint

Reviewed draft #161 at 1b0e068, AGENTS, the binding roadmap,
release/replacement notes, actual snapshot export implementation,
existing index schema check, verifier, sitemap checkpoint and
affected test modules. The current container has no cargo,
rustc, postgres, initdb, DuckDB or psycopg, ONNX or E5 runtime;
GitHub DNS still fails. The owner's previous successful offline
Rust test/build command and complete native rehearsal log establish
the existing Termux target and retained corpus locations.

Re-executed five focused unittest assertions locally against
the staged complete query expansion module, whose git hash-object
matches current GitHub blob 5201b2b36cdfb9ba34107baa97dd51000a692d88:
mixed-script one-edit recall, retention of other terms, numeric
guard, cross-language aliases and negative two-edit control.
Five passed in 0.001s. This is not the full repository suite.

The next single native checkpoint must run the affected Python
suites and offline Rust tests/build, export descriptions from an
isolated copy of the retained primary Tantivy index (existing
description field; no need to recrawl or download), and evaluate
with the same two historical snapshots and previous primary
baseline in disposable PostgreSQL. Optional semantic comparison
can run only with already configured local artifacts and pgvector;
its absence does not block lexical verification. The copy must
be made from a quiescent index. No original corpus rebuild,
production mutation, merge, APK or bulk download. Native
results are not yet available and the latest measured baseline
remains 978 records, 22 domains, 1/26 nonempty original probes.


### Consolidated offline metadata verification result — 2026-12-16

Owner supplied mobster-metadata-verification.log, inspected directly in full.
Fast-forward 090e138..12b520c. Python affected suites: 144 tests passed
in 16.526 seconds, no skips or failures. Rust: 234 passed, zero failures,
6.89 seconds; test compile 34.86s and debug build 25.43s successful.
Both exit statuses zero. Actual native description upsert/view regression
and contextual retrieval/pagination regression passed, as did Rust WARC
description export regression. PostgreSQL Asia/Kolkata timezone warning
fell back to UTC; explicit database locale C.UTF-8 and UTF8 verified.
Rust emitted nonfatal unused/deprecated/dead-code warnings.

Offline re-export: 215 raw primary records, 214 eligible identities,
all overlapping the prior 214, no new identities or reobservations.
Two historical snapshots add 797 raw rows. Combined 1012 raw, 1002
eligible within shards, 10 nonspecific metadata rejections, 978 unique
public records across 22 domains. 168 eligible shard records contain
publisher descriptions, 834 lack them. Actual public projection has
168/978 descriptions (17.18%). No network acquisition or production
modification. Exact title controls 20/20 retrieved and ranked.

Smoke 1/10, complex 0/16, additional mixed-language diagnostics 0/8.
Across 34 queries, only Blender returned candidates (10, all historical
snapshot membership); all 33 other queries had zero retrieved candidates.
Zero contextual-tier results. Semantic setup not_configured; 0/34
comparisons completed, so no semantic effectiveness measurement.
Mean retrieval/ranking 32.08ms over 34 queries; recomputed same original
26-query workload 31.98ms versus previous 10.63ms, approximately 3x.
This is local component timing, not gateway latency; no execution-plan
profiling or repeated controlled benchmark to isolate the cause.
Structural gate remains 1/26, false; topical relevance unverified,
release false. Mixed-language probes and optional model remain non-gating.

Metadata export, persistence and fixture contextual retrieval now have
native verification, but no broad real-corpus coverage gain. Stage 1
remains incomplete. Prioritize independently discovered corpus diversity
and demand-driven discovery evidence; separately inspect contextual
SQL execution plans and compare same-workload latency before optimizing.
Do not infer that all missing queries are absent from the corpus solely
from zero returned candidates. No new owner command, production changes,
merge, runtime patch, APK, model or dataset download in this log review.


### Connect ordinary sitemap discovery to recurring backend and demand scheduling — 2026-12-16

Audited AGENTS, roadmap, replacement/release notes, draft #161 at
ede793a (base 82857c2), latest native verification, WSGI gateway,
demand worker, provider adapters, coarse gap telemetry, existing
open-web bootstrap, backend sitemap runner, watch queue and
affected tests. Ordinary sitemap hints were wired into the
local lifecycle but not the backend recurring sitemap runner.
a94e913 connects the existing harvester callback to the runner.
Within the existing fenced lease transaction, queue at most
24 unique same-origin weak watch hints via the existing
PostgreSQL watch frontier, subject to existing origin permission,
URL policy, watch budget and live validation. No direct video
admission from a URL-shaped hint. Excess hints are not promised
durable retention by this backend path; existing refresh may
revisit them. The local lifecycle checkpoint/backlog is unchanged.

31e0d60 and 1747be2 align local demand validation selection
with the application's public projection rather than the strict
general view, preserving the strict view for its callers.
Skip records already publicly visible and explicit blocked/
restricted records. Count successfully queued local work as
partial progress even when all external providers are absent or
unavailable. No new privacy policy, query provider, source,
category restriction, migration, or change to public admission.

8b00f90, 3336bb3 and 3bf4daf add mocked lease/queue and native
public demand regression cases. Actually executed five unittest
cases in 0.009 seconds in /tmp/mobster-demand-check/check.py
against manually copied finish/run_round functions and fixture
URL predicates, mock database and queue. All passed: dedup/same
origin, 24-hint bound, lost lease, callback integration, failed
harvest isolation. This did not execute real PostgreSQL, actual
watch validation, the demand native regressions, or any live
provider or sitemap. Last native run remains 378 passing tests
at 12b520c, not verification of these new commits. No actual
corpus growth measured: 978 public videos/22 domains/1 of 26
original probes. Next focus independent acquisition yield and
actual demand-path outcomes, plus latency diagnosis, not more
speculative ranking enhancements. No new owner command,
production write, merge, APK, model or dataset download.


### Independent acquisition diversity and retrieval latency instrumentation — 2026-12-16

Audited AGENTS, roadmap, replacement/release notes, draft #161 at
1acbc75, last native result, publisher inventory/scheduling, lifecycle,
seed merge, ingestion, CDX rotation, shared search_index and verifier.
The consolidated verifier previously hard-disabled WAT/CDX, even
though the existing lifecycle supports them. d676216 and 3d60090
allow explicit bounded WAT and global CDX acquisition alongside
cached candidate inputs (or as an independent input), without
requiring a new Parquet partition or external catalogue provider.
The verifier selects the existing global CDX sampler rather than
the fixed-prefix rotation. Previously persisted CDX pending hints
remain eligible; this does not assert all historical hints were
globally sampled. Collection IDs validated before lifecycle entry.
Default acquisition unchanged; snapshot-only mode rejects network
acquisition options. No runtime search/production change.

The same verifier now optionally traces the actual shared SQL
statement with its bound parameters and measures SQL execute/fetch,
non-SQL retrieval, and ranking separately. Up to twelve estimated
EXPLAIN JSON plans per run record node types, index names and
planner cost/row estimates without printing SQL or bind values.
Plans are not EXPLAIN ANALYZE, and plan-only work is outside the
reported retrieval latency. Native planner evidence is still
needed before selecting an optimization for the observed 3x
regression. No alternate ranker or index introduced.

3c04fb5 adds regression tests for tracing, failures and lifecycle
wiring. Executed /tmp/mobster_retrieval_trace_check.py: six local
unittest cases, all passed in 0.009s, against copied RetrievalTrace
and explain_retrieval functions with mocked cursors and plan data.
Actual PostgreSQL plans, native integration and real WAT/CDX yield
were not tested; container lacks cargo, postgres and psycopg.
Last measured corpus remains 978 videos/22 domains, 1/26 nonempty,
31.98ms on the original 26-query workload. No live acquisition
performed, no owner command, new bulk download, production write,
merge or APK. Stage 1 remains incomplete.


### Fair admission of independent weak discovery sources — 2026-12-16

Audited AGENTS, binding roadmap, release/replacement notes, draft
#161 at 8c0f067, lifecycle origin selection, CDX pending/acknowledgement,
sitemap backlog, reviewed link promotion, direct-hint suppression,
merge_seeds and existing ingestion budgets. Identified a deterministic
starvation case: observed links and ordinary sitemap hints are processed
before CDX and direct URLs, and can consume every weak slot in a group.

6c76b6a and 37fd27c round-robin eligible weak candidates by source within
each publisher group. The existing eight unique weak seeds per group per
cycle and global 10000 seed limit remain unchanged, with metadata-backed
priority, exact-origin scope, validation and host interleaving preserved.
Unused source slots are reused. Cross-source duplicates do not consume
extra slots. Per-source queues retain at most eight distinct candidates
per group. Cycle summary records offered, selected and acknowledged URL
counts for observed links, ordinary sitemaps, CDX, direct hints, WAT and
video sitemaps; counts can overlap and must not be summed as distinct
coverage. Acknowledgement is frontier persistence, not video publication.

537c56c adds three repository regressions. Actually ran
/tmp/mobster_source_fairness_check.py using the copied changed merge_seeds
body and simplified URL predicates: six unittest cases passed in 0.142s,
including 1000 randomized overlapping-source workloads, exact-origin
boundary, alias budget, idle slot reuse and metadata priority.
This is not a full checkout or native integration test. Actual crawl
yield, retry behavior and PostgreSQL latency remain unmeasured in this
iteration. No live requests, production writes, merge, model or dataset
download, APK, or new owner command. Last measured native baseline
remains 978 public records across 22 domains, 1/26 nonempty original
queries. Stage 1 remains incomplete.


### Milestone discipline correction — 2026-12-16

Owner asked whether work follows the roadmap or an endless improvement
loop. Re-audited current head e9995df, AGENTS and release/replacement
documents and directly parsed the complete native metadata and prior
consolidated acquisition logs. Real acquisition grew the combined corpus
from 944 to 978 but the metadata replay left coverage unchanged. Existing
436 ready / 719 pending depth-zero jobs are the prior acquisition's
recorded state, not a live queue measurement. Test counts and hints are
not milestones. This turn changes the current checkpoint above rather
than adding more runtime improvements. Rechecked local environment:
cargo/rustc/postgres/initdb/duckdb and psycopg/pgserver/onnxruntime absent;
direct DNS for GitHub and data.commoncrawl.org fails. The retained native
corpus exists on owner's device, not this container. No native run or
new coverage can be honestly claimed here. Next single native checkpoint
is required for real Stage 1 evidence, with no paid infrastructure,
production writes, merge, APK or bulk partition download.


### Stage 1 native acquisition and retrieval plan evidence — 2026-12-16

Directly inspected owner log mobster-stage1-verification.log at 242309e.
Git fast-forward succeeded despite 408 pack index warnings; repository
integrity has not been verified. All 110 Python tests passed in 17.643s.
No Rust rebuild in this run; existing binary reused. Cached partition
001 supplemented by 2954 URLs, 13424 distinct input hints across four
committed local files and explicit input. Global CDX four strata sampled
with zero candidates; WAT unavailable (OSError). No new partition.
Two cycles registered 144 then 156 origins; 404 then 329 acknowledged
combined seeds. Three crawl rounds processed 150/150/110 jobs and
archived 116/119/0, respectively. The final round had widespread DNS
failures, and the final depth-zero frontier had 0 ready, 1198 pending,
1881 done, zero failed. These are historical observations, not live
queue state. Do not bypass publisher backoff or infer permanent failure.
Final primary snapshot: snapshot-1797434711260997635, 257 raw, 256
eligible identities (+42 vs 214, 3 reobserved, two new indexed domains
with eight identities). Combined with historical snapshots: 1054 raw,
1044 eligible within shards, 1020 unique public across 24 domains,
199 with descriptions. Controls 20/20; original probes 1/26, additional
mixed-language diagnostics 0/8. Only historical matches, zero primary
matches; release false. No production modification.

Mean original workload 39.49ms; all 34 probes 39.04ms. SQL execute/fetch
mean 36.04ms, non-SQL retrieval 2.91ms, ranking 0.085ms over all 34.
First twelve estimated plans used freshness and safety indexes but
neither title nor context GIN index. This is planner evidence, not
EXPLAIN ANALYZE or proof of why any particular index was omitted.
The verifier had not explicitly collected planner statistics after
bulk loading the fresh disposable database. 8e8cb45 adds ANALYZE of
the three relevant tables after committing the import, before
evaluation; no production SQL/ranking change. Actual planner impact
and native test of this new change remain unverified.

Owner requested installation of missing dependencies. Attempted apt-get
update with bounded timeouts and pip install pgserver/psycopg-binary;
Debian DNS failure and no available pip distribution. DNS lookup also
failed for github.com, data.commoncrawl.org, pypi.org and static.rust-lang.org.
No toolchain installed. No new native run, user command, production write,
merge, APK or bulk download this turn. Stage 1 remains incomplete.


### Correct local WAT acquisition breadth and source failure handling

Audited current PR head e183615, AGENTS, roadmap/replacement/release
documents, latest complete native log and actual WAT/CDX/lifecycle source.
The local lifecycle's default WAT callback used a single file even
though the existing sampler supports eight distinct files. Latest
WAT acquisition failed; its precise failure cause is not established.
949b65d activates the existing eight-prefix maximum in the local
operator lifecycle (up to 16 MiB WAT payload, plus existing bounded
catalogue/manifest reads). Backend default remains one file.
97b01f2 stops additional archive file reads on shared DNS failure,
429/503 or an explicit Retry-After header. Ordinary per-file failures
still permit successful partial samples. Source-wide failure discards
uncommitted partial hints from that invocation; prior acknowledged
frontier work remains untouched. The local checkpoint persists the
longer of its 1800-second failure delay and server Retry-After; no
retry bypass. Regression tests added in f8b2b45 and 465e867.

Actually executed seven focused unittest cases in
/tmp/mobster_wat_checkpoint_check.py (0.002s), using the copied sample
function and changed checkpoint delay branch with mocked read/hint
helpers. All passed: direct/wrapped DNS failure, throttling, partial
timeout, ordinary HTTP failure, all-timeout behavior, numeric/date
Retry-After, and default minimum failure delay. This is not full
repository execution or live WAT acquisition. Rechecked local environment:
cargo, rustc, postgres, initdb, psycopg, pgserver, duckdb unavailable;
DNS for GitHub, PyPI and data.commoncrawl.org fails. No live requests
or actual coverage gain verified. No production write, merge, APK,
new bulk download, owner command or stage transition.


### Hosted native acquisition — Buildkite #5 (2026-12-17 IST)

Buildkite private manual-only pipeline mobster-stage-1-verification,
fixed commit 05da8a7a55545ebcf961e656a60c0f6bf5c66f00, linux-small agent.
Build #5 passed; native debug compilation completed in 46.07s with seven
nonfatal warnings. Generated an absent Cargo.lock in the isolated checkout,
compiled with --locked and preserved the lockfile as an artifact. No tracked
source change. Actual DNS and publisher HTTP requests succeeded; one
publisher deferred under existing policy. Lifecycle reported cycle status
ok, WAT 12, CDX 0, 64 weak sitemap candidates, 20 acknowledged seeds,
17 processed, 16 archived and general-indexed, 13 primary records
exported and eligible within one shard; all 13 had descriptions. No
PostgreSQL projection applied, no query evaluation, no native test suite
run, no retained Termux corpus loaded. Local dataset supplement reported
unavailable and dataset status disabled. Raw acquisition includes adult
URLs; existing admission policies are unchanged and safety not certified.

Five artifacts uploaded successfully, including acquisition.log,
cargo-build.log, generated Cargo.lock and checkpoint.tar.gz (889797 bytes).
The checkpoint was not yet restored or inspected, and results must not be
summed with historical serving coverage. Buildkite runtime proves the
prior environment constraint can be bypassed through an independent
hosted executor, not that Stage 1 is complete. Keep manual-only execution,
no production writes, merge, APK, paid activation or new user commands.
Build evidence: https://buildkite.com/inzy/mobster-stage-1-verification/builds/5

### Hosted checkpoint restoration and actual acquisition growth — Buildkite #6 (2026-12-17 IST)

At 93a1a1e, manual private linux-small build #6 passed (150.1 seconds
from job start to finish). Both previously uploaded checkpoint and
Cargo.lock matched recorded SHA-1; safe bounded extraction and SQLite
quick_check on frontier and publisher registry succeeded. Source
frontier 16 done / 4 queued; four outstanding WAT hints and active
persisted cooldown verified. Reused exact lockfile with cargo --locked.
Native build and actual open-web cycle succeeded, no hand-entered
publishers, no fresh-start substitution. No new runtime source changes.

One crawl round, limit 100 pages/120 seconds: 100 processed, 99 archived,
97 general-indexed in 53 seconds; 222 seed acknowledgements including
200 video sitemap, 5 ordinary sitemap, 17 observed links. Seven nominated
hosts, 257 sitemap candidates (57 ordinary weak), CDX zero, no eligible WAT
hints for this cycle and no fresh WAT sample. Snapshot
snapshot-1797447908251577279: 81 raw and projection-eligible rows,
all with descriptions. Existing compare_snapshots utility: 13 baseline
identities, 81 current, 68 new, 13 overlap, zero reobserved, three new
snapshot domains (two local news publishers and YouTube), 56 identities
on the new domains. Do not infer 68 public serving additions or independent
source diversity from these counts. Final frontier 123 ready / 127
pending / 115 done / zero failed. Six private artifacts finished;
checkpoint-next.tar.gz 4111016 bytes, SHA-1
0494f43ee395cc7377e1508abdf7ab3bda62f573, source build UUID
01a2803c-c9a1-46cb-a15a-8199713d5b90. No DB applied or queries tested.
Native full regression suite, real coverage against retained corpus,
and Stage 1 breadth remain outstanding. No paid upgrade, no production
changes, merge, APK or Termux work requested.
Build evidence: https://buildkite.com/inzy/mobster-stage-1-verification/builds/6


### Hosted snapshot-only PostgreSQL measurement — Buildkite #7 (2026-12-17 IST)

At 71cb100, build #7 on the existing private manual linux-small agent
passed in 31.8 seconds after agent start. Downloaded build #6 checkpoint,
verified its SHA-1, safely extracted only the two immutable snapshot
exports, copied existing backend and tools into a disposable work area.
Provisioned PostgreSQL 16 and Python dependencies; ran the existing
verify_independent_search.py as non-root with a scrubbed environment,
Unix-socket-only disposable database, snapshot-only and retrieval-profile
options, and no Rust rebuild, production credentials or new crawling.
Migration readiness verified by the verifier; C.UTF-8 and UTF8.
81 raw eligible rows, 81 unique database documents, 81 public projection
records in five domains; all 81 descriptions present. Prior comparison
13 identities, 68 new and 13 retained. Planner statistics explicitly
analyzed. Five of five per-domain title controls retrieved and ranked.

All 34 queries retrieved zero candidates: smoke 0/10, synthetic intent
0/16, optional mixed-language 0/8. Mean original 26-query workload
2.06ms; all 34 2.18ms, SQL phase 1.94ms, non-SQL retrieval 0.24ms,
rank rounded 0ms. First 12 estimated plans used sequential scans,
none used indexes; no EXPLAIN ANALYZE. Tiny corpus and empty results
are not comparable to historical 1020-record workload. No relevance
judgment, structural pass false, release false. Verifier exit status 3
was recorded separately from successful execution of the measurement
job; this is not a passing coverage gate. Four private verification
artifacts finished, including verification.log and verification-summary.json.
The build #6 full checkpoint remains the next durable acquisition
source. No production database application, merge, paid activation,
APK, or Termux request. Stage 1 remains incomplete. Real acquisition
diversity is the priority; do not tune ranking or jump stages based
on exact controls alone.
Build evidence: https://buildkite.com/inzy/mobster-stage-1-verification/builds/7


### Owner correction — demand-triggered live verification (2026-12-17 IST)

Audit: AGENTS, binding roadmap, replacement/release notes, active PR #161
changed-file inventory, SearchGateway first-page dispatch, WSGI public-index
wiring, Discovery budget and worker, watch frontier and publisher registry,
watch observation and admission, Google/Brave/Tavily adapters, and existing
native tests/verifier. The prior hosted work tested autonomous background
acquisition and snapshot replay but not actual search-triggered gateway
behavior. Do not treat that as the primary user-visible milestone.

c9042d8 preserves Google structured VideoObject PageMap hints for valid
nonstandard publisher watch URLs, without direct admission from search
results; existing URL/privacy/navigation checks remain mandatory.
6f3393a separates independently validated public metadata from explicit
reuse-license requirement in the public lane; strict screening continues
to require the existing evidence. 858a795 routes these verified per-hit
candidates through the existing origin nomination/queue, respects explicit
publisher decisions before immediate fetch and existing YouTube HTML
restriction, and permits clean maintenance shutdown for native tests.
44e26b7 adds regressions: structured hint, invalid URL, license-free public
listing, strict admission preserved, automatic registry/frontier and public
projection without general-audience certification. 3a63da6 upgrades existing
verify_real_discovery.py to drive the actual SearchGateway WSGI request
and progressive polling with the real Discovery worker on an empty
disposable PostgreSQL DB. No new index, crawler, queue, category restriction
or provider requirement. No production mutation.

Buildkite #8 passed 50 native demand and provider-admission tests,
then ran five real free-provider queries, initially zero matches and
first responses empty, no operator seed or mocked live response:
ocean currents 5.033s, python tutorials 9.037s, classical music
11.046s, cricket 5.024s, shah rukh khan 5.021s; each acquired a
source-page result through the gateway. Ten real provider calls;
Archive and Sepia only. Background WAT automatically nominated one
origin and queued four jobs. At final query response nine unique
public projection rows; no final post-cleanup total. Mean first
verified result time 7.03s. All 5 queries returned nonempty but
no judged relevance/full long-tail workload, no production deployment,
no release pass. Existing Google adapter was fixture-tested, not
live-tested: official Custom Search JSON API is closed to new customers
and existing customers must transition by January 1, 2027. See
https://developers.google.com/custom-search/v1/overview and
https://developers.google.com/search/docs/essentials/spam-policies.
Use only authorized access and free quota; do not scrape Google results
without permission or invent a working credential. Prior snapshot #6
remains available for background acquisition; production unchanged.
Build evidence: https://buildkite.com/inzy/mobster-stage-1-verification/builds/8


### Stage 1 — public publisher metadata formats (2026-12-17 IST)

Hosted #13 at e0a38a6 passed 69 focused native tests; an empty disposable
index returned one actual ranked YouTube source-page result for the query
"python tutorials in hindi" (first response 2.991 s, 1 visible record and
1 domain). General web hints via anonymous Firecrawl, not Sepia or Archive;
9 hints, 7 relevant, 1 ordinary crawlable; WAT found 16 shape-only hints,
6 newly nominated origins and 12 jobs, no second observed serving domain.
No release pass. Build: https://buildkite.com/inzy/mobster-stage-1-verification/builds/13

The previous registered oEmbed validation was only on the non-HTML provider
lane. Existing durable watch workers now also recognize unambiguous canonical
primary-video Open Graph metadata, or independently verify a registered
same-origin oEmbed API after inconclusive public HTML. Both are public
metadata-only, preserve existing human/blocked decisions via the shared
admission path, store provenance and leave unknown duration unset. No
network fetch of player or thumbnail, HTML execution, manual source list,
new queue or index. Explicit opt-outs/access restrictions and robots remain
binding; strict screening does not use these alternatives. Cached published
registry is optional and failures do not prevent HTML validation. Tests
cover previously unseen publishers, opaque URLs, conflicting/nonvideo
signals and the existing PostgreSQL demand/frontier/projection. Broader
live workload scheduled on the existing isolated Buildkite pipeline;
actual outcome to be recorded separately. Stage 1 remains active.

Hosted #14 at 2e99204: 71/71 focused native tests passed (2.040 s).
Three real cold-index queries used anonymous web hints only: Hindi Python
1 result in 3.013 s (YouTube); ocean currents documentary 0 results after
25.096 s (5 ranked hints, 4 domains, three queued; PBS robots denial and
other pages inconclusive); independent animated short films 0 after 5.035 s
(9 returned hints, ALL removed by serving-rank filtering before crawl).
1/3 nonempty, one serving publisher, 9 automatically nominated origins,
18 durable jobs at final query, 1001 raw documents but only 1 public
visible. Raw snapshot growth is not searchable coverage. #14 job exited 0
because measurement executed; live coverage and release gates false.
https://buildkite.com/inzy/mobster-stage-1-verification/builds/14

Fix the last failure mode within Stage 1: keep strong ranked hints first,
then add a bounded shortlist of independent, weaker web nominations when
title-based serving relevance is missing. Prioritize publishers not already
represented, then topic overlap, one extra candidate per publisher and six
extra candidates maximum. No weaker hint enters the index directly; the
original publisher must establish real video metadata, and normal serving
relevance remains unchanged. Strict screening and catalogue behavior are
unchanged. Targeted native and live regression to follow.

Hosted #15 at 7fa2f6b: 72/72 native tests passed in 1.836 s, including
new regression proving weaker titles can nominate unseen origins while
only independently observed titles become searchable. Live repeat of
"independent animated short films" from an empty disposable index:
9 hints across Vimeo, Cartoon Brew and YouTube, 0 strong title matches,
3 shortlisted by new code, 2 demand jobs enqueued. Vimeo robots denied,
Cartoon Brew transport exclusion, YouTube publisher JSON lacked eligible
metadata; no verified serving result after 26.816 s. WAT 14 weak hints,
4 additional origins and 10 jobs; final measured 6 origins, 12 durable
jobs, 12 topical hints, 8 withdrawals and 4 pending, 0 search documents
and 0 public serving domains. Job succeeded in measuring; coverage and
release gates false. No seeded content, new authority, or production
mutation. https://buildkite.com/inzy/mobster-stage-1-verification/builds/15

Next Stage 1 blocker: improve authorized public discovery source yield and
transport/metadata eligibility (distinguish explicit opt-outs from benign
headers, preserve denials; no bypass); continue actual gateway checks on
independent natural workloads. Google lane still not live verified. Do not
present successful scheduling or native fixtures as broad search coverage.


### Stage 1 — actual publisher transport and primary schema repair

Audit of active PR #161 at 1d7bd52 and canonical baseline 82857c2 found
three independent live-path gaps: any percent escape in an applicable
robots rule globally denied unrelated unencoded URLs; the transport
rejected even explicitly unrestricted X-Robots-Tag values; valid primary
schema videos had to duplicate Open Graph, canonical, explicit free-access
and duration fields. The latter requirement was stricter than the existing
public OG/oEmbed lanes. Correct the transport to normalize valid unreserved
ASCII escapes in robots patterns per RFC 9309/3986, keep encoded reserved
bytes literal, reject malformed escapes and retain the existing conservative
no-encoded-request policy. Recognize only unrestricted robots response
headers; explicit restrictions, unknown directives, cache privacy and all
DNS/TLS/robots checks remain binding. Log only the exclusion category and
host. No bypass of access controls or paid access.

Public video metadata can now establish primary identity through exact
publisher VideoObject.mainEntityOfPage or page mainEntity evidence, or
explicit primary-video Open Graph with a matching canonical/og:url.
Conflicting identity, article/multiple-video evidence and explicit access
or retention restrictions remain rejected. Missing duration is unknown;
unknown accessibility is metadata-only, not an access/reuse grant. Strict
admission behavior is preserved. Permanent 301/308 watch moves can nominate
one new destination through the original durable demand frontier; do not
follow redirects at the network layer or serve the old URL. Independently
check destination robots, HTTPS/URL policy, origin leases and video evidence.
Temporary, private, denied, unsafe and tokenized redirect targets stay
excluded. No static publisher additions, manual indexing, new crawler or
serving-ranker changes. Reference: https://www.rfc-editor.org/rfc/rfc9309
and https://developers.google.com/search/docs/crawling-indexing/robots-meta-tag.
Build #16 at e4b4e78 failed one new robots regression (obsolete global
percent-rule rejection remained); corrected at 3bb0069. Build #17 passed
89/89 focused native tests, including sitemap transport, exact primary
schema and permanent-move durable frontier regressions. Two live web-only
queries from empty disposable PostgreSQL returned zero serving videos:
independent animated short films 26.844s; marine biology lectures 26.215s.
First query: 9 hints, 3 shortlisted, 2 demand jobs, 6 origins/12 total jobs.
Vimeo now passed robots policy but returned cache privacy headers, as did
Cartoon Brew and Rediff. Second query: 8 hints, 7 strong, 3 ordinary jobs,
Alison and Coursera cache privacy, PBS LearningMedia inconclusive; final
9 origins, 15 jobs (10 withdrawn/5 retry), 0 raw and public documents.
No denials bypassed. The job measured successfully; release and coverage
gates false. https://buildkite.com/inzy/mobster-stage-1-verification/builds/17
Stage 1 active.


### Stage 1 — connect live verified video descriptions to contextual index

Existing snapshot ingestion preserves publisher-authored video descriptions
for contextual retrieval, but the live watch/public API paths discarded
these fields and public upserts cleared the existing column. Retain only
bounded descriptions from independently verified primary schema/OG/API
metadata through the existing video_description column and contextual
ranker. No provider search snippets or query words copied as publisher
metadata. The oEmbed-only lane previously discarded a valid independently
verified video when its title did not satisfy the submitted query; retain
that actual metadata just as the durable watch queue does. The shared
serving ranker still decides relevance; unrelated records do not become
search results. Check explicit source decisions again under transaction
before persisting. No new index, migration, ranker, publisher list, or
serving relevance relaxation. Tests cover query title/description context
and prevent hint leakage. Live repeat of previously empty workload planned.


### Stage 1 — discovery-only public document paths (2026-12-17 IST)

Build #18 at 1691626: 91/91 native regressions passed. Live repeat
"independent animated short films" 26.780s: 9 independent URL hints, 3
shortlisted, 2 demand jobs; 6 nominated origins, 12 durable jobs (6 withdrawn,
6 pending). The original publisher JSON independently verified and indexed
1 real primary video but normal serving relevance rejected it for the
submitted query. 1 public metadata record/1 domain, 0 relevant results.
No release or coverage pass. Build #18 passed measurement, not search
coverage: https://buildkite.com/inzy/mobster-stage-1-verification/builds/18.

Audit of AGENTS/roadmap, replacement and release docs, PR #161 at 1691626,
source adapters, demand selection, original watch/frontier/registry policy,
projection/ranker and #18 logs: general web returned document and directory
URLs were discarded by the video-only row/URL policy before any discovery
could occur. A document may point to independently hosted actual videos.
Keep this as a separate *hint type*, not a serving content type. Nominate
up to four extra distinct public landing origins per search response after
video candidates, only in the public metadata lane, into the existing
origin and watch job queue. URL structure is the same HTTPS, no-query,
no-credential, no-file, non-private policy. Explicit source, robots, header
and privacy denials remain binding. The existing one-hop demand expansion
uses bounded hyperlink/explicit VideoObject.url/mainEntityOfPage candidates
and independently validates each child; never fetch an embed, stream or
thumbnail as a child, never admit the document itself or copy provider
snippets to the index. No new queues, migrations, fixed publisher list,
manual video seeds or relaxed serving relevance. Strict screening skips
document nominations. Google structured URL adapter can nominate these
when authorized; no live Google credentials or paid access. Optional
Mwmbl/Marginalia API terms were reviewed; no new noncommercial-licensed
search-result dependency added. Sources: https://developer.mwmbl.org/terms/
and https://about.marginalia-search.com/article/api/.
Local regression on the actual PR source exposed a root path issue: allow
both empty root and `/` in discovery-only URL validation. Corrected and
added coverage for both forms. 22/22 runnable WatchTests passed (fixture
transport, including landing discovery and opt-outs); one pre-existing
privacy-keyword test could not execute because wordfreq is unavailable in
this executor. PostgreSQL and live publisher validation remain unverified
for this commit. Hosted Buildkite usage was approximately 2,730 Linux
AMD64 vCPU-minutes; account trial/billing allowance could not be verified,
so no additional potentially paid build was started. Prior live #18
measurements remain the latest evidence. Stage 1 active.

### Hostinger scheduling integration (2026-12-18 IST)

Owner authorized using the existing Hostinger hosting account without new
spend. Original Hostinger connector confirmed active Starter V3 shared
hosting, zero VPS instances, zero existing account cron jobs, and SSH off.
Do not enable SSH, touch the existing websites, buy hosting, or attempt to
run unsupported persistent Python/Rust workers on shared hosting.

Audit of current PR #161 at 92efe22, canonical 82857c2, current release
and replacement docs, WSGI gateway, Discovery.maintain/scan, durable
watch queue, provider-budget coordination, Rust routes and existing
video_worker: maintenance starts lazily after a real search. Hostinger's
cron can serve as an external clock, but not as the actual crawler or
a guaranteed always-on runtime. Implement opt-in, bodyless authenticated
POST /internal/video-maintenance using a separate 256-bit secret and the
existing atomic PostgreSQL budget (one accepted wake per hour globally).
The trigger wakes the same existing maintenance worker, which owns
WAT discovery, watch jobs, expiry, renewals and sitemap rounds. No
manual query, provider list, second queue, crawler, database, ranker
or keepalive ping. Acceptance (202) only means scheduled; it cannot
certify completed work or broader search coverage. Repeated/invalid
requests are rejected without starting work. The route defaults off
without a valid token and enabled search gateway. Deploy only after
the existing release gates; no production or Hostinger writes yet.
An initial schedule of one real maintenance wake every two hours is
proposed, not installed. Use a private secret configuration outside web
roots and cron commands; never transmit secrets in URL parameters or
commit them. Do not assume Render free hosting or shared hosting
delivers persistent/background-crawler capacity. Verify observed
frontier progress before activation; no artificial traffic to prevent
idle shutdown.

Actual local verification: 29 runnable focused tests passed (23 WatchTests
including mocked wake reservation, six trigger HTTP tests); one added
native PostgreSQL cross-instance cooldown test skipped because the native
runtime/driver is unavailable. One pre-existing wordfreq-dependent privacy
test excluded due to unavailable dependency. Python syntax compilation
passed. The exact existing atomic reservation SQL passed read-only EXPLAIN
against the Neon rehearsal branch at schema 092; no records written. Live
Hostinger cron, actual backend wake and fresh publisher coverage remain
unverified. This is auxiliary infrastructure work, not Stage 1 completion.

### Rehearsal schema upgrade and actual SQL smoke (2026-12-18 IST)

On PR #161 at 8333afe and canonical 82857c2, audited the exact migration
runner, migrations 090–095, existing admission views, contextual query
and hint promotion paths, and current rehearsal ledger. Using the
existing Neon mobster-native-migration-rehearsal branch only, confirmed
92 contiguous recorded versions, all with checksums; current checked-in
090–092 digests matched the ledger. Applied the exact additive 093–095
SQL bodies and their canonical SHA-256 ledger entries atomically in one
guarded transaction under the existing migration advisory lock namespace.
No prior ledger rows were rewritten. Independently read back 95 versions,
zero null checksums, the correct 093–095 digests, both view descriptions,
watch hint column and both GIN indexes. All 884 raw metadata rows,
624 public records / 20 domains and both existing watch jobs remained
unchanged across the transaction. No new publisher/manual indexing,
no production mutation, no full historical comparison of checksums
001–089 or execution of the native Python migration runner claimed.

Actual read-only PostgreSQL execution of SQL generated by the current
search_index and promote_discovery_hints functions: three pre-existing
exact-title positive controls retrieved their existing matching records
(3/3); independent animated short films, ocean currents, Python
tutorials in Hindi each retrieved zero candidates from this retained
rehearsal index (0/3). The pending-hint shortlist for animated short
films also had zero candidates. These were SQL-layer smoke checks,
not live publisher discovery, not gateway/ranking verification, not
new query coverage, and not a release pass. Tested the exact existing
hourly reservation SQL using a temporary named budget key in a
rehearsal savepoint: first reservation returned one row, second zero,
rolled back to the savepoint with zero residual rows. Cross-process
native WSGI/maintenance/worker integration remains unexecuted.

Buildkite current billing-period raw hosted usage calculated as
approximately 3,811 Linux AMD64 vCPU-minutes; actual remaining free
allowance still unverified. No additional potentially paid hosted
job triggered. Native PostgreSQL driver/cluster unavailable in local
executor. Hostinger cron not installed; deployed service must pass
release gates before activation. Stage 1 remains active.

### Stage 1 — isolated no-storage native verification runner (2026-12-18 IST)

The repository is public. The four pre-existing Actions workflows are
manually disabled and remain untouched. The existing Buildkite pipeline's
automatic triggers are off; its actual remaining free allowance is still
unverified. GitHub's official billing documentation confirms that standard
GitHub-hosted runners are free for public repositories:
https://docs.github.com/en/actions/concepts/billing-and-usage .
Add an isolated, branch/path-scoped standard Linux verification recipe to
the current PR only. The job checks public-repository status, uses no
secrets, cache/artifact uploads, APK, production endpoints or deployment,
and has a hard timeout; there is no recurring schedule. It runs the
existing focused native suites (including the maintenance trigger), then
the existing actual SearchGateway verifier against a fresh disposable
PostgreSQL index, with the prior failed natural query plus two independently
chosen topic queries. It uses only the existing authorized anonymous
general-web hint input and publisher validation paths, not preloaded or
manual data. Empty-result exit status remains a failed verification, not
a green release. Actual CI acceptance and results must be recorded after
the run; no native/live pass claimed here.

Actual isolated CI #1 (source a25908a):
https://github.com/inzyhere/UniversalVideoExtractor/actions/runs/50176182365
Standard Linux runner setup and 101/101 native regression tests passed
(3.712 s; no skips reported), including original durable demand, provider
admission, open-web, sitemap transport and maintenance-trigger suites.
The real gateway verifier then correctly exited 1 because the live result
gate was false. No preloaded rows, manual seeds, production or Hostinger
writes. In the same initially empty disposable index:

| Actual submitted query | Verified serving results | Elapsed | Public records | Public domains |
| --- | ---: | ---: | ---: | ---: |
| independent animated short films | 0 | 25.158 s | 1 | 1 |
| how do glaciers shape valleys | 0 | 2.302 s | 1 | 1 |
| jazz guitar fingerstyle lesson | 1 | 5.038 s | 2 | 1 |

Each began with zero initial matches and zero first-response results.
Three actual anonymous general-web lookups returned 9, 6 and 10 adapter
hints. The first two produced only YouTube hints after adapter filtering;
the third produced hints from five hosts and two discovery-only landings,
then automatically queued four watch jobs and verified one relevant
YouTube result. The result title matches the submitted jazz guitar intent;
no independently judged relevance beyond that title evidence. At last
query response: two raw/public records, one public domain, eight
automatically nominated origins, ten durable jobs (3 withdrawn, 3 pending,
4 retry), ten topical hints. Counts are the final measured response,
not the post-cleanup corpus. One actual indexed primary video was unrelated
to its submitted query and correctly not served. WAT sampled eight
archives successfully, found ten shape-only candidates, automatically
nominated four origins and queued six jobs; no new serving domain from
those candidates measured. This verifies that the earlier multi-WAT
sampling works live, not that coverage is broad. Further publisher checks
showed explicit transport/robots exclusions, missing primary metadata
and no usable links on one discovery-only publisher landing. No denial
bypassed. The current runner removes the local native runtime bottleneck;
the actual Stage 1 bottleneck is publisher diversity and relevant
verified video yield from independent discovery inputs, not manual
indexing, test setup or the retrieval fixture suite. Google live access
remains unverified. Stage 1 active; coverage and release false.

### Stage 1 — adaptive publisher breadth in existing general web lookup

Audit: PR #161 head 62cf2a6, canonical base, global roadmap, root rules,
replacement/release docs, public discovery adapters, shared PostgreSQL
provider reservation and durable demand/frontier, existing verification
and isolated CI #1 logs. Two of three actual queries had only one
publisher in accepted Firecrawl hints (9 and 6, all YouTube); the third
had five hosts and one serving result. Rather than a hardcoded list or
a new engine, general web lookup now measures distinct accepted public
hint URLs. When at least four distinct hints exist and >=80% originate
from one normalized hostname, the next already-permitted anonymous
lookup uses the observed hostname as a one-shot excludeDomains filter;
a query explicitly naming that publisher stays unfiltered. Every
filtered request is followed by ordinary unrestricted discovery,
including if it is empty or errors. No extra calls, retry, scraping,
account credential, manual seed, static exclusion, topic restriction,
or serving-rank change. The existing per-provider shared reservation,
privacy checks, origin leases and live source-page validation still
apply. The single transient hostname is process-local, never attached
to an account or persisted as a new exclusion list; dispatcher restart
may lose this optimization, not a durable crawl job. The unfiltered
lookup remains the fallback and indexed videos remain eligible.
Official API domain filters:
https://github.com/firecrawl/firecrawl-docs/blob/main/api-reference/endpoint/search.mdx
Add fixture regressions for the one-shot transition, distinct hints,
explicit publisher query, failure and unchanged call count. Re-run the
same actual cold-index workload with the isolated free standard runner;
release remains false until observed results establish broader coverage.

Actual isolated CI #2 (24d3315):
https://github.com/inzyhere/UniversalVideoExtractor/actions/runs/50179012238
103/103 native regressions passed (3.552 s, no skips reported). First
query's nine accepted hints were entirely YouTube; the adaptive route
observed the dominant hostname. On the next authorized lookup for
"how do glaciers shape valleys", it actually sent the temporary
youtube.com exclusion. The remote request timed out after 7.148 s;
no second call was attempted and ordinary unrestricted lookup resumed
for the third query. Third lookup returned ten accepted hints from five
hosts, two discovery-only landings, four watch jobs, and one relevant
independently verified YouTube result. The actual filter activation is
verified, but successful filtered retrieval and broad result coverage
are not. Existing shared provider cooldown/failure accounting applied.
Exactly three provider calls for three queries; no new provider or
authenticated/paid request.

| Query | Verified results | Elapsed | First-response results |
| --- | ---: | ---: | ---: |
| independent animated short films | 0 | 26.858 s | 0 |
| how do glaciers shape valleys | 0 | 25.126 s | 0 |
| jazz guitar fingerstyle lesson | 1 | 2.614 s | 1 |

All began without initial matching records. Last measured response had
2 raw/public records, 1 public domain, 8 automatically nominated origins,
10 durable jobs (2 withdrawn, 6 pending, 2 retry), 10 topical hints.
WAT again sampled 8/8 files successfully (10 shape-only hints, 4
automatically nominated origins, 6 jobs). One observed response was
faster than CI #1 (5.038 s to 2.614 s), but the live runs vary; there is
no statistical performance or coverage improvement claim. The verifier
correctly failed with exit 1 (1/3 nonempty, only YouTube serving,
release false). This is a genuine failed live diversity attempt, not
a milestone pass. Next: improve resilience and independent publisher
yield within the existing authorized discovery/frontier; Google live
access remains unverified. No new manual data, production changes,
merge, APK or paid capacity. Stage 1 active; zero fully completed stages.

### Stage 1 — second authorized independent full-web hint input

Audit of PR #161 at af9f500, canonical 82857c2, AGENTS, binding
roadmap, replacement/release docs, existing discovery adapter and
provider-budget implementation, admission, watch jobs and original
publisher crawler, and actual CI #2 logs: the anonymous Firecrawl
lookup returned exclusively YouTube for the first query; its actual
diversity request timed out. Improving ranking cannot create missing
publisher metadata. Add the openly documented, keyless FreeSerp Global
full-web API as an optional query discovery hint input, behind the
existing MOBSTER_FREE_URL_DISCOVERY grant. This is not a new serving
engine nor a curated publisher list. Official docs explicitly invite
programmatic access, no account/key/billing, reasonable traffic and
identification: https://freeserp.ai/docs.php and https://freeserp.ai/ .
Identify MobsterVideoBot, reserve at most one request per five seconds
globally through the existing PostgreSQL provider budget, retain
existing private-query checks, fixed endpoint, no redirects, bounded
JSON and timeout. Reject silent fallback to the homepage profiles
index, oversize/malformed replies, unsafe URLs; only use public result
URL/title as a nomination. Original publisher evidence, access/robots
rules, durable queue, dedup, index and unchanged relevance required
before serving. No raw result text retained. Purili was investigated
but excluded because its https://puri.li/terms restrict use to personal
non-commercial purposes; not suitable for this product. FreeSerp
coverage/billing representations are from the operator's public docs,
not an SLA or independently measured corpus. Google authorization
remains unresolved.

Extend the existing isolated native verifier to select independently
authorized keyless sources, with the existing Firecrawl default unchanged.
Explicitly test FreeSerp alone from an empty disposable PostgreSQL index
with the same three submitted queries. No extra routine build trigger,
paid service, manual publisher, seeded video, production writes or
deployment. The CI workload remains gate-failing if actual coverage is
missing; no pass claimed until logs are observed.

Actual isolated CI #3 (eaf58b9):
https://github.com/inzyhere/UniversalVideoExtractor/actions/runs/50182437309
104/104 native tests passed (4.914 s). All three actual new independent
index calls succeeded in 1.723, 1.095 and 0.565 s respectively; 12, 10
and 12 accepted discovery hints from 11, 10 and 9 distinct hosts (30
unique hint domains overall). All three searches began with zero local
matches. At first query response 12 nominated origins/14 jobs; second
20/22; third 28/31, including automatic WAT nominations. Final 31 topical
hints, 20 retry, 10 withdrawn, 1 pending. WAT 8/8 sampled; 10 shape hints.
No raw/public video records, no serving domain, 0/3 nonempty results.
Query elapsed 25.982, 25.264, 26.778 s. The official API is now live
verified as a broad independent discovery input; these are discovery
coverage measurements, not relevant-video serving improvement. Actual
sources included festival, educational, music and other publishers;
several had no primary video evidence, 403/robots/transport denials,
or real links but no independently verified child. No bypass. CI exit 1
correctly keeps Stage 1 incomplete.

### Stage 1 — metadata-only child links from live publisher documents

Audit of CI #3 (eaf58b9), existing watch/link expansion, registered
oEmbed verification, shared budget, demand lease and source grant:
independent search found educational publisher www.rgs.org with an
observed watch link, but expand_demand_links only accepted HTML crawler
targets, so integration-policy HTML-excluded destinations were never
passed to the already implemented authorized JSON metadata lane.
Independent public evidence of the relevant link pattern:
https://www.rgs.org/schools/resources-for-schools/glaciation-and-geological-timescales/how-glaciers-shape-the-land-and-what-they-leave-behind
contains public YouTube video watch links while remaining an educational
document, not itself a video. Do not index that document or manually add
its URL. Canonicalize only already supported public single-video URL
formats on publisher anchor discovery. Extract the existing direct
publisher-JSON verifier into a shared helper and route eligible one-hop
linked watch URLs to the official registered same-origin JSON endpoint,
not HTML scraping. Existing cross-instance per-host reservation, active
demand generation, current explicit publisher grant, robots, independent
public evidence and serving relevance still apply. No raw query is
reconstructed or attached to the linked request. Ordinary independent
HTML child validation and strict-mode behavior stay unchanged. Fixtures
exercise an actual durable demand, nofollow exclusion, canonical link,
same-origin endpoint, new public child and no parent/search-hint admission.
Re-run the same existing isolated live workload to see if source-derived
link expansion actually returns more relevant videos.


Actual isolated CI #4 (856f0e4):
https://github.com/inzyhere/UniversalVideoExtractor/actions/runs/50183565495
105/105 native tests passed in 4.381 s, including the new linked
metadata-only demand regression. Three real independent index requests
succeeded (949/925/237 ms; 12/10/12 accepted hints, same 30 distinct hint
domains as #3). Real RGS watch-link observation proceeded through the
existing official publisher JSON route: log reports indexed=1 linked=True,
then verified_endpoint_children=1. Empty index grew to one verified public
record on one domain, versus zero on #3. No document admission, manual
seed or publisher-specific URL edit. This validates the repaired path
in live traffic, but not broad result retrieval: no tested query returned
a ranked video. The admitted child's title/relevance was not emitted
by the verifier, so do not infer why it did not match the query or claim
ranking is defective without further evidence. Last measured response
had 24 nominated origins, 25 durable watch jobs, 25 topical hints
(7 withdrawn, 16 retry, 2 pending), 1 raw/public record, 1 indexed domain,
0 served domains; WAT completion not reported in this run.
Query elapsed 25.146/25.085/26.413 s; all first responses empty. Live
gate correctly exit 1 (0/3 nonempty). Link-endpoint verification uses
the same existing synchronous JSON lane and active-demand fence; it
does not separately persist a durable child job. Next priority is actual
video-specific candidate yield and measured relevance from combined
authorized discovery inputs, including public declared video links,
without treating article pages or unverified hints as results. A
combined workload including previously proven catalogue inputs must
measure independent-web contribution separately; do not replace the
independent-coverage gate with catalogue-only success. No production,
merge, paid activation or APK. Stage 1 still active; 0 of 8 fully passed.


### Stage 1 — declared embedded video identity and combined cold-start verification

Audit of AGENTS, binding roadmap, replacement and release docs, canonical
82857c2, PR #161 at f95e8b7, latest CI #4 and the existing watch parser,
canonical URL helper, one-hop expansion, public publisher JSON verification,
persistent frontier and shared ranking: the last live workload observed
VideoObject declarations on several non-primary publisher documents without
outbound watch links. Existing expansion considered declared watch URLs but
discarded an explicit player declaration even when it encoded an exact known
public watch identity. Add narrow optional identity normalization for
single-video embedded URLs (YouTube and Vimeo formats). For public metadata
landing/uncertainty only, collect bounded explicitly declared iframe or
VideoObject embed identities as discovery hints and route the resulting
watch URL through the same original-publisher validation. Do not fetch
player URLs or arbitrary iframe origins, retain access tokens, accept
private hashes or playlists, relax parent opt-out/access checks, index a
document or infer playback rights. The generic arbitrary-publisher declared
watch-link and existing crawl mechanisms remain authoritative; neither
identity adapter defines the full engine's publisher coverage. Generic
declared watch URLs reuse the existing canonical watch normalization.
Regression fixtures cover valid mapping, negative cases, nofollow,
noindex, restricted parent, actual demand and independently verified child
indexing with no player HTML request.

Extend existing disposable live verifier to test the same three submitted
queries in separate empty databases with web-only FreeSerp and combined
FreeSerp + Sepia + Archive. The two isolated jobs run concurrently with
existing bounded provider budgets (at most two overlapping FreeSerp
requests, no provider quota bypass). Combined mode observes independent
publisher work even when a quicker input returns an initial result.
Log bounded newly verified public record titles, watch URLs and actual
persisted evidence categories so that nonempty serving and indexed-but-
unserved records are distinguishable. Categories are not causal source
attribution in combined mode; the isolated independent-only result is
reported separately and cannot be replaced by catalogue-only success.
No new source registry, manual seeds, production changes, merge, paid
service or APK. Actual live gate and stage completion remain unverified
until logs are examined.


Actual isolated CI #5 (4d966c9):
https://github.com/inzyhere/UniversalVideoExtractor/actions/runs/50215252372
Both native suites passed 107/107 (web-only 4.028 s, combined 4.898 s).
Web-only made 3/3 successful FreeSerp requests and at last response
reported 29 automatically nominated origins, 37 durable jobs (8 withdrawn,
22 retry, 7 pending), 1 verified record on 1 domain. Real Glasgow film
festival source led to an independently verified YouTube video titled
"GFF24 Industry: Animatic Live Pitch"; this public record did not match
the submitted query and was not served. Combined made 8 actual requests
(Archive and Sepia three each; FreeSerp one success, one ValueError and
one suppressed by existing backoff). It discovered 13 origins, 20 jobs
and 1 public record from an actual design publisher's linked video,
"Dear Basketball Trailer - Oscar Shorts 2018", not served for the
query. Thus the new link path works but both live workflows failed
0/3 nonempty, 0 served domains. No claim of relevance improvement.
The logs expose two separate acquisition defects: Archive returned zero
candidates on all three title-AND catalogue searches; Sepia returned
4/7/5 candidates but none passed the original query's rank. The original
90-second per-host metadata reservation may also postpone a later linked
verification without leaving a durable child job; no quota relaxation
or bypass is justified. Need preserve deferred child work within the
existing frontier, and keep independent-only coverage gate separate.

### Stage 1 — bounded catalogue recall without weakening serving relevance

Audit of current PR #161 4d966c9, canonical 82857c2, AGENTS, search roadmap,
replacement/release docs, native tests, CI #5, existing Archive query
builder, discovery adapter, ranking, and original publisher metadata
admission: exact title conjunction for every term resulted in 0/3
candidate sets on the actual long queries. Reuse the same Archive
advanced-search API once per demand lookup and its documented fielded
Boolean query grammar
(https://archivesupport.zendesk.com/hc/en-us/articles/360043648052-Search-Building-powerful-complex-queries).
Only the optional supplemental demand adapter uses a bounded title
combination recall expression (at least 60% of up to six literal terms,
minimum two) for unnumbered requests of three or more distinct words.
No extra request, cost, change to external provider UI/ranking, new
catalogue engine, manual URL, or relaxation of original full-query rank,
independent publisher verification, metadata type/access checks or
exact numbered/season behavior. Existing interactive Archive lookup
keeps strict title-conjunctive retrieval and sort; the discovery-only
broad query uses the endpoint's default search order. Re-run the same
combined test from an empty index, with the independent-only CI #5
result separately retained and unpassed. Combined results cannot
establish independent-open-web coverage. No production or paid changes.


Actual isolated CI #6 (f912492):
https://github.com/inzyhere/UniversalVideoExtractor/actions/runs/50216145010
108/108 native tests passed (5.366 s). All nine live input requests
succeeded; Archive returned 9, 7, 1 ranked hints (17 total versus zero
in #5). First query still had no independently admitted Archive result.
Second admitted two actual videos unrelated to glaciers ("How do
resident opinions shape community programs?" and "Carrie Mae Weems:
How do you shape an idea?"). Third admitted a jazz guitar lesson
whose title lacks the requested fingerstyle qualifier. None was returned
by serving retrieval. A real linked trailer was also indexed but unserved.
Final 30 origins, 57 durable jobs (12 withdrawn, 27 pending, 18 retry),
4 verified public records on 2 domains, 0/3 nonempty, 0 served domains;
elapsed 25.331/25.175/25.180 seconds. These were separately independently
verified public videos, but acquisition relevance failed: interrogative
framing words were counted as substantive matches. Do not claim result
coverage improved.

### Shared-contract defect — question framing and verified context

Audit of native #6 logs, existing query rank, SQL index candidate
retrieval, demand scheduling and Archive item verifier confirms a
cross-stage shared defect: question framing ("how do") contributed two
of the three matching words to irrelevant catalogue recall. Fix before
more acquisition by a conservative shared topic projection for
recognized leading English question frames only with at least three
remaining content terms and no digits. Retain original query and
exact original title priority; no changes to numbered, short and
non-question queries, privacy gate, or interactive provider lookup.
Use the same projection in demand recall/hint promotion, canonical
SQL submitted search and the canonical ranker/context matching.
Preserve all actual topic terms for serving candidate retrieval.
Archive context must come from the independently fetched publisher
movie metadata, bounded using the existing description contract,
not external search snippet. Use that verified context in the existing
ranker before persistence. Native tests demonstrate rejecting the
actual false-positive pattern, retrieval/ranking agreement including
exact-question title ordering and context, preserving numbers and
short titles, and bounded independently verified description.
This is a confirmed shared-contract defect, not permission to begin
unrelated Stage 5 work or lower the Stage 1 release gate.


Actual isolated CI #7 (9cd565f):
https://github.com/inzyhere/UniversalVideoExtractor/actions/runs/50216893712
110/110 native regressions passed (5.775 s). All nine actual lookup
requests succeeded. Archive returned 9/0/1 ranked hints, eliminating
the previous glacier-query seven framing-word matches and both unrelated
public video admissions. FreeSerp returned 12/10/12 hints; the corrected
glacier topic rank recognized 2 relevant hints rather than 1 previously.
Sepia returned 4/7/5 hints, none ranked relevant. First query independently
indexed the linked "Dear Basketball Trailer - Oscar Shorts 2018" and
third indexed "MDBG Delta Blues Guitar Lesson: Jazz, Django Reinhardt:
TEARS"; neither matched the strict serving retrieval. Second query
indexed no record and did not admit either previously observed unrelated
video. Final 29 automatically nominated origins, 37 durable watch jobs
(4 pending, 11 withdrawn, 22 retry), 37 topical hints, 2 independently
verified public records across 2 domains, zero served domains. Actual
query elapsed 25.329/26.997/25.146 s, all initially empty and all final
results empty; exit 1. Question defect is native- and live-verified for
the observed false-positive admission, but serving coverage is not
improved. Records and counts are isolated-run measurements, not
production corpus growth. No Google credential or live Google access,
manual index, new paid service, merge, APK or production change.
Stop treating hint-count gains as stage completion. Remaining high-
priority concrete blocker: metadata-only child candidates are dropped
when the existing shared publisher reservation is held (e.g. the earlier
verified YouTube document link consumed the budget before RGS was
observed). Preserve these as independently revalidated durable jobs
in the existing frontier instead of bypassing quota or creating a
parallel crawler. Independent video-specific search inputs and actual
broad-query relevance remain unpassed; 0/8 stages fully verified.

### Stage 1 — preserve deferred publisher metadata jobs

Audited canonical 82857c2 and PR #161 cf549c37, root AGENTS, roadmap,
replacement/release contracts, shared PostgreSQL frontier, demand dispatch,
maintenance worker, existing metadata registry and source policy, sitemap
leases, ranking/serving projection and prior actual CI #7. The synchronous
metadata-only endpoint verification path discarded direct or discovered
child URLs whenever the shared publisher reservation was unavailable.
It also did not leave a durable refresh job. Move these candidate URLs
into the existing watch-source, watch-job and validation tables. A worker
must still independently resolve a current official same-origin JSON
endpoint and enforce existing publisher/robots/privacy/access policy.
Metadata-only origins are excluded from sitemap and strict HTML scheduling;
the general open-web HTML crawler is unchanged. No new provider list,
credential, migration, parallel crawler, manual index or relaxed rate
limit. Preserve eligible pending/retry jobs (and demand associations) while
the existing 90-second publisher budget is held; dedupe, enforce disabled
sources, guard leases, atomically persist bounded child expansion, retry
with existing backoff, and revalidate or withdraw via the existing public
projection. No raw search terms are added to publisher metadata requests.

Implementation 9ed5f3a, portable SQL correction 098c5f9. CI #8
(50218759220) failed native tests because the runtime did not support
ends_with(text,unknown); replaced with a portable suffix predicate and
reran the same suite. CI #9 (50218931738) native regression step passed
(111/111 tests in 4.888 seconds). Includes mocked
publisher responses in a real disposable database: shared cooldown,
late demand coalescing, demand expiry/restart, verification, strict/sitemap
exclusion, withdrawal, disabled source and atomic link expansion.
Added a bounded post-query observation window
with read-only gateway checks, no seed records, clock changes or forced
worker wakes; retain the immediate cold-query gate independently. No
Google live access, production change, merge, APK or paid service.

Actual CI #9 (098c5f9):
https://github.com/inzyhere/UniversalVideoExtractor/actions/runs/50218931738
111/111 native tests passed in 4.888 s. All nine external lookups succeeded.
At the final cold-query snapshot: 31 automatically identified origins,
59 persistent watch jobs (24 pending, 21 retry, 12 withdrawn, 2 review),
43 topic hints, 3 stored documents and 2 public-view records across 2
domains; 12 metadata-only jobs (1 verified, 11 pending with zero failures
and a 12-second shared host wait). Earlier snapshots had 4 then 6 such
jobs retained, not discarded. The actual scheduled worker subsequently
verified a second metadata-only video without a new query, forced wake,
manual clock advance or lowered publisher cooldown. At the separate
post-query snapshot, 2 metadata jobs were verified and 10 pending, all
zero failures, respecting the next 89-second shared host wait. The late
total public corpus was not separately measured. This establishes the
specific durable deferral and retry path with real publisher responses.
All three actual query responses remained empty (25.363/26.865/25.167 s),
and all three read-only late gateway queries also remained empty. Run
exit 1; release gate false. Further work must focus on actual relevant
independent video acquisition and current-demand prioritization, not
incrementing the queue size or compromising publisher rules. No Stage 1
completion, production or paid changes, Google live access, merge or APK.
