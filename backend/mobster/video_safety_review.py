"""Trusted operator safety decisions and aggregate coverage audit.

No network fetch, no automated assertion of safety from text or a URL, and
no adult-access mode. Unknown/stale records stay in the index, not public
general-audience results. Execute only from an authorized backend process.
"""
from datetime import datetime, timezone
import argparse
import json
import os
import re
from pathlib import Path

MAX_ROWS=500
MAX_BYTES=2*1024*1024
CLASSES={"general","restricted","blocked","unknown"}


def apply_reviews(connection, reviews, *, source):
    if (not isinstance(reviews,list) or not 1<=len(reviews)<=MAX_ROWS
            or not isinstance(source,str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}",source)):
        raise ValueError("invalid review batch")
    prepared=[]
    seen=set()
    for item in reviews:
        if not isinstance(item,dict) or set(item)!={"canonical_key","observed_at","classification"}:
            raise ValueError("invalid review decision")
        key=item["canonical_key"]
        cls=item["classification"]
        if (not isinstance(key,str) or not 1<=len(key)<=2048 or key in seen
                or not isinstance(cls,str) or cls not in CLASSES):
            raise ValueError("invalid review decision")
        observed=datetime.fromisoformat(item["observed_at"])
        if observed.tzinfo is None:
            raise ValueError("review must bind to a timezone-aware observation")
        seen.add(key)
        prepared.append((cls,source,key,observed))
    with connection.cursor() as cur:
        for args in prepared:
            cur.execute("""INSERT INTO mobster_video_search_safety_review
                (canonical_key,reviewed_observed_at,reviewed_watch_url,reviewed_title,
                 reviewed_thumbnail_url,classification,review_source,reviewed_at,expires_at)
                SELECT canonical_key,observed_at,watch_url,title,thumbnail_url,%s,%s,now(),
                       now()+interval '30 days'
                FROM mobster_video_search_document
                WHERE canonical_key=%s AND observed_at=%s AND admission_kind='primary_watch'
                ON CONFLICT(canonical_key) DO UPDATE SET
                    reviewed_observed_at=excluded.reviewed_observed_at,
                    reviewed_watch_url=excluded.reviewed_watch_url,
                    reviewed_title=excluded.reviewed_title,
                    reviewed_thumbnail_url=excluded.reviewed_thumbnail_url,
                    classification=excluded.classification,review_source=excluded.review_source,
                    rating=NULL,rating_origin=NULL,
                    reviewed_at=excluded.reviewed_at,expires_at=excluded.expires_at
                WHERE mobster_video_search_safety_review.reviewed_observed_at
                      <=excluded.reviewed_observed_at""",args)
            if cur.rowcount!=1:
                raise ValueError("review no longer matches current observation")
    return len(prepared)


def coverage(connection):
    # Counts only; never print candidate titles, URLs or user history.
    with connection.cursor() as cur:
        cur.execute("""WITH current_docs AS (
            SELECT * FROM mobster_video_search_document
            WHERE admission_kind='primary_watch' AND observed_at>=now()-interval '30 days'
        ), decisions AS (
            SELECT d.domain,CASE WHEN r.classification='general' AND g.canonical_key IS NULL
                THEN 'unknown' ELSE coalesce(r.classification,'unknown') END AS classification
            FROM current_docs d LEFT JOIN mobster_video_search_safety_review r
              ON r.canonical_key=d.canonical_key AND r.reviewed_observed_at=d.observed_at
              AND r.reviewed_watch_url=d.watch_url AND r.reviewed_title=d.title
              AND r.reviewed_thumbnail_url=d.thumbnail_url AND r.expires_at>now()
            LEFT JOIN mobster_general_video_search_document g ON g.canonical_key=d.canonical_key
        )
        SELECT count(*), count(DISTINCT domain),
               count(*) FILTER (WHERE classification='general'),
               count(*) FILTER (WHERE classification='restricted'),
               count(*) FILTER (WHERE classification='blocked'),
               count(*) FILTER (WHERE classification='unknown')
        FROM decisions""")
        counts=cur.fetchone()
    return dict(zip(("eligible","publishers","general","restricted","blocked","unknown"),counts))


def admission_readiness(connection):
    """Mutually exclusive counts of blockers on fresh primary-watch metadata."""
    with connection.cursor() as cur:
        cur.execute("""WITH decisions AS (
            SELECT CASE
                WHEN g.canonical_key IS NOT NULL THEN 'visible'
                WHEN r.classification IN ('blocked','restricted') THEN 'restricted_or_blocked'
                WHEN s.origin IS NULL THEN 'origin_unregistered'
                WHEN NOT s.enabled OR NOT s.watch_allowed THEN 'watch_not_permitted'
                WHEN j.watch_url IS NULL THEN 'validation_not_queued'
                WHEN NOT s.editorial_ratings THEN 'editorial_grant_missing'
                ELSE 'awaiting_valid_evidence'
            END AS reason
            FROM mobster_video_search_document d
            LEFT JOIN mobster_general_video_search_document g USING(canonical_key)
            LEFT JOIN mobster_video_search_safety_review r ON r.canonical_key=d.canonical_key
                AND r.reviewed_observed_at=d.observed_at AND r.reviewed_watch_url=d.watch_url
                AND r.reviewed_title=d.title AND r.reviewed_thumbnail_url=d.thumbnail_url
                AND r.expires_at>now()
            LEFT JOIN mobster_video_crawl_source s ON s.origin='https://'||d.domain
            LEFT JOIN mobster_video_watch_job j ON j.watch_url=d.watch_url AND j.origin=s.origin
            WHERE d.admission_kind='primary_watch' AND d.observed_at>=now()-interval '30 days'
        ) SELECT reason,count(*) FROM decisions GROUP BY reason""")
        found=dict(cur.fetchall())
    return {reason:found.get(reason,0) for reason in (
        'visible','restricted_or_blocked','origin_unregistered','watch_not_permitted',
        'validation_not_queued','editorial_grant_missing','awaiting_valid_evidence')}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--reviews",type=Path)
    p.add_argument("--source")
    p.add_argument("--apply",action="store_true")
    p.add_argument("--readiness",action="store_true",help="Include aggregate serving admission blockers")
    args=p.parse_args()
    if args.apply != bool(args.reviews and args.source):
        p.error("supply --reviews and --source only with --apply")
    import psycopg
    with psycopg.connect(os.environ["DATABASE_URL"],connect_timeout=5) as db:
        if not args.apply:
            with db.cursor() as cur:
                cur.execute("SET TRANSACTION READ ONLY")
        with db.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout='15000ms'")
        if args.apply:
            with args.reviews.open("rb") as stream:
                raw=stream.read(MAX_BYTES+1)
            if len(raw)>MAX_BYTES:
                raise ValueError("oversized review file")
            print(json.dumps({"reviewed":apply_reviews(db,json.loads(raw),source=args.source)}))
        report=coverage(db)
        if args.readiness:
            report["admission_readiness"]=admission_readiness(db)
        print(json.dumps(report))

if __name__=="__main__":
    main()
