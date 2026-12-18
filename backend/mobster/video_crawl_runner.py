"""Run a bounded round of approved publisher jobs using durable DB leases.

Used by the API background scheduler and the operator CLI. A failed or expired lease cannot overwrite new progress.
"""
import argparse
import json
import os
import uuid
from urllib.parse import urlsplit

from .video_search import public_url
from .video_index import import_documents
from .video_sitemap_crawler import harvest
from .video_watch import landing_target, target
from .video_discovery_urls import metadata_only_origin, html_origin_predicate

MAX_SOURCES=5
MAX_MAPS=3
LEASE_SECONDS=900


def normalize_origin(value):
    if not public_url(value):
        raise ValueError("invalid publisher origin")
    p=urlsplit(value)
    if p.path not in ("","/") or p.query or p.fragment:
        raise ValueError("publisher origin only")
    return "https://"+p.hostname


def register(connection,origin, *, watch=False, ratings=False):
    # Explicit CLI operator action only. No automatic approval of crawled hosts.
    origin=normalize_origin(origin)
    if ratings and not watch:
        raise ValueError("editorial review requires watch permissions")
    with connection.cursor() as cur:
        cur.execute("""INSERT INTO mobster_video_crawl_source(origin,enabled,watch_allowed,editorial_ratings)
            VALUES (%s,true,%s,%s) ON CONFLICT(origin) DO UPDATE SET enabled=true,
            watch_allowed=excluded.watch_allowed,editorial_ratings=excluded.editorial_ratings,
                discovery_source='operator'""",
            (origin,watch,ratings))
    return origin


def open_web_target(url, *, metadata_evidence=False, discovery_landing=False):
    if not (target(url, metadata_evidence=metadata_evidence)
            or discovery_landing and landing_target(url)):
        return False
    # Both schedulers and the HTML observer enforce this same policy.
    return not metadata_only_origin(url)


def nominate_open_web(connection, urls, *, metadata_evidence=False, discovery_landing=False):
    """Schedule previously unseen public origins without granting editorial trust.

    Only trusted open-web discovery inputs may call this, never user-provided
    search strings or arbitrary API URLs. Actual network requests still pass
    the existing pinned transport and fresh robots check. Do not overwrite
    explicit operator decisions, including disabled sources.
    """
    origins = {}
    for url in urls:
        if not open_web_target(url, metadata_evidence=metadata_evidence,discovery_landing=discovery_landing):
            continue
        origins.setdefault('https://' + urlsplit(url).hostname, None)
        if len(origins) >= 128:
            break
    if not origins:
        return 0
    with connection.cursor() as cur:
        # Apply the eight-new-origin budget AFTER excluding every existing
        # registry entry. Known or disabled origins cannot starve discovery.
        # Preserve discovery order for selection and lock in origin order.
        cur.execute("""WITH unseen AS (
            SELECT t.origin FROM unnest(%s::text[]) WITH ORDINALITY AS t(origin,position)
            WHERE NOT EXISTS (SELECT 1 FROM mobster_video_crawl_source s
                              WHERE s.origin=t.origin)
            ORDER BY t.position LIMIT 8
        )
        INSERT INTO mobster_video_crawl_source
            (origin,enabled,watch_allowed,editorial_ratings,discovery_source)
        SELECT origin,true,true,false,'open-web' FROM unseen
        ORDER BY origin ON CONFLICT(origin) DO NOTHING
        RETURNING origin""", (list(origins),))
        return len(cur.fetchall())


def nominate_indexed_origins(connection):
    """Reuse fresh independently indexed watch metadata to find new origins."""
    with connection.cursor() as cur:
        cur.execute("""WITH candidates AS (
            SELECT d.watch_url,d.domain,d.observed_at,d.canonical_key,
                   row_number() OVER (PARTITION BY d.domain
                       ORDER BY d.observed_at DESC,d.canonical_key) AS position
            FROM mobster_video_search_document d
            WHERE d.admission_kind='primary_watch'
              AND d.observed_at>=now()-interval '30 days'
              AND d.domain NOT IN ('youtube.com','youtu.be')
              AND d.domain NOT LIKE '%.youtube.com'
              AND NOT EXISTS (
                  SELECT 1 FROM mobster_video_crawl_source s
                  WHERE s.origin='https://'||d.domain)
              AND NOT EXISTS (
                  SELECT 1 FROM mobster_video_search_safety_review r
                  WHERE r.canonical_key=d.canonical_key
                    AND r.classification IN ('blocked','restricted'))
        )
        SELECT watch_url FROM candidates WHERE position<=8
        ORDER BY position,observed_at DESC,canonical_key LIMIT 512""")
        urls = [url for url, in cur.fetchall()]
    return nominate_open_web(connection, urls, metadata_evidence=True)


def claim(connection):
    token=str(uuid.uuid4())
    with connection.cursor() as cur:
        cur.execute(f"""WITH due AS (
            SELECT origin FROM mobster_video_crawl_source s
            WHERE enabled AND next_due_at<=now() AND watch_after<=now()
              AND {html_origin_predicate()}
              AND (lease_until IS NULL OR lease_until<=now())
              AND NOT EXISTS (
                  SELECT 1 FROM mobster_video_watch_job j
                  JOIN mobster_video_validation v USING(watch_url)
                  JOIN mobster_video_demand d USING(fingerprint)
                  WHERE j.origin=s.origin AND j.due<=statement_timestamp()
                    AND v.deadline>now() AND d.expires_at>now())
            ORDER BY next_due_at,origin LIMIT 1 FOR UPDATE SKIP LOCKED
        )
        UPDATE mobster_video_crawl_source s
        SET lease_token=%s,lease_until=now()+%s*interval '1 second'
        FROM due WHERE s.origin=due.origin
        RETURNING s.origin,s.pending,s.seen,s.consecutive_failures""",(token,LEASE_SECONDS))
        value=cur.fetchone()
    if value is None: return None
    origin,pending,seen,failures=value
    return origin,token,pending,seen,failures


def finish(connection,job,documents,pending,seen,error,*,weak_candidates=(),video_candidates=None):
    origin,token,_,_,failures=job
    with connection.cursor() as cur:
        cur.execute("""SELECT origin FROM mobster_video_crawl_source
            WHERE origin=%s AND enabled AND lease_token=%s
              AND lease_until>now() FOR UPDATE""",(origin,token))
        if cur.fetchone() is None:
            return False
        # Index writes and checkpoint updates share a transaction. If either
        # fails the whole batch is replayable after lease expiry.
        count=import_documents(connection,documents)
        # Ordinary sitemap URLs are only crawl hypotheses. Persist a bounded
        # shortlist in the existing watch frontier in the same fenced
        # transaction; never import them as video metadata.
        if weak_candidates or video_candidates:
            from .video_frontier import enqueue
            from .video_sitemap_crawler import same_origin
            declared=[u for u in (video_candidates or {})
                      if open_web_target(u,metadata_evidence=True) and same_origin(u,origin)][:24]
            if declared:
                enqueue(connection,declared,0,metadata_evidence=True,hint_titles=video_candidates)
            hints=list(dict.fromkeys(u for u in weak_candidates
                if open_web_target(u) and same_origin(u,origin)))[:24-len(declared)]
            if hints:
                enqueue(connection,hints,0)
        if error:
            failures=min(failures+1,10)
            delay=min(86400,300*2**min(failures-1,8)) if pending else 86400
        else:
            failures=0
            delay=60 if pending else 86400
        cur.execute("""UPDATE mobster_video_crawl_source SET
            pending=%s::jsonb,seen=%s::jsonb,consecutive_failures=%s,
            next_due_at=now()+%s*interval '1 second',last_finished_at=now(),
            watch_after=now()+interval '60 seconds',
            last_error=%s,last_record_count=%s,lease_token=NULL,lease_until=NULL
            WHERE origin=%s AND lease_token=%s""",
            (json.dumps(pending),json.dumps(seen),failures,delay,error,count,origin,token))
    return True


def run_round(connection_factory,*,max_sources=MAX_SOURCES,harvester=harvest):
    if type(max_sources) is not int or not 1<=max_sources<=MAX_SOURCES:
        raise ValueError("invalid source budget")
    output=[]
    for _ in range(max_sources):
        with connection_factory() as db:
            job=claim(db)
        if job is None: break
        origin,_,pending,seen,_=job
        errors=[]
        weak=[]
        declared={}
        try:
            docs,following,done,requests=harvester(origin,pending or None,seen if pending else None,
                max_maps=MAX_MAPS,on_error=errors.append,on_weak_candidates=weak.extend,
                on_video_candidates=declared.update)
            error=errors[0] if errors else None
        except Exception:
            # No URL, raw payload or credentials in operational output.
            docs,following,done,requests=[],pending,seen,0
            weak=[]
            declared={}
            error="publisher_unavailable"
        with connection_factory() as db:
            accepted=finish(db,job,docs,following,done,error,weak_candidates=weak,video_candidates=declared)
        output.append({"origin":origin,"indexed":len(docs) if accepted else 0,
            "requests":requests,"pending":len(following),"checkpointed":accepted,
            "weak_hints_observed":len(weak),
            "declared_hints_observed":len(declared),
            "status":error or "ok" if accepted else "lease_lost"})
    return output


def main():
    parser=argparse.ArgumentParser(description="Bounded publisher video crawl rounds")
    sub=parser.add_subparsers(dest="command",required=True)
    reg=sub.add_parser("register",help="Explicitly approve a publisher after reviewing its terms")
    reg.add_argument("origin")
    reg.add_argument("--watch",action="store_true",help="Allow HTML validation and metadata retention")
    reg.add_argument("--ratings",action="store_true",help="Rely on reviewed publisher editorial ratings")
    disable=sub.add_parser("disable",help="Revoke publisher permissions and automatic admissions")
    disable.add_argument("origin")
    run=sub.add_parser("run")
    run.add_argument("--max-sources",type=int,default=MAX_SOURCES)
    args=parser.parse_args()
    import psycopg
    def connect():
        return psycopg.connect(os.environ["DATABASE_URL"],connect_timeout=5)
    if args.command=="register":
        with connect() as db:
            print(json.dumps({"registered":register(db,args.origin,watch=args.watch,ratings=args.ratings)}))
    elif args.command=="disable":
        with connect() as db:
            db.execute("""UPDATE mobster_video_crawl_source SET enabled=false,
                watch_allowed=false,editorial_ratings=false WHERE origin=%s""",(normalize_origin(args.origin),))
    else:
        print(json.dumps(run_round(connect,max_sources=args.max_sources)))

if __name__=="__main__":
    main()
