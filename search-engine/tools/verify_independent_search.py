"""Bounded independent acquisition and batch evaluation in disposable PostgreSQL.

Never publishes to a remote database. No catalogue lookups or WARC downloads.
Reuses local Parquet, explicitly requested bounded dataset rotation or
WAT/CDX samples, the existing lifecycle and serving index.
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "backend")]

from video_lifecycle import lifecycle, checked_snapshot
from video_dataset_rotation import cached_seed_files
from video_ingestion import read_lines
from lightweight_video_discovery import CRAWL, sample as sample_global_cdx
from mobster.crawled_video_snapshot import directory_manifest, directory_batches, import_snapshot
from mobster.migrations import apply_migrations, migration_status
from mobster.video_index import search_index
from mobster.video_search import identity, rank, tokens, contextual_query
from backend.tests.native_postgres import NativePostgres, native_available

QUERIES = ("cricket", "python tutorials", "shah rukh khan", "ocean currents",
           "classical music", "ABBA", "Blender", "हिंदी कहानी", "کرکٹ", "Suits season 1 episode 6")


# Synthetic intent probes, independent of the current corpus. These are
# illustrative, not sampled user traffic or relevance judgments.
INTENT_PROBES = (
    "woh movie jisme hero apni memory kho deta hai",
    "phone charging dikha raha hai par battery percentage nahi badh raha",
    "arijit ka wo gana jisme baarish wala scene hai",
    "pyhton me bina loop ke list reverse kaise kare",
    "old interview where SRK talks about rejection",
    "kal ke match ka last over",
    "اچھی اردو کہانی بچوں کے لیے",
    "बिना ओवन के चॉकलेट केक कैसे बनाएं",
    "how to fix blender render black screen after changing camera",
    "documentary about people living on floating villages in Cambodia",
    "เพลงไทยเก่า ผู้หญิงร้อง",
    "como reparar una cremallera que no cierra",
    "雨の日の東京の街を歩く動画",
    "that scene where two lawyers argue about a settlement suits",
    "beginner guitar fingerpicking without a pick slow tutorial",
    "why does my bike stop when i release the clutch",
)

# Additional diagnostics, not a new release requirement or discovery seeds.
MIXED_LANGUAGE_PROBES = (
    "AAI ko hindi translation kya hai aur iske maayne batao",
    "why does my phone ophen restart while charging",
    "pyhton की list reverse कैसे करें",
    "camera focus ठीक करने का easy तरीका",
    "ye Urdu shayari کا مطلب हिंदी में",
    "cómo cambiar el battery de mi laptop",
    "日本語 interview English subtitles",
    "SRK का old interveiw about acting",
)


def evaluation_queries(path=None):
    if path is None:
        return ([(q,"smoke") for q in QUERIES]
                +[(q,"synthetic_intent") for q in INTENT_PROBES]
                +[(q,"mixed_language_diagnostic") for q in MIXED_LANGUAGE_PROBES])
    with path.open("rb") as stream:
        raw=stream.read(65537)
    if len(raw)>65536:
        raise ValueError("query file exceeds evaluation budget")
    queries=list(dict.fromkeys(q.strip() for q in raw.decode("utf-8").splitlines()
                              if q.strip()))
    if not 1<=len(queries)<=200 or any(len(q)>300 or any(ord(c)<32 for c in q) for q in queries):
        raise ValueError("provide 1-200 distinct queries, each at most 300 characters")
    return [(q,"operator_supplied") for q in queries]


def report(**fields):
    print(json.dumps(fields, ensure_ascii=False), flush=True)


def historical_hints(snapshot):
    """Take a small, publisher-balanced sample of parser-eligible prior records."""
    lanes = defaultdict(dict)
    now = datetime.now(timezone.utc)
    for batch in directory_batches(snapshot, directory_manifest(snapshot), now):
        for doc in batch:
            host = doc[3]
            if host in ("youtube.com", "youtu.be") or host.endswith(".youtube.com"):
                continue
            if len(lanes[host]) < 4:
                lanes[host][doc[2]] = None
    groups = [list(lanes[host]) for host in sorted(lanes)]
    return [group[i] for i in range(4) for group in groups if i < len(group)][:128]


def snapshot_identities(snapshot, now):
    manifest = directory_manifest(snapshot)
    # This is a bounded local verification utility, not the serving index.
    if manifest[1] > 100000:
        raise ValueError("comparison snapshot exceeds verification budget")
    return {doc[0]: (doc[3], doc[-1])
            for batch in directory_batches(snapshot, manifest, now)
            for doc in batch}


def compare_snapshots(snapshot, baselines, now):
    current = snapshot_identities(snapshot, now)
    known = {}
    for baseline in baselines:
        previous = snapshot_identities(baseline, now)
        for key, value in previous.items():
            if key not in known or known[key][1] < value[1]:
                known[key] = value
    new = current.keys() - known.keys()
    overlap = current.keys() & known.keys()
    old_hosts = {value[0] for value in known.values()}
    new_hosts = {current[key][0] for key in new} - old_hosts
    return dict(baseline_records=len(known), current_records=len(current),
                identities_not_in_baselines=len(new), overlapping_identities=len(overlap),
                reobserved_identities=sum(current[key][1] > known[key][1] for key in overlap),
                domains_not_in_baselines=sorted(new_hosts),
                new_identities_on_new_domains=sum(current[key][0] in new_hosts for key in new))


def evaluation_inputs(snapshot, manifest, supplied_snapshots):
    # Each included input is an immutable local export, not new discovery.
    # Use the existing freshness- and domain-aware upsert; newest observation wins.
    included = []
    for supplied in supplied_snapshots:
        candidate = supplied.resolve()
        if supplied.is_symlink() or not candidate.is_dir():
            raise ValueError("invalid included snapshot directory")
        if candidate != snapshot and candidate not in [path for path, _ in included]:
            included.append((candidate, directory_manifest(candidate)))
    inputs = [(snapshot, manifest), *included]
    if len(inputs)>1 and sum(counts[1] for _, counts in inputs)>100000:
        raise ValueError("combined snapshot evaluation exceeds verification budget")
    return inputs


def result_coverage(results, primary_keys):
    """Attribute ranked identities to input membership, not discovery time."""
    primary = sum(identity(result["url"]) in primary_keys for result in results)
    return {"primary_snapshot_matches": primary,
            "included_snapshot_only_matches": len(results)-primary}


def install_disposable_semantic_schema(db):
    """Run the optional schema inside a verifier-owned transaction."""
    schema = (ROOT / "backend/optional_schema/video_semantic_search_v1.sql").read_text()
    statements = "\n".join(line for line in schema.splitlines()
                           if line.strip().upper() not in ("BEGIN;", "COMMIT;"))
    with db.transaction():
        db.execute(statements)


def prepare_semantic(db, *, max_batches, max_seconds):
    """Optional, local-only backfill on the verifier's disposable database."""
    from mobster.video_semantic_search import configured, refresh_batch
    start = time.monotonic()
    try:
        config = configured()
        if config is None:
            report(stage="semantic_setup", status="not_configured")
            return None
        encoder, threshold = config
        install_disposable_semantic_schema(db)
        after = None
        written = 0
        for _ in range(max_batches):
            if time.monotonic() - start >= max_seconds:
                break
            with db.transaction():
                db.execute("SET LOCAL statement_timeout='15000ms'")
                result = refresh_batch(db, encoder, limit=16, after_key=after)
            written += result["written"]
            after = result["next_after_key"]
            if after is None:
                break
        with db.transaction():
            count = db.execute("""SELECT count(*) FROM mobster_video_semantic_v1 v
                JOIN mobster_public_video_search_document d USING(canonical_key)
                WHERE v.model_id=%s AND v.source_title=d.title
                  AND v.source_description IS NOT DISTINCT FROM d.video_description""",
                (encoder.model_id,)).fetchone()[0]
        report(stage="semantic_setup", status="ready" if count else "empty",
               current_public_embeddings=count, written=written,
               max_batches=max_batches, soft_seconds=max_seconds,
               backfill_elapsed_ms=round((time.monotonic()-start)*1000,2),
               threshold=threshold, production_modified=False)
        return config if count else None
    except Exception as exc:
        report(stage="semantic_setup", status="unavailable", error=type(exc).__name__,
               production_modified=False)
        return None


def semantic_comparison(db, config, query, lexical_rows):
    """Compare bounded component retrieval, not gateway latency or judged relevance."""
    from mobster.video_semantic_search import recall
    encoder, threshold = config
    start = time.monotonic()
    try:
        # Isolate SQL errors so one optional lane cannot poison lexical checks.
        with db.transaction():
            db.execute("SET LOCAL statement_timeout='1500ms'")
            rows, more = recall(db, encoder, threshold, query, 0, 10, public_index=True)
        keys = {identity(row["url"]) for row in rows}
        semantic = rank(query, rows, semantic_keys=keys)
        lexical_results = rank(query, lexical_rows)
        fused = rank(query, [*lexical_rows, *rows], semantic_keys=keys)[:10]
        lexical_ids = {identity(row["url"]) for row in lexical_results}
        fused_ids = {identity(row["url"]) for row in fused}
        return dict(status="complete", semantic_count=len(semantic),
                    fused_count=len(fused), added_identities=len(fused_ids-lexical_ids),
                    recovered_empty_query=not lexical_results and bool(fused),
                    semantic_has_more=more, elapsed_ms=round((time.monotonic()-start)*1000,2),
                    fused_results=[dict(title=row["title"],url=row["url"],
                                        relevance_tier=row["relevance_tier"]) for row in fused])
    except Exception as exc:
        return dict(status="unavailable", error=type(exc).__name__,
                    elapsed_ms=round((time.monotonic()-start)*1000,2))


class RetrievalTrace:
    """Capture the actual shared retrieval statement, without altering it."""
    def __init__(self, db):
        self.db = db
        self.statement = None
        self.params = None
        self.sql_ms = 0.0

    def cursor(self):
        from contextlib import contextmanager
        @contextmanager
        def traced():
            with self.db.cursor() as cur:
                trace = self
                class Cursor:
                    def execute(self, statement, params):
                        if trace.statement is not None:
                            raise RuntimeError("unexpected second retrieval statement")
                        trace.statement, trace.params = statement, params
                        start = time.monotonic()
                        try:
                            return cur.execute(statement, params)
                        finally:
                            trace.sql_ms = (time.monotonic()-start)*1000

                    def fetchall(self):
                        start = time.monotonic()
                        try:
                            return cur.fetchall()
                        finally:
                            trace.sql_ms += (time.monotonic()-start)*1000
                yield Cursor()
        return traced()


def explain_retrieval(db, trace):
    """Bounded plan-only diagnostic on the disposable verifier database."""
    if trace.statement is None:
        return {"status":"no_statement"}
    try:
        with db.transaction():
            db.execute("SET LOCAL statement_timeout='1500ms'")
            result = db.execute("EXPLAIN (FORMAT JSON, COSTS TRUE) " + trace.statement,
                                trace.params).fetchone()[0]
        root = result[0]["Plan"]
        pending = [root]
        nodes = Counter()
        indexes = set()
        while pending and sum(nodes.values())<256:
            node = pending.pop()
            nodes[node["Node Type"]] += 1
            if node.get("Index Name"):
                indexes.add(node["Index Name"])
            pending.extend(node.get("Plans", []))
        return {"status":"complete","nodes":dict(nodes),"indexes":sorted(indexes),
                "estimated_rows":root.get("Plan Rows"),"estimated_cost":root.get("Total Cost"),
                "analyzed":False}
    except Exception as exc:
        return {"status":"unavailable","error":type(exc).__name__}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--binary", type=Path)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--parquet", type=Path)
    source.add_argument("--rotate-from-sample", type=Path, action="append", default=[],
                        help="exclude prior download plans and explicitly rotate the existing dataset")
    parser.add_argument("--candidate-file", type=Path, action="append", default=[],
                        help="reuse existing local discovery candidate files, including alongside explicit rotation")
    parser.add_argument("--dataset-partitions", type=int, default=1,
                        help="total completed partitions in this root; at most one new partition per cycle")
    parser.add_argument("--cycles", type=int, default=1,
                        help="bounded acquisition cycles, respecting the existing 300-second interval")
    parser.add_argument("--crawl-rounds", type=int, default=1,
                        help="bounded ingestion rounds per cycle, stop when no ready jobs remain")
    parser.add_argument("--dataset-mib", type=int, default=768,
                        help="maximum MiB for the explicitly requested new partition")
    parser.add_argument("--snapshot-only", type=Path, help="evaluate an existing local export without any crawl or network acquisition")
    parser.add_argument("--bootstrap-snapshot", type=Path, help="previous primary-video snapshot; live validation still required")
    parser.add_argument("--include-snapshot", type=Path, action="append", default=[],
                        help="include another existing primary-video export in the disposable evaluation index only; not crawl seeds")
    parser.add_argument('--postgres-locale', help='explicit locale for disposable PostgreSQL (for example C.UTF-8)')
    parser.add_argument("--compare-snapshot", type=Path, action="append", default=[],
                        help="prior local snapshot for coverage comparison, not crawl seeding")
    parser.add_argument("--query-file", type=Path, help="local UTF-8 query workload, one query per line; replaces default probes")
    parser.add_argument("--wat", action="store_true",
                        help="explicitly include existing bounded WAT discovery in acquisition")
    parser.add_argument("--lightweight-cdx",
                        help="explicitly include existing bounded CDX discovery: latest or collection ID")
    parser.add_argument("--retrieval-profile", action="store_true",
                        help="measure SQL and rank phases; include up to 12 estimated plans")
    parser.add_argument("--semantic-evaluation", action="store_true",
                        help="compare explicitly configured local semantic retrieval; optional, non-gating")
    parser.add_argument("--semantic-batches", type=int, default=64)
    parser.add_argument("--semantic-seconds", type=int, default=180)
    args = parser.parse_args()
    if args.lightweight_cdx and args.lightweight_cdx!='latest' and not CRAWL.fullmatch(args.lightweight_cdx):
        parser.error("invalid CDX collection")
    if not 1<=args.semantic_batches<=100 or not 1<=args.semantic_seconds<=600:
        parser.error("invalid optional semantic backfill budget")
    queries = evaluation_queries(args.query_file)
    if len(args.compare_snapshot) > 3 or len(args.include_snapshot) > 3:
        parser.error("at most three comparison and three included snapshots")
    if len(args.candidate_file) > 8:
        parser.error("at most eight cached candidate files")
    if args.snapshot_only is None and (args.binary is None or
            (args.parquet is None and not args.rotate_from_sample and not args.candidate_file
             and not args.wat and not args.lightweight_cdx
             and not cached_seed_files(args.root.resolve()/"work"))):
        parser.error("--binary and a discovery source or completed local dataset are required")
    if not 1 <= args.cycles <= 6:
        parser.error("verification supports one to six acquisition cycles")
    if not 1 <= args.crawl_rounds <= 6:
        parser.error("verification supports one to six crawl rounds per cycle")
    if args.snapshot_only and (args.rotate_from_sample or args.candidate_file or args.parquet or args.wat or args.lightweight_cdx or args.cycles != 1 or args.crawl_rounds != 1):
        parser.error("snapshot-only verification cannot acquire discovery inputs")
    if not 1 <= args.dataset_mib <= 2048:
        parser.error("invalid dataset budget")
    if not 1 <= args.dataset_partitions <= 32 or len(args.rotate_from_sample)>8:
        parser.error("invalid rotation plan bounds")
    if args.dataset_partitions!=1 and not args.rotate_from_sample:
        parser.error("--dataset-partitions requires explicit rotation")
    if args.parquet and args.candidate_file:
        parser.error("extract parquet separately before combining cached inputs")
    for key in ("DATABASE_URL", "MOBSTER_DATABASE_URL"):
        os.environ.pop(key, None)
    if not native_available():
        raise RuntimeError("native PostgreSQL required")
    import psycopg
    root = args.root.resolve()
    work = root / "work"
    work.mkdir(parents=True, exist_ok=True)
    if args.snapshot_only is not None:
        snapshot = checked_snapshot(work, args.snapshot_only)
        report(stage="snapshot_replay", network_acquisition=False, production_modified=False)
    else:
        dataset_options = {}
        candidate_files = list(dict.fromkeys(p.resolve() for p in args.candidate_file))
        cached = cached_seed_files(work)
        if cached:
            report(stage="discovery_input", mode="completed_local_datasets",
                   candidate_files=len(cached), dataset_download=False)
        if candidate_files:
            candidates = set(url for seeds in candidate_files for url in read_lines(seeds))
            report(stage="discovery_input", mode="cached_candidates",
                   candidate_files=len(candidate_files), candidates=len(candidates), dataset_download=False)
        if args.rotate_from_sample:
            prior = list(dict.fromkeys(p.resolve() for p in args.rotate_from_sample))
            collections = {json.loads((p / "download-plan.json").read_text())["crawl"] for p in prior}
            if len(collections)!=1:
                parser.error("rotation exclusion plans must belong to one collection")
            collection = collections.pop()
            dataset_options = dict(dataset_crawl=collection,
                                   dataset_mib=args.dataset_mib,
                                   dataset_partitions=args.dataset_partitions,
                                   existing_samples=prior)
            report(stage="discovery_input", mode="distinct_partition",
                   collection=collection, max_download_mib_per_partition=args.dataset_mib,
                   target_total_partitions=args.dataset_partitions,
                   existing_sample_plans=len(prior),
                   historical_seeds_used=bool(args.bootstrap_snapshot))
        elif args.parquet:
            seeds = work / "direct-publisher-seeds.txt"
            if not seeds.exists():
                subprocess.run([sys.executable, str(ROOT / "search-engine/tools/open_web_video_seeds.py"),
                                str(args.parquet), "--output", str(seeds), "--engine", "cli",
                                "--limit", "1000", "--per-domain", "8"], check=True)
            candidate_files.append(seeds)
        hints = historical_hints(args.bootstrap_snapshot) if args.bootstrap_snapshot else []
        report(stage="bootstrap", historical_hints=len(hints), live_validation_required=True)
        result = lifecycle(args.binary, root / "data", work, None, candidate_files,
                           auto_discover=True, wat=args.wat, federated=False,
                           lightweight_cdx=args.lightweight_cdx, run_cdx=sample_global_cdx,
                           pages=150, seconds=300, snapshot_hints=hints,
                           cycles=args.cycles, interval=300, crawl_rounds=args.crawl_rounds, **dataset_options)
        # A later idle cycle can have no export; retain the last actual
        # export from this invocation, never silently substitute old data.
        exported = result.get("latest_snapshot") or result.get("last_exported_snapshot")
        records = result.get("exported_records") if result.get("latest_snapshot") else result.get("last_exported_records")
        report(stage="acquisition", exported=records, cycles=args.cycles, max_rounds_per_cycle=args.crawl_rounds,
               frontier=result.get("frontier"), production_modified=False)
        if not exported or not records:
            report(passed=False, blocker="zero_primary_video_exports", batch_search="not_run")
            return 2
        snapshot = checked_snapshot(work, exported)
    manifest = directory_manifest(snapshot)
    now = datetime.now(timezone.utc)
    inputs = evaluation_inputs(snapshot, manifest, args.include_snapshot)
    included = inputs[1:]
    report(stage="evaluation_scope", primary_snapshot_records=manifest[1],
           additional_snapshots=len(included),
           additional_snapshot_records=sum(counts[1] for _,counts in included),
           network_acquisition_from_included_snapshots=False,
           production_modified=False)
    if args.compare_snapshot:
        report(stage="coverage_delta", **compare_snapshots(snapshot, args.compare_snapshot, now),
               baseline_scope="provided parser-eligible snapshots only",
               production_modified=False)
    checks = []
    controls = []
    primary_keys = set()
    with tempfile.TemporaryDirectory(prefix="mobster-independent-") as temp:
        pg = NativePostgres(temp, locale_name=args.postgres_locale)
        try:
            with psycopg.connect(pg.get_uri()) as db:
                locale_name, collation, encoding = db.execute(
                    "SELECT datctype,datcollate,pg_encoding_to_char(encoding) "
                    "FROM pg_database WHERE datname=current_database()"
                ).fetchone()
                report(stage="postgres_locale", lc_ctype=locale_name,
                       lc_collate=collation, encoding=encoding)
                apply_migrations(db)
                if not migration_status(db)["ready"]:
                    raise RuntimeError("local schema not ready")
                eligible = 0
                projection_diagnostics = Counter()
                metadata_diagnostics = Counter()
                for source_path, source_manifest in inputs:
                    for docs in directory_batches(source_path, source_manifest, now,
                            diagnostics=projection_diagnostics,metadata_diagnostics=metadata_diagnostics):
                        eligible += len(docs)
                        if included and source_path == snapshot:
                            primary_keys.update(doc[0] for doc in docs)
                        import_snapshot(db, docs)
                raw = db.execute("SELECT count(*) FROM mobster_video_search_document").fetchone()[0]
                visible, domains = db.execute(
                    "SELECT count(*),count(DISTINCT domain) FROM mobster_public_video_search_document"
                ).fetchone()
                report(stage="projection_diagnostics", snapshot_records=sum(counts[1] for _,counts in inputs),
                       counts=dict(projection_diagnostics), unique_database_records=raw,
                       public_records=visible, production_modified=False)
                with_description = db.execute(
                    "SELECT count(*) FROM mobster_public_video_search_document WHERE video_description<>''"
                ).fetchone()[0]
                report(stage="metadata_completeness", counts=dict(metadata_diagnostics),
                       scope="eligible records per snapshot shard, before cross-snapshot deduplication",
                       public_records_with_description=with_description,
                       contextual_retrieval_enabled=True, production_modified=False)
                report(stage="projection", eligible=eligible, raw=raw, visible=visible, domains=domains,
                       production_modified=False)
                if not visible:
                    report(passed=False, blocker="zero_public_index_records", batch_search="not_run")
                    return 2
                # The verifier creates and bulk-loads a new database on every
                # run. Refresh actual planner statistics before measuring;
                # do not rely on asynchronous autovacuum to have analyzed it.
                db.commit()
                with db.transaction():
                    db.execute("ANALYZE mobster_video_search_document")
                    db.execute("ANALYZE mobster_video_crawl_source")
                    db.execute("ANALYZE mobster_video_search_safety_review")
                report(stage="planner_statistics", status="analyzed",
                       scope="disposable evaluation database only",
                       production_modified=False)
                semantic_config = (prepare_semantic(db, max_batches=args.semantic_batches,
                                    max_seconds=args.semantic_seconds)
                                    if args.semantic_evaluation else None)
                db.commit()
                # Exact titles from the actual public projection are positive
                # controls, not additional coverage queries or fabricated data.
                samples = db.execute("""
                    SELECT DISTINCT ON (domain) title,watch_url,domain
                    FROM mobster_public_video_search_document
                    ORDER BY domain,canonical_key
                    LIMIT 20
                """).fetchall()
                for title, url, domain in samples:
                    rows, more = search_index(db, title, 0, 20, public_index=True)
                    results = rank(title, rows)
                    key = identity(url)
                    retrieved = any(identity(r["url"]) == key for r in rows)
                    ranked = any(identity(r["url"]) == key for r in results)
                    control = dict(query=title, domain=domain, expected_url=url,
                                   retrieved_count=len(rows), ranked_count=len(results),
                                   expected_retrieved=retrieved, expected_ranked=ranked,
                                   has_more=more)
                    controls.append(control)
                    report(stage="positive_control", **control)
                    if not retrieved:
                        lexemes = db.execute("""
                            SELECT title_tokens::text,
                                   plainto_tsquery('simple',%s)::text,
                                   plainto_tsquery('simple',%s)::text,
                                   title_tokens @@ plainto_tsquery('simple',%s)
                            FROM mobster_public_video_search_document
                            WHERE watch_url=%s
                        """, (" ".join(tokens(title)[:24]), title[:300],
                              title[:300], url)).fetchone()
                        if lexemes:
                            report(stage="retrieval_lexemes", domain=domain,
                                   indexed=lexemes[0], normalized_query=lexemes[1],
                                   raw_query=lexemes[2], raw_match=lexemes[3])
                report(stage="positive_control_summary", controls=len(controls),
                       expected_retrieved=sum(c["expected_retrieved"] for c in controls),
                       expected_ranked=sum(c["expected_ranked"] for c in controls))
                profile_plans = 0
                for query, workload in queries:
                    trace = RetrievalTrace(db) if args.retrieval_profile else None
                    start = time.monotonic()
                    rows, more = search_index(trace or db, query, 0, 10, public_index=True)
                    retrieved_at = time.monotonic()
                    results = rank(query, rows)
                    ranked_at = time.monotonic()
                    elapsed = round((ranked_at-start)*1000, 2)
                    identities = [r["video_id"] for r in results]
                    check = dict(query=query, workload=workload, count=len(results), retrieved_count=len(rows), elapsed_ms=elapsed,
                                 domains=len({r["domain"] for r in results}),
                                 duplicates=len(identities)-len(set(identities)), has_more=more,
                                 results=[dict(title=r["title"], url=r["url"],
                                               relevance_tier=r["relevance_tier"]) for r in results])
                    check["contextual_query_eligible"] = contextual_query(query)
                    check["contextual_tier_results"] = sum(r["relevance_tier"] in (27,28) for r in results) if contextual_query(query) else 0
                    if included:
                        check.update(result_coverage(results, primary_keys))
                    if trace is not None:
                        check["retrieval_profile"] = {
                            "sql_ms":round(trace.sql_ms,2),
                            "non_sql_retrieval_ms":round(max(0,(retrieved_at-start)*1000-trace.sql_ms),2),
                            "rank_ms":round((ranked_at-retrieved_at)*1000,2)}
                        if profile_plans < 12:
                            db.commit()
                            check["retrieval_profile"]["plan"] = explain_retrieval(db, trace)
                            profile_plans += 1
                    if args.semantic_evaluation:
                        db.commit()
                        check["semantic_comparison"] = (semantic_comparison(db, semantic_config, query, rows)
                                                        if semantic_config else {"status":"not_available"})
                    checks.append(check)
                    report(**check)
        finally:
            pg.cleanup()
    found = sum(bool(c["count"]) for c in checks)
    positive_control_pass = bool(controls) and all(c["expected_ranked"] for c in controls)
    # Extra language diagnostics supplement the established gate, not extend it.
    gate_checks = [c for c in checks if c["workload"]!="mixed_language_diagnostic"]
    gate_found = sum(bool(c["count"]) for c in gate_checks)
    structural_pass = positive_control_pass and gate_found == len(gate_checks) and not any(c["duplicates"] for c in gate_checks)
    if included:
        report(stage="query_coverage_attribution",
               queries_with_primary_matches=sum(bool(c["primary_snapshot_matches"]) for c in checks),
               queries_with_included_only_matches=sum(bool(c["included_snapshot_only_matches"]) for c in checks),
               queries_answered_only_by_included_snapshots=sum(c["primary_snapshot_matches"]==0 and c["included_snapshot_only_matches"]>0 for c in checks),
               attribution="ranked identity membership; not newly discovered or metadata provenance",
               production_modified=False)
    for workload in dict.fromkeys(c["workload"] for c in checks):
        subset=[c for c in checks if c["workload"]==workload]
        report(stage="workload_summary", workload=workload, queries=len(subset),
               nonempty=sum(bool(c["count"]) for c in subset),
               mean_ms=round(sum(c["elapsed_ms"] for c in subset)/len(subset),2),
               relevance_judged=False)
    if args.semantic_evaluation:
        comparisons = [c["semantic_comparison"] for c in checks]
        complete = [c for c in comparisons if c["status"]=="complete"]
        report(stage="semantic_comparison_summary", attempted_queries=len(comparisons),
               completed_queries=len(complete),
               semantic_nonempty=sum(bool(c["semantic_count"]) for c in complete),
               fused_nonempty=sum(bool(c["fused_count"]) for c in complete),
               recovered_empty_queries=sum(c["recovered_empty_query"] for c in complete),
               relevance_judged=False, release_gate_changed=False,
               scope="component comparison; not gateway page allocation or latency")
    report(stage="batch_summary", queries=len(checks), nonempty=found,
           structural_gate_queries=len(gate_checks), structural_gate_nonempty=gate_found,
           zero_result_rate=(len(checks)-found)/len(checks),
           mean_ms=round(sum(c["elapsed_ms"] for c in checks)/len(checks),2),
           positive_control_pass=positive_control_pass,
           structural_pass=structural_pass, topical_relevance_verified=False,
           evaluation_scope="combined_snapshots" if included else "primary_snapshot",
           release_passed=False, production_modified=False)
    return 0 if structural_pass else 3


if __name__ == "__main__":
    sys.exit(main())
