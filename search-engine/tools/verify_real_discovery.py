"""Exercise actual search requests against an empty disposable database.

No production connection, seeded video records, paid API calls, or mock provider
results. Uses the production SearchGateway, Discovery and maintenance worker.
Requires native PostgreSQL and psycopg. Results remain source-page metadata.
"""
import argparse
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from urllib.parse import urlencode, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.tests.native_postgres import NativePostgres, native_available
from backend.mobster.migrations import apply_migrations, migration_status
from backend.mobster.video_demand import Discovery
from backend.mobster.search_gateway import SearchGateway
from backend.mobster.video_discovery_providers import Provider, providers, crawlable_hint
from backend.mobster.video_crawl_runner import open_web_target
from backend.mobster.video_index import search_index
from backend.mobster.video_discovery_urls import metadata_only_origin
from backend.mobster.video_search import rank
import psycopg

QUERIES = ("ocean currents", "python tutorials", "classical music", "cricket",
           "shah rukh khan")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--web-only', action='store_true',
                      help='Test anonymous general open-web search without video catalogues')
    mode.add_argument('--combined', action='store_true',
                      help='Test authorized web inputs and existing video catalogues together')
    parser.add_argument('--web-input',action='append',choices=('firecrawl','freeserp'),
                        help='Authorized anonymous discovery input; repeat for more than one')
    parser.add_argument('--query', action='append', help='Independent submitted query; repeat for workload')
    parser.add_argument('--semantic-evaluation',action='store_true',
                        help='Test automatic embeddings with a provisioned local model on the disposable DB')
    parser.add_argument('--probe-query',action='append',default=[],
                        help='Additional read-only warm query, never sent to discovery')
    parser.add_argument('--drain-metadata-seconds', type=int, default=0,
                        choices=range(121), metavar='0..120',
                        help='Observe durable metadata retry after the cold-query window')
    args = parser.parse_args()
    if args.web_input and not (args.web_only or args.combined):
        parser.error('--web-input requires --web-only or --combined')
    queries = tuple(args.query or QUERIES)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if not native_available():
        raise RuntimeError("native PostgreSQL is unavailable")
    os.environ.pop("DATABASE_URL", None)
    os.environ.pop("MOBSTER_DATABASE_URL", None)
    os.environ["MOBSTER_FREE_URL_DISCOVERY"] = ",".join(dict.fromkeys(
        args.web_input or ["firecrawl"])) if args.web_only or args.combined else ""
    os.environ["MOBSTER_WEB_STRICT_ADMISSION"] = "false"
    events = []
    lock = threading.Lock()

    def instrument(provider):
        def lookup(query):
            start = time.monotonic()
            event = {"provider": provider.name, "query": query}
            try:
                rows = list(provider.lookup(query))
                ranked = rank(query,[r for r in rows if not r.get("_landing_page_hint")])
                event.update(hints=len(rows), relevant_hints=len(ranked),
                             discovery_only_landings=sum(bool(r.get("_landing_page_hint")) for r in rows),
                             hint_domains=sorted({r['domain'] for r in rows}),
                             relevant_domains=sorted({r['domain'] for r in ranked}),
                             crawlable_hints=sum(open_web_target(r['url'], metadata_evidence=crawlable_hint(r)) for r in ranked))
                return rows
            except Exception as exc:
                event.update(error=type(exc).__name__)
                if isinstance(getattr(exc, "code", None), int):
                    event["http_status"] = exc.code
                raise
            finally:
                event["elapsed_ms"] = round((time.monotonic()-start)*1000)
                with lock:
                    events.append(event)
                print(json.dumps(event), flush=True)
        return Provider(provider.name, lookup, provider.interval, web_hints=provider.web_hints)

    sources = [instrument(p) for p in providers()
               if (p.web_hints and (args.web_only or args.combined)
                   or not p.web_hints and not args.web_only and p.name in ("sepia", "archive"))]

    def evidence_kind(url, endpoint):
        # Diagnostic categories from the actual persisted publisher evidence.
        # In combined mode these cannot establish which input found the URL.
        p = urlsplit(endpoint or '')
        if p.hostname == 'archive.org' and p.path.startswith('/metadata/'):
            return 'archive_api'
        if p.path.startswith('/api/v1/videos/'):
            return 'video_instance_api'
        if endpoint == url:
            return 'publisher_watch'
        return 'publisher_metadata_or_sitemap'
    def metadata_jobs(db):
        origins = [o for o, in db.execute('SELECT origin FROM mobster_video_crawl_source')
                   if metadata_only_origin(o)]
        if not origins:
            return []
        return [{'url':u,'outcome':status,'failures':failures,'wait_seconds':wait,'in_flight':active}
                for u,status,failures,wait,active in db.execute("""SELECT j.watch_url,
                coalesce(j.outcome,'pending'),j.failures,
                greatest(0,extract(epoch FROM greatest(j.due,s.watch_after)-now()))::int,
                j.lease_id IS NOT NULL AND j.lease_until>now()
                FROM mobster_video_watch_job j JOIN mobster_video_crawl_source s USING(origin)
                WHERE j.origin=ANY(%s) AND s.enabled AND s.watch_allowed
                ORDER BY j.due,j.watch_url LIMIT 128""",(origins,))]

    checks = []
    late_checks = []
    with tempfile.TemporaryDirectory(prefix="mobster-real-") as directory:
        pg = NativePostgres(directory, locale_name='C.UTF-8')
        service = None
        try:
            def connect():
                return psycopg.connect(pg.get_uri())

            with connect() as db:
                apply_migrations(db)
                if apply_migrations(db):
                    raise RuntimeError('migration replay was not idempotent')
                if not migration_status(db)["ready"]:
                    raise RuntimeError("disposable schema not ready")
                from backend.mobster.migrations import _migration_files, _migration_sql_and_checksums
                ledger = {v: sorted(_migration_sql_and_checksums(path)[2])
                          for v,path in _migration_files(Path(__file__).resolve().parents[2]/'backend/migrations')}
                print(json.dumps({'accepted_migration_checksums':ledger}),flush=True)
                print(json.dumps({'migration_filenames':[path.name for _,path in
                    _migration_files(Path(__file__).resolve().parents[2]/'backend/migrations')]}),flush=True)
                initial = db.execute("SELECT count(*) FROM mobster_video_search_document").fetchone()[0]
                if initial != 0:
                    raise RuntimeError("expected empty index")
            semantic = None
            if args.semantic_evaluation:
                from verify_independent_search import install_disposable_semantic_schema
                from backend.mobster.video_semantic_search import configured
                semantic = configured()
                if not semantic:
                    raise RuntimeError('missing local semantic configuration')
                with connect() as db:
                    install_disposable_semantic_schema(db)
                started = time.monotonic()
                semantic[0].encode(['model warmup'],query=True)
                print(json.dumps({'local_model_load_ms':round((time.monotonic()-started)*1000),
                                  'experimental_threshold':semantic[1]}),flush=True)
            secret = os.urandom(32)
            service = Discovery(connect, secret, sources, public_index=True,semantic=semantic)
            gateway = SearchGateway(None, enabled=True, public_index=True, rust_enabled=False,
                                    index_connection_factory=connect, cursor_secret=secret,
                                    discovery=service, live_wait=True,semantic=semantic)

            def request(query,api=gateway):
                status = []
                body = api(dict(PATH_INFO='/search', REQUEST_METHOD='GET',
                                    QUERY_STRING=urlencode({'q':query,'limit':10})),
                               lambda code, headers: status.append(code))
                if status != ['200 OK']:
                    raise RuntimeError('search gateway failed: '+str(status))
                value = json.loads(b''.join(body))
                if not isinstance(value.get('results'), list):
                    raise RuntimeError('invalid search response')
                return value

            for index, query in enumerate(queries):
                with connect() as db:
                    before, _ = search_index(db, query, 0, 10, public_index=True)
                    before_total = db.execute("SELECT count(*) FROM mobster_public_video_search_document").fetchone()[0]
                    before_urls = {u for u, in db.execute("SELECT watch_url FROM mobster_public_video_search_document")}
                start = time.monotonic()
                first = request(query)
                first_elapsed = time.monotonic()-start
                first_hit = first_elapsed if first['results'] else None
                first_hit_ids = {r['video_id'] for r in first['results']}
                result = first
                polls = 0
                # Combined results may appear from one fast input before the
                # independent publisher work finishes. Observe that work too
                # within the same existing cold-query deadline.
                while time.monotonic()-start < 25 and (
                        not result['results'] or args.combined and time.monotonic()-start < 20):
                    if result.get('discovery') == 'limited' and not args.combined:
                        break
                    time.sleep(2)
                    result = request(query)
                    polls += 1
                    if first_hit is None and result['results']:
                        first_hit = time.monotonic()-start
                        first_hit_ids = {r['video_id'] for r in result['results']}
                with connect() as db:
                    indexed = db.execute("SELECT count(*) FROM mobster_video_search_document").fetchone()[0]
                    visible = db.execute("SELECT count(*) FROM mobster_public_video_search_document").fetchone()[0]
                    origins = db.execute("SELECT count(*) FROM mobster_video_crawl_source").fetchone()[0]
                    jobs = db.execute("SELECT count(*) FROM mobster_video_watch_job").fetchone()[0]
                    hints = db.execute("SELECT count(*) FROM mobster_video_watch_job WHERE hint_terms IS NOT NULL").fetchone()[0]
                    domains = db.execute("SELECT count(DISTINCT domain) FROM mobster_public_video_search_document").fetchone()[0]
                    outcomes = dict(db.execute("SELECT coalesce(outcome,'pending'),count(*) FROM mobster_video_watch_job GROUP BY 1").fetchall())
                    evidence = [{"url":u,"title":t,"domain":d,"evidence":evidence_kind(u,e)}
                                for u,t,d,e in db.execute("""SELECT watch_url,title,domain,publisher_sitemap
                                FROM mobster_video_search_document WHERE watch_url IN
                                (SELECT watch_url FROM mobster_public_video_search_document)
                                ORDER BY watch_url""") if u not in before_urls]
                    metadata = metadata_jobs(db)
                    result_urls = {item['url'] for item in result['results']}
                    new_served_evidence = [r for r in evidence if r['url'] in result_urls]
                check = {"query":query,"initial_results":len(rank(query,before)),
                         "first_response_results":len(first['results']),
                         "first_response_ms":round(first_elapsed*1000),
                         "first_hit_ms":round(first_hit*1000) if first_hit is not None else None,
                         "first_hits_still_visible":len(first_hit_ids.intersection(
                             r['video_id'] for r in result['results'])),
                         "first_discovery":first.get('discovery'),"discovery":result.get('discovery'),
                         "polls":polls,"indexed_total":indexed,"public_visible_total":visible,
                         "public_visible_before":before_total,"automatic_origins":origins,
                         "durable_watch_jobs":jobs,"topic_hints":hints,"public_domains":domains,"watch_outcomes":outcomes,
                         "metadata_jobs":metadata[:30],"metadata_job_count":len(metadata),
                         "new_public_evidence":evidence[:30],"new_public_evidence_count":len(evidence),
                         "new_served_evidence":new_served_evidence,"results":[
                             {"title":item["title"],"url":item["url"],"tier":item.get("relevance_tier")} for item in result['results']],
                         "result_domains": sorted({item["domain"] for item in result["results"]}),
                         "elapsed_ms":round((time.monotonic()-start)*1000)}
                checks.append(check)
                print(json.dumps(check,ensure_ascii=False),flush=True)
                # Respect the shared free-provider minimum interval.
                if index+1 < len(queries) and sources:
                    time.sleep(max(p.interval for p in sources)+0.1)
            # Observe the real scheduled worker without advancing its clock,
            # renewing demand or forcing a wake. Keep immediate coverage separate.
            if args.drain_metadata_seconds:
                with connect() as db:
                    pending = metadata_jobs(db)
                eligible = {j['url']:(j['outcome'],j['failures']) for j in pending
                            if j['outcome'] in ('pending','retry') and
                            (j['in_flight'] or j['wait_seconds'] <= args.drain_metadata_seconds)}
                deadline = time.monotonic()+args.drain_metadata_seconds
                print(json.dumps({'metadata_drain_initial':pending,'eligible':len(eligible)}),flush=True)
                while eligible and time.monotonic() < deadline:
                    time.sleep(min(2, max(0, deadline-time.monotonic())))
                    with connect() as db:
                        remaining = metadata_jobs(db)
                    if any(j['url'] in eligible and (j['outcome'],j['failures']) != eligible[j['url']]
                           for j in remaining):
                        break
                with connect() as db:
                    after = metadata_jobs(db)
                with connect() as db:
                    confirmed = db.execute("""SELECT domain,title FROM mobster_public_video_search_document
                        ORDER BY domain,title LIMIT 40""").fetchall()
                print(json.dumps({'metadata_drain_final':after,'verified_public_titles':confirmed},
                                 ensure_ascii=False),flush=True)
                read_only = SearchGateway(None,enabled=True,public_index=True,rust_enabled=False,
                                          index_connection_factory=connect,cursor_secret=secret,
                                          discovery=None,live_wait=False)
                for query in queries:
                    result = request(query,read_only)
                    late = {'query':query,'results':[{'title':i['title'],'url':i['url']} for i in result['results']],
                            'result_domains':sorted({i['domain'] for i in result['results']})}
                    late_checks.append(late)
                    print(json.dumps({'late_gateway_query':late},ensure_ascii=False),flush=True)
            if args.probe_query or semantic:
                # No provider calls or backfill in this phase. Close workers
                # before comparing retrieval modes on the same committed data.
                service.close()
                service = None
                with connect() as db:
                    committed = db.execute("""SELECT domain,title FROM mobster_public_video_search_document
                         ORDER BY domain,title LIMIT 40""").fetchall()
                print(json.dumps({'committed_public_titles':committed},ensure_ascii=False),flush=True)
                if semantic:
                    with connect() as db:
                        current,visible=db.execute("""SELECT count(v.canonical_key),count(*)
                            FROM mobster_public_video_search_document d
                            LEFT JOIN mobster_video_semantic_v1 v
                              ON d.canonical_key=v.canonical_key AND v.source_title=d.title
                              AND v.source_description IS NOT DISTINCT FROM d.video_description
                              AND v.model_id=%s""",(semantic[0].model_id,)).fetchone()
                    print(json.dumps({'auto_embeddings':current,'public_videos':visible}),flush=True)
                    if visible and not current:
                        raise RuntimeError('worker did not automatically index any embeddings')
                for mode,config in [('lexical',None),('combined',semantic)]:
                    if mode=='combined' and config is None:
                        continue
                    reader=SearchGateway(None,enabled=True,public_index=True,rust_enabled=False,
                        index_connection_factory=connect,cursor_secret=secret,semantic=config)
                    retained=0
                    for query in (*queries,*args.probe_query):
                        started=time.monotonic()
                        response=request(query,reader)
                        if query in queries:
                            original=next(check for check in checks if check['query']==query)
                            cold_urls={entry['url'] for entry in original['results']}
                            retained+=int(any(r['url'] in cold_urls for r in response['results']))
                        print(json.dumps({'warm_mode':mode,'probe':query,
                           'latency_ms':round((time.monotonic()-started)*1000),
                           'partial':response.get('partial'),
                           'hits':[(r['title'],r['domain'],r['relevance_tier']) for r in response['results']]},
                           ensure_ascii=False),flush=True)
                    print(json.dumps({'mode':mode,'cold_queries_retaining_a_hit':retained,
                                      'cold_queries':len(queries)}),flush=True)
        finally:
            if service is not None:
                service.close()
            pg.cleanup()
    passed = bool(checks) and all(c["results"] for c in checks)
    print(json.dumps({"queries_with_results": sum(bool(c["results"]) for c in checks),
                      "queries": len(checks), "provider_calls": len(events),
                      "served_domains": sorted({d for c in checks for d in c["result_domains"]}),
                      "gateway_requests":True, "initial_index_records":0,
                      "late_queries_with_results":sum(bool(c["results"]) for c in late_checks),
                      "late_queries":len(late_checks),
                      "web_only":args.web_only, "combined":args.combined,
                      "configured_discovery_inputs":[p.name for p in sources],
                      "all_queries_returned_results":passed, "release_passed":False,
                      "passed":passed}), flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
