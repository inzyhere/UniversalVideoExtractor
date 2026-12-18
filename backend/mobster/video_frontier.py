"""Transactional watch-page queue shared by API processes and sitemap imports."""
from datetime import datetime, timezone
from hashlib import sha256
import uuid
import logging
from urllib.parse import urlsplit

from .crawled_video_snapshot import import_snapshot
from .video_search import episode, identity, tokens
from .video_sitemap_crawler import PublisherHTTPError
from .video_watch import DiscoveryLanding, InconclusiveWatch, PermanentWatchMove, Observation, landing_target, observe, target
from .video_discovery_urls import metadata_only_origin, html_origin_predicate


def enqueue(db, urls, priority, fingerprint=None, *, metadata_evidence=False, hint_titles=None,
            discovery_landing=False, retain_deferred=False):
    pending = 0
    with db.cursor() as cur:
        # Retain relevance order when choosing the bounded candidate set.
        # Acquire origin locks in deterministic order to avoid cross-query deadlocks.
        candidates = list(dict.fromkeys(url for url in urls
            if target(url,metadata_evidence=metadata_evidence)
            or discovery_landing and landing_target(url)))[:128]
        origins = sorted({"https://" + urlsplit(url).hostname for url in candidates})
        if not origins:
            return 0
        cur.execute("""SELECT origin FROM mobster_video_crawl_source
            WHERE origin=ANY(%s) AND enabled AND watch_allowed
            ORDER BY origin FOR UPDATE""", (origins,))
        permitted = {origin for origin, in cur.fetchall()}
        selected = [url for url in candidates
                    if "https://" + urlsplit(url).hostname in permitted][:24]
        # A fresh public API observation can also arrive as a link, a
        # catalogue hint or a backfill in this very scan. Give it the same
        # revisit as a completed watch job. Never postpone an existing job,
        # extend the source observation or change an explicit withdrawal.
        cur.execute("""SELECT watch_url,observed_at+interval '1 day'
            FROM mobster_public_video_search_document
            WHERE canonical_key=ANY(%s) AND watch_url=ANY(%s)
                AND publisher_sitemap<>watch_url
                AND observed_at>now()-interval '1 day' AND observed_at<=clock_timestamp()""",
            ([identity(u) for u in selected],selected))
        observed=dict(cur.fetchall())
        primary_origins=set()
        if fingerprint and priority == 2:
            # Multiple discovery inputs can nominate the same publisher.
            # Keep at most one leading nomination per demand and origin
            # ahead of the remaining batch, even after the short poll
            # window ends. Do not extend a demand or advance a cooldown.
            cur.execute("""SELECT DISTINCT j.origin FROM mobster_video_validation v
                JOIN mobster_video_watch_job j USING(watch_url)
                WHERE v.fingerprint=%s AND j.priority=2 AND j.origin=ANY(%s)""",
                (fingerprint,origins))
            primary_origins.update(r[0] for r in cur.fetchall())
        for url in selected:
            origin = "https://" + urlsplit(url).hostname
            if origin not in permitted:
                continue
            # Discovery-only terms never become a search document. The live
            # watch observer must independently establish primary video evidence.
            title = (hint_titles or {}).get(url)
            terms = ' '.join(tokens(title[:300])[:48])[:300] if isinstance(title, str) else None
            if url in observed:
                cur.execute("""INSERT INTO mobster_video_watch_job
                        (watch_url,origin,priority,hint_terms,due,outcome)
                    SELECT %s,%s,0,%s,%s,'review' WHERE
                        (SELECT count(*) FROM mobster_video_watch_job WHERE origin=%s)<2000
                    ON CONFLICT(watch_url) DO NOTHING""",(url,origin,terms or None,observed[url],origin))
                if cur.rowcount:
                    # No demand lease for a document already available to search.
                    continue
            # now() is identical for the entire transaction. Use each
            # statement's arrival time to keep the ranker's nomination order
            # within a batch instead of sorting tied videos by opaque URL.
            # Never move an existing due time, including a publisher backoff.
            weight = 1 if priority == 2 and origin in primary_origins else priority
            cur.execute("""INSERT INTO mobster_video_watch_job(watch_url,origin,priority,hint_terms,due)
                SELECT %s,%s,%s,%s,statement_timestamp() WHERE
                    (SELECT count(*) FROM mobster_video_watch_job WHERE origin=%s)<2000
                    OR EXISTS(SELECT 1 FROM mobster_video_watch_job WHERE watch_url=%s)
                ON CONFLICT(watch_url) DO UPDATE SET priority=greatest(
                    mobster_video_watch_job.priority,excluded.priority),
                    hint_terms=coalesce(excluded.hint_terms,mobster_video_watch_job.hint_terms)
                WHERE mobster_video_watch_job.due<=statement_timestamp() OR
                    (%s AND (mobster_video_watch_job.outcome IS NULL
                             OR mobster_video_watch_job.outcome='retry'))
                RETURNING watch_url""", (url, origin, weight, terms or None, origin, url,
                                          retain_deferred))
            if cur.fetchone():
                pending += 1
                if fingerprint:
                    if weight == 2:
                        primary_origins.add(origin)
                    cur.execute("""INSERT INTO mobster_video_validation(fingerprint,watch_url)
                        VALUES (%s,%s) ON CONFLICT DO NOTHING""", (fingerprint, url))
    return pending


def enqueue_metadata_only(db, urls, priority, fingerprint=None, *, hint_titles=None):
    """Persist trusted public watch hints, not an HTML or editorial grant.

    The existing integration-policy origin gate excludes these rows from
    sitemap and strict HTML work. The leased worker must independently
    resolve a current official same-origin JSON endpoint before any publisher
    request. Existing explicitly disabled origins are never re-enabled.
    Nothing here stores the user's query or a player/endpoint URL.
    """
    candidates=list(dict.fromkeys(u for u in urls
                    if target(u) and metadata_only_origin(u)))[:24]
    origins=sorted({'https://'+urlsplit(u).hostname for u in candidates})
    if not origins:
        return 0
    with db.cursor() as cur:
        cur.execute("""INSERT INTO mobster_video_crawl_source
            (origin,enabled,watch_allowed,editorial_ratings,discovery_source)
            SELECT origin,true,true,false,'open-web'
            FROM unnest(%s::text[]) AS t(origin) ORDER BY origin
            ON CONFLICT(origin) DO NOTHING""",(origins,))
    return enqueue(db,candidates,priority,fingerprint,hint_titles=hint_titles,
                   retain_deferred=True)


def promote_discovery_hints(db, terms, fingerprint, *, discovery_landing=False):
    """Promote independently discovered pending URLs by submitted topic.

    A GIN shortlist is bounded and interleaved by origin; the existing
    enqueue path handles source permissions, deduplication and demand leases.
    No unverified title or URL is served by the search index.
    """
    if not terms:
        return 0
    with db.cursor() as cur:
        cur.execute("""WITH matched AS (
            SELECT j.watch_url,j.origin,j.priority,j.due
            FROM mobster_video_watch_job j
            JOIN mobster_video_crawl_source s USING(origin)
            WHERE s.enabled AND s.watch_allowed AND j.due<=statement_timestamp()
              AND j.hint_terms IS NOT NULL
              AND to_tsvector('simple',j.hint_terms) @@ plainto_tsquery('simple',%s)
              AND NOT EXISTS (
                SELECT 1 FROM mobster_video_search_document d
                JOIN mobster_video_search_safety_review r USING(canonical_key)
                WHERE d.watch_url=j.watch_url AND r.classification IN ('blocked','restricted'))
            ORDER BY j.due,j.watch_url LIMIT 128
        ), fair AS (
            SELECT *,row_number() OVER (PARTITION BY origin ORDER BY due,watch_url) AS pos
            FROM matched
        )
        SELECT watch_url FROM fair ORDER BY pos,due,watch_url LIMIT 24""",
                    (' '.join(terms[:24]),))
        urls = [url for url, in cur.fetchall()]
    return enqueue(db, urls, 2, fingerprint, metadata_evidence=True,
                   discovery_landing=discovery_landing)


def enqueue_indexed(db):
    """Backfill fresh crawler records fairly through the existing watch queue.

    Each approved origin contributes a bounded shortlist; prefer origins
    with less queued work. No metadata-only safety admission or new grants.
    """
    with db.cursor() as cur:
        cur.execute("""SELECT candidate.watch_url,s.origin,candidate.admission_kind
            FROM mobster_video_crawl_source s
            CROSS JOIN LATERAL (
                SELECT count(*) AS jobs FROM mobster_video_watch_job j
                WHERE j.origin=s.origin
            ) backlog
            CROSS JOIN LATERAL (
                SELECT d.watch_url,d.observed_at,d.canonical_key,d.admission_kind
                FROM mobster_video_search_document d
                WHERE d.domain=substring(s.origin from 9)
                  AND d.admission_kind IN ('primary_watch','legacy')
                  AND d.observed_at>=now()-interval '30 days'
                  AND NOT EXISTS (SELECT 1 FROM mobster_video_watch_job j
                                  WHERE j.watch_url=d.watch_url)
                ORDER BY d.observed_at DESC,d.canonical_key LIMIT 64
            ) candidate
            WHERE s.enabled AND s.watch_allowed AND backlog.jobs<2000
            ORDER BY backlog.jobs,
                row_number() OVER (PARTITION BY s.origin ORDER BY
                    candidate.observed_at DESC,candidate.canonical_key),
                s.editorial_ratings DESC,s.origin
            LIMIT 512""")
        rows = cur.fetchall()
    buckets = {}
    for url, origin, kind in rows:
        if target(url, metadata_evidence=kind=='primary_watch'):
            buckets.setdefault(origin, []).append(url)
    # Round-robin the filtered shortlists. Invalid hints must not consume
    # the queue's 24 URL budget, and small origins get a turn.
    urls = []
    for offset in range(64):
        for bucket in buckets.values():
            if offset < len(bucket):
                urls.append(bucket[offset])
                if len(urls) == 24:
                    return enqueue(db, urls, 1, metadata_evidence=True)
    return enqueue(db, urls, 1, metadata_evidence=True)


def validation_delay(db, maximum, *, public_metadata=False):
    """Wake at the first eligible demand job, never move a lease or cooldown."""
    gate = '' if public_metadata else ' AND '+html_origin_predicate('s.origin')
    with db.cursor() as cur:
        cur.execute("SET LOCAL statement_timeout='250ms'")
        cur.execute(f"""SELECT extract(epoch FROM min(greatest(
                    j.due,j.lease_until,s.watch_after,s.lease_until))-now())
            FROM mobster_video_validation v
            JOIN mobster_video_demand d USING(fingerprint)
            JOIN mobster_video_watch_job j USING(watch_url)
            JOIN mobster_video_crawl_source s USING(origin)
            WHERE v.deadline>now() AND d.expires_at>now()
              AND s.enabled AND s.watch_allowed {gate}""")
        seconds = cur.fetchone()[0]
    # A lock held by another transaction can briefly leave ready work
    # unclaimable. Keep idle retries bounded even when that happens.
    return maximum if seconds is None else min(maximum, max(1, float(seconds)))


def claim(db, *, public_metadata=False):
    token = uuid.uuid4()
    with db.cursor() as cur:
        html_gate = '' if public_metadata else ' AND '+html_origin_predicate('s.origin')
        cur.execute(f"""SELECT j.watch_url,j.origin,j.failures FROM mobster_video_watch_job j
            JOIN mobster_video_crawl_source s USING(origin)
            WHERE s.enabled AND s.watch_allowed AND s.watch_after<=now()
              {html_gate}
              AND (s.lease_until IS NULL OR s.lease_until<=now())
              AND j.due<=statement_timestamp() AND (j.lease_until IS NULL OR j.lease_until<=now())
            ORDER BY j.due - j.priority*interval '30 minutes'
              - CASE WHEN j.priority>0 AND EXISTS (
                    SELECT 1 FROM mobster_video_validation v
                    JOIN mobster_video_demand d USING(fingerprint)
                    WHERE v.watch_url=j.watch_url AND v.deadline>now() AND d.expires_at>now()
                ) THEN interval '1 hour' ELSE interval '0 seconds' END,
              j.watch_url
            LIMIT 1 FOR UPDATE OF s,j SKIP LOCKED""")
        job = cur.fetchone()
        if job is None:
            return None
        url, origin, failures = job
        cur.execute("""UPDATE mobster_video_watch_job SET lease_id=%s,
            lease_until=now()+interval '3 minutes' WHERE watch_url=%s""", (token, url))
        cur.execute("""UPDATE mobster_video_crawl_source
            SET watch_after=now()+interval '3 minutes' WHERE origin=%s""", (origin,))
    return url, origin, failures, token


def project(db, cur, url, origin, observation, trusted):
    key = identity(url)
    if observation is None:
        # Preserve operator audit records. A definitive withdrawal invalidates
        # even a current manual admission for this exact URL.
        cur.execute("""UPDATE mobster_video_search_document SET admission_kind='legacy',
            observed_at=clock_timestamp(),video_description=NULL WHERE canonical_key=%s AND watch_url=%s""", (key, url))
        return 'withdrawn'
    stamp = datetime.now(timezone.utc)
    o = observation
    if o.metadata_endpoint:
        # Same durable origin/job lease; publisher JSON is public metadata,
        # never a general-audience or editorial review. Save its provenance
        # and retain existing decisions exactly as the direct API path does.
        from .video_provider_admission import persist_public_watch
        persist_public_watch(db, (key, url, o.metadata_endpoint,
            urlsplit(url).hostname, o.title, o.thumbnail, o.duration,
            o.published, *(episode(o.title) or (None,None)), o.description))
        return 'review'
    cur.execute("""SELECT d.watch_url, d.title, d.thumbnail_url, d.duration_seconds,
            r.rating_origin, r.classification, r.expires_at>now()
        FROM mobster_video_search_document d
        LEFT JOIN mobster_video_search_safety_review r USING(canonical_key)
        WHERE d.canonical_key=%s FOR UPDATE OF d""", (key,))
    previous = cur.fetchone()
    # Don't invalidate unexpired human decisions by reobserving identical metadata.
    if previous and previous[:4] == (url, o.title, o.thumbnail, o.duration) and previous[4] is None and previous[6]:
        return 'review'
    import_snapshot(db, [(key, url, url, urlsplit(url).hostname, o.title,
                          o.thumbnail, o.duration, o.published, *(episode(o.title) or (None, None)),
                          o.description, stamp)])
    if trusted and o.rating:
        cur.execute("""INSERT INTO mobster_video_search_safety_review AS r
            (canonical_key,reviewed_observed_at,reviewed_watch_url,reviewed_title,
             reviewed_thumbnail_url,classification,review_source,expires_at,rating_origin,rating)
            SELECT canonical_key,observed_at,watch_url,title,thumbnail_url,
                'general','publisher-rating-v1',now()+interval '48 hours',%s,%s
            FROM mobster_video_search_document
            WHERE canonical_key=%s AND watch_url=%s AND observed_at=%s AND admission_kind='primary_watch'
            ON CONFLICT(canonical_key) DO UPDATE SET
                reviewed_observed_at=excluded.reviewed_observed_at,
                reviewed_watch_url=excluded.reviewed_watch_url,reviewed_title=excluded.reviewed_title,
                reviewed_thumbnail_url=excluded.reviewed_thumbnail_url,reviewed_at=now(),
                expires_at=excluded.expires_at,rating_origin=excluded.rating_origin,rating=excluded.rating
            WHERE r.rating_origin IS NOT NULL AND r.classification='general'
                AND r.reviewed_observed_at<=excluded.reviewed_observed_at""", (origin, o.rating, key, url, stamp))
        if cur.rowcount:
            return 'general'
    return 'review'


def revisit_interval(cur, url, observation):
    """Compare verified metadata before projection. Leave host limits intact."""
    if not observation:
        return 7 * 86400
    cur.execute("""SELECT title,thumbnail_url,duration_seconds,video_description,admission_kind
        FROM mobster_video_search_document WHERE canonical_key=%s AND watch_url=%s
        FOR UPDATE""", (identity(url), url))
    prior = cur.fetchone()
    if prior and prior != (observation.title, observation.thumbnail, observation.duration,
                            observation.description, 'primary_watch'):
        return 6 * 3600
    # Count independent active lookups, never users, repeat polls or expired work.
    cur.execute("""SELECT 1 FROM mobster_video_validation v
        JOIN mobster_video_demand d USING(fingerprint)
        WHERE v.watch_url=%s AND v.deadline>now() AND d.expires_at>now()
        LIMIT 1 OFFSET 1""",(url,))
    if cur.fetchone():
        return 12 * 3600
    return 86400


def finish(db, job, observation, delay, failed=False, *, page_delay=None):
    url, origin, failures, token = job
    with db.cursor() as cur:
        cur.execute("""SELECT s.editorial_ratings FROM mobster_video_watch_job j
            JOIN mobster_video_crawl_source s USING(origin)
            WHERE j.watch_url=%s AND j.origin=%s AND j.lease_id=%s
                AND j.lease_until>clock_timestamp() AND s.enabled AND s.watch_allowed
            FOR UPDATE OF s,j""", (url, origin, token))
        grant = cur.fetchone()
        if grant is None:
            return False
        if failed:
            failures = min(failures + 1, 10)
            delay = max(delay, min(86400, 60 * 2**failures))
            outcome, interval = 'retry', delay
        else:
            interval = revisit_interval(cur, url, observation)
            outcome = project(db, cur, url, origin, observation, grant[0])
            if observation:
                enqueue(db, observation.links, 0)
            failures = 0
        cur.execute("""UPDATE mobster_video_watch_job SET lease_id=NULL,lease_until=NULL,
            due=now()+%s*interval '1 second',priority=0,failures=%s,outcome=%s
            WHERE watch_url=%s""", (interval, failures, outcome, url))
        cur.execute("""UPDATE mobster_video_crawl_source
            SET watch_after=now()+%s*interval '1 second' WHERE origin=%s""", (delay if page_delay is None else page_delay, origin))
        if failed:
            cur.execute("""UPDATE mobster_video_demand SET state='partial'
                WHERE state='complete' AND fingerprint IN
                (SELECT fingerprint FROM mobster_video_validation WHERE watch_url=%s)""", (url,))
        cur.execute("DELETE FROM mobster_video_validation WHERE watch_url=%s", (url,))
        return True


def expand_demand_links(connect, job, error, *, public_metadata=False):
    """Atomically retain bounded first-hop children before retiring the parent."""
    from .video_crawl_runner import nominate_open_web, open_web_target
    from .video_open_web import hint_title
    declarations = getattr(error,'metadata_links',set())
    hints = {url:hint_title(url, anchor=title) for url,title in error.links.items()
             if open_web_target(url,metadata_evidence=url in declarations)}
    endpoint_hints = {url:hint_title(url,anchor=title) for url,title in error.links.items()
                      if public_metadata and target(url) and metadata_only_origin(url)}
    try:
        with connect() as db:
            requests = db.execute("""SELECT v.fingerprint, d.generation, j.hint_terms
                FROM mobster_video_validation v JOIN mobster_video_demand d USING(fingerprint)
                JOIN mobster_video_watch_job j USING(watch_url)
                WHERE j.watch_url=%s AND j.priority=2 AND v.deadline>now()
                  AND d.expires_at>now() ORDER BY v.fingerprint LIMIT 4""",(job[0],)).fetchall()
            batches=[]
            related={job[1]}
            # Lock demand rows before origin rows, matching the dispatcher.
            for key,generation,terms in requests:
                if not db.execute("""SELECT 1 FROM mobster_video_demand
                    WHERE fingerprint=%s AND generation=%s AND expires_at>now()
                    FOR UPDATE""",(key,generation)).fetchone():
                    continue
                topic=set((terms or '').split())
                options=sorted(hints,key=lambda u:-len(topic.intersection(tokens(hints[u]))))[:6]
                endpoint_options=sorted(endpoint_hints,
                    key=lambda u:-len(topic.intersection(tokens(endpoint_hints[u]))))[:3]
                batches.append((key,options,endpoint_options))
                related.update('https://'+urlsplit(u).hostname
                               for u in options+endpoint_options)
            # Existing origin locks use one deterministic order. If a concurrent
            # nomination causes a transaction conflict, rollback also retains
            # the parent's leased work for retry; no link is silently lost.
            db.execute("""SELECT origin FROM mobster_video_crawl_source
                WHERE origin=ANY(%s) ORDER BY origin FOR UPDATE""",(sorted(related),)).fetchall()
            exhausted=isinstance(error,(PermanentWatchMove,DiscoveryLanding))
            if not finish(db,job,None,error.delay if exhausted else 120,
                          failed=not exhausted,page_delay=error.delay):
                return False
            for key,options,endpoint_options in batches:
                if options:
                    nominate_open_web(db,options,metadata_evidence=True)
                    count=enqueue(db,options,1,key,metadata_evidence=True,hint_titles=hints)
                    logging.info('Landing page host=%s queued_children=%d',urlsplit(job[0]).hostname,count)
                if endpoint_options:
                    count=enqueue_metadata_only(db,endpoint_options,1,key,hint_titles=endpoint_hints)
                    logging.info('Landing page host=%s queued_metadata_children=%d',
                                 urlsplit(job[0]).hostname,count)
            return True
    except Exception as exc:
        logging.warning('Landing page expansion rolled back=%s',type(exc).__name__)
        return False


def run_metadata_job(connect, job):
    """One leased durable job; same 90-second cross-instance publisher budget."""
    from .video_demand import Provider, reserve
    from .video_provider_admission import (publisher_video_registry, video_endpoint,
                                           verify_video_response, MetadataWithdrawn)
    url,origin,_,token=job
    host=urlsplit(url).hostname
    endpoint=video_endpoint(url,publisher_video_registry())
    if not endpoint:
        # Registry unavailable or no current official endpoint. Never fall
        # back to HTML; retain the job for later registry refresh.
        with connect() as db:
            return finish(db,job,None,120,failed=True)
    budget='oembed:'+sha256(host.encode()).hexdigest()
    with connect() as db:
        # Recheck the active lease and explicit grant before any publisher
        # request. No query-generation dependency once the durable job exists.
        if not db.execute("""SELECT 1 FROM mobster_video_watch_job j
            JOIN mobster_video_crawl_source s USING(origin)
            WHERE j.watch_url=%s AND j.origin=%s AND j.lease_id=%s
              AND j.lease_until>clock_timestamp() AND s.enabled AND s.watch_allowed
            FOR UPDATE OF s,j""",(url,origin,token)).fetchone():
            return False
        if not reserve(db,Provider(budget,lambda _:(),90)):
            ready=db.execute("SELECT next_at FROM mobster_video_provider_budget WHERE provider=%s",
                             (budget,)).fetchone()[0]
            # Release the lease without incrementing failures, deleting query
            # association, resetting priority or shortening the budget.
            db.execute("""UPDATE mobster_video_watch_job
                SET lease_id=NULL,lease_until=NULL,due=greatest(due,%s,now()+interval '1 second')
                WHERE watch_url=%s""",(ready,url))
            db.execute("""UPDATE mobster_video_crawl_source
                SET watch_after=greatest(%s,now()+interval '1 second') WHERE origin=%s""",(ready,origin))
            logging.info('Metadata job host=%s deferred_on_publisher_budget',host)
            return True
    try:
        record=verify_video_response(url,endpoint,withdrawal_errors=True)
    except MetadataWithdrawn:
        with connect() as db:
            return finish(db,job,None,90)
    except PublisherHTTPError as exc:
        if exc.status in (401,403,404,410,451):
            with connect() as db:
                return finish(db,job,None,90)
        raise
    if not record:
        with connect() as db:
            return finish(db,job,None,120,failed=True)
    observation=Observation(record[4],record[5],record[6],None,(),record[7],
                            metadata_endpoint=endpoint,
                            description=record[10] if len(record)>10 else None)
    with connect() as db:
        accepted=finish(db,job,observation,90)
    logging.info('Metadata job host=%s verified=%s',host,accepted)
    return accepted


def run_one(connect, observer=observe, *, public_metadata=False):
    with connect() as db:
        job = claim(db,public_metadata=public_metadata)
    if not job:
        return False
    try:
        if metadata_only_origin(job[0]):
            # claim() filters these jobs in strict mode. Even if a caller
            # changes, no metadata-only origin can go through the HTML observer.
            if not public_metadata:
                return False
            return run_metadata_job(connect,job)
        result, delay = (observer(*job[:2], public_metadata=True)
                         if public_metadata else observer(*job[:2]))
        with connect() as db:
            accepted = finish(db, job, result, delay)
    except InconclusiveWatch as error:
        return expand_demand_links(connect, job, error, public_metadata=public_metadata)
    except Exception as error:
        logging.info('Watch host=%s failure=%s status=%s', urlsplit(job[1]).hostname,
                     type(error).__name__, getattr(error, 'status', None))
        wait = 120
        if isinstance(error, PublisherHTTPError):
            retry = error.retry_after
            if retry:
                wait = int(retry) if retry.isdecimal() and len(retry) <= 8 else 86400
        with connect() as db:
            return finish(db, job, None, wait, failed=True)
    # Only links from a successfully committed, verified public watch page are
    # eligible. A separate transaction avoids cross-origin lock inversion.
    # Failure does not undo the original observation or reset its lease.
    if accepted and result and getattr(result, 'external_links', ()):
        try:
            from .video_crawl_runner import nominate_open_web, open_web_target
            from .video_open_web import hint_title
            hints = {url: hint_title(url, anchor=title) for url,title in result.external_links
                     if open_web_target(url)}
            metadata_hints = {url:hint_title(url,anchor=title) for url,title in result.external_links
                              if public_metadata and target(url) and metadata_only_origin(url)}
            with connect() as db:
                nominate_open_web(db, hints)
                enqueue(db, hints, 0, hint_titles=hints)
                enqueue_metadata_only(db,metadata_hints,0,hint_titles=metadata_hints)
        except Exception as error:
            logging.warning('Cross-origin watch discovery deferred=%s', type(error).__name__)
    return accepted
