#!/usr/bin/env python3
"""Operator-run lifecycle: discover, crawl, validate, optionally project to rehearsal.

No scheduler is installed by this command. Default: one cycle, local files only.
"""
import argparse
from contextlib import closing
import sqlite3
from datetime import datetime, timezone
import fcntl
from http.client import HTTPException
import json
import os
from pathlib import Path
import shutil
import time
from urllib.parse import urlsplit, parse_qsl
from urllib.error import HTTPError, URLError

from discover_video_publishers import approved_hosts, atomic_write, load_state
from video_discovery_cycle import cycle, publisher_inventory, group
from mobster.video_search import public_url, document_page
from video_ingestion import read_lines, candidate_host
from video_dataset_rotation import rotate, cached_seed_files, supplement_cached_seeds
from common_crawl_cdx_manifest import latest_collection
from common_crawl_index_sample import DownloadDeferred, retry_after_seconds
from bulk_video_archive import bootstrap
from federated_video_catalogue import discover_with_bootstrap
from public_topic_catalogue import discover_topics
from lightweight_video_discovery import rotating_sample as sample_cdx
from mobster.crawled_video_snapshot import directory_manifest, directory_batches, import_snapshot


LEGACY_SCOPE=256
NEW_HOSTS_PER_CYCLE=12
ACTIVE_SITEMAP_HOSTS=32


def expand_scope(data,work,base,extra,archive_urls=(),*,now=None):
    """Grow a durable registry; rotate bounded active sitemap batches.

    Historical hosts remain eligible for frontier recovery and snapshot checks.
    New hosts receive only provisional crawl scope, not index admission.
    """
    now=int(time.time()) if now is None else now
    work=Path(work)
    work.mkdir(parents=True,exist_ok=True)
    legacy=work/"automatic-crawl-hosts.txt"
    with closing(sqlite3.connect(work/"publisher-registry.sqlite",timeout=5)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS publisher(
            id INTEGER PRIMARY KEY,host TEXT UNIQUE NOT NULL,
            last_selected INTEGER NOT NULL DEFAULT 0)""")
        db.execute("""CREATE TABLE IF NOT EXISTS registry_meta(
            key TEXT PRIMARY KEY,value INTEGER NOT NULL)""")
        columns={row[1] for row in db.execute("PRAGMA table_info(publisher)")}
        for column in ("next_due","yield_score"):
            if column not in columns:
                db.execute(f"ALTER TABLE publisher ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0")
        db.execute("CREATE INDEX IF NOT EXISTS publisher_rotation ON publisher(last_selected,id)")
        db.execute("CREATE INDEX IF NOT EXISTS publisher_due ON publisher(next_due,last_selected,id)")
        if not db.execute("SELECT 1 FROM registry_meta WHERE key='cycle'").fetchone():
            previous=approved_hosts(legacy,max_hosts=LEGACY_SCOPE) if legacy.exists() else []
            db.executemany("INSERT OR IGNORE INTO publisher(host) VALUES(?)",
                           [(h,) for h in dict.fromkeys(base+previous)])
            db.execute("INSERT INTO registry_meta VALUES('cycle',0)")
        db.executemany("INSERT OR IGNORE INTO publisher(host) VALUES(?)",[(h,) for h in base])
        hosts=[h for h, in db.execute("SELECT host FROM publisher ORDER BY id")]
        exact=set(hosts)
        groups={group(h) for h in hosts}
        added=[]
        strong={candidate_host(u) for u in archive_urls if public_url(u) and not document_page(u)}
        hints=[{"host":candidate_host(u),"example_url":u,"candidate_observations":1,
                "observed_linking_publishers":0} for u in archive_urls if public_url(u)]
        inventory=publisher_inventory(data,exact,extra,exploration_limit=NEW_HOSTS_PER_CYCLE)
        novel=[item for item in inventory if group(item["host"]) not in groups]
        aliases=[item for item in inventory if group(item["host"]) in groups]
        primary=[item for item in novel if item["candidate_observations"]>=2
                 or item["observed_linking_publishers"]]
        exploration=[item for item in novel if item["candidate_observations"]==1
                     and not item["observed_linking_publishers"]]

        def nominate(items, limit, *, alternate_origin=False):
            for item in items:
                if len(added)>=limit:
                    break
                host,url=item["host"],item["example_url"]
                if (not host or host in exact or candidate_host(url)!=host
                        or not public_url(url) or document_page(url)):
                    continue
                if not alternate_origin and host not in strong and group(host) in groups:
                    continue
                db.execute("INSERT INTO publisher(host) VALUES(?)",(host,))
                hosts.append(host)
                added.append(host)
                exact.add(host)
                groups.add(group(host))

        # Explicit archive evidence retains priority. Reserve up to one
        # quarter of remaining nomination capacity for single weak URLs.
        # A single candidate can represent a legitimate small publisher;
        # its actual public video evidence is still checked by the crawler.
        nominate(hints,NEW_HOSTS_PER_CYCLE)
        remaining=NEW_HOSTS_PER_CYCLE-len(added)
        # Reserve a small lane for observed exact alternate origins, without
        # counting them as new publisher groups or transferring robots policy.
        alias_slots=min(2,remaining) if any(item["host"] not in exact for item in aliases) else 0
        novel_limit=NEW_HOSTS_PER_CYCLE-alias_slots
        reserved=min(3,novel_limit-len(added)) if exploration else 0
        nominate(primary,novel_limit-reserved)
        nominate(exploration,min(novel_limit,len(added)+reserved))
        nominate(primary,novel_limit)
        nominate(exploration,novel_limit)
        nominate(aliases,min(NEW_HOSTS_PER_CYCLE,len(added)+alias_slots),alternate_origin=True)
        nominate(primary,NEW_HOSTS_PER_CYCLE)
        nominate(exploration,NEW_HOSTS_PER_CYCLE)
        # When novel groups run out, use otherwise idle capacity.
        nominate(aliases,NEW_HOSTS_PER_CYCLE,alternate_origin=True)
        # Preserve a fair lane for low-yield publishers. Only due publishers
        # qualify, with newly discovered origins receiving bounded priority.
        slots=ACTIVE_SITEMAP_HOSTS-len(added)
        oldest=[h for h, in db.execute(
            "SELECT host FROM publisher WHERE next_due<=? ORDER BY last_selected,id LIMIT ?",
            (now,ACTIVE_SITEMAP_HOSTS+len(added)))]
        productive=[h for h, in db.execute(
            "SELECT host FROM publisher WHERE next_due<=? ORDER BY yield_score DESC,last_selected,id LIMIT ?",
            (now,ACTIVE_SITEMAP_HOSTS+len(added)))]
        fair=[h for h in oldest if h not in added][:(slots+1)//2]
        selected=list(dict.fromkeys(added+fair+productive+oldest))[:ACTIVE_SITEMAP_HOSTS]
        db.execute("UPDATE registry_meta SET value=value+1 WHERE key='cycle'")
        sequence=db.execute("SELECT value FROM registry_meta WHERE key='cycle'").fetchone()[0]
        db.executemany("UPDATE publisher SET last_selected=? WHERE host=?",
                       [(sequence,h) for h in selected])
    return hosts,selected,added


def update_discovery_schedule(work,hosts):
    """Mirror durable publisher checkpoint outcomes into the scheduler."""
    registry=work/"publisher-registry.sqlite"
    if not registry.exists():
        return
    with closing(sqlite3.connect(registry,timeout=5)) as db, db:
        for host in hosts:
            path=work/"publisher-state"/(host+".json")
            if not path.exists():
                continue
            state=load_state(path,"https://"+host)
            # Unacknowledged URLs require queue admission, not a new fetch.
            due=0 if state["urls"] else int(state["next_run"])
            score=max(0,min(300,int(state.get("yield_score",0))))
            db.execute("UPDATE publisher SET next_due=?,yield_score=? WHERE host=?",
                       (due,score,host))


def checked_database_url(expected_host):
    dsn=os.environ.get("MOBSTER_REHEARSAL_DATABASE_URL","")
    parsed=urlsplit(dsn)
    if (parsed.scheme not in ("postgresql","postgres") or not expected_host
            or parsed.hostname!=expected_host or not expected_host.endswith(".neon.tech")
            or not parsed.username or not parsed.password):
        raise ValueError("explicit matching rehearsal Neon endpoint required")
    if any(k not in {'sslmode','channel_binding'} for k,v in parse_qsl(parsed.query,keep_blank_values=True)):
        raise ValueError('unsupported database connection options')
    # Endpoint selection is an operator responsibility, not a branch identity proof.
    return dsn


def publish(snapshot, approved, dsn, *, encoder=None, batches=2):
    from mobster.video_semantic_search import refresh_batch
    import psycopg
    manifest=directory_manifest(snapshot)
    now=datetime.now(timezone.utc)
    def checked():
        for batch in directory_batches(snapshot,manifest,now):
            if any(doc[3] not in approved for doc in batch):
                raise ValueError("snapshot has records outside reviewed scope")
            yield batch
    eligible=sum(len(batch) for batch in checked())
    if not eligible:
        return {"eligible":0,"database_applied":False,"embeddings_written":0}
    with psycopg.connect(dsn,connect_timeout=5) as db:
        with db.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout='15000ms'")
        for batch in checked():
            import_snapshot(db,batch)
    written=0
    if encoder is not None:
        after=None
        for _ in range(batches):
            with psycopg.connect(dsn,connect_timeout=5) as db:
                with db.cursor() as cur:
                    cur.execute("SET LOCAL statement_timeout='15000ms'")
                result=refresh_batch(db,encoder,limit=8,after_key=after)
            written+=result["written"]
            after=result["next_after_key"]
            if after is None: break
    return {"eligible":eligible,"database_applied":True,"embeddings_written":written}


def publication_target(dsn):
    """Bind a retry checkpoint to the selected database, without credentials."""
    import hashlib
    p=urlsplit(dsn)
    return hashlib.sha256(json.dumps([p.hostname,p.port or 5432,p.path,p.username],
                                      separators=(",",":")).encode()).hexdigest()


def checked_snapshot(work,value):
    root=(work/"exports").resolve()
    candidate=Path(value)
    snapshot=candidate.resolve()
    if candidate.is_symlink() or snapshot.parent!=root or not snapshot.is_dir():
        raise ValueError("unexpected snapshot location")
    return snapshot


def pending_publication(work,dsn):
    path=work/"pending-publication.json"
    if not path.exists():
        return None
    with path.open("rb") as stream:
        raw=stream.read(8193)
    if len(raw)>8192:
        raise ValueError("oversized publication checkpoint")
    state=json.loads(raw)
    if (not isinstance(state,dict) or state.get("version")!=1 or
            state.get("target")!=publication_target(dsn) or
            not isinstance(state.get("snapshot"),str)):
        raise ValueError("publication checkpoint target mismatch")
    return checked_snapshot(work,state["snapshot"])


def save_pending_publication(work,dsn,snapshot):
    atomic_write(work/"pending-publication.json",json.dumps({
        "version":1,"target":publication_target(dsn),"snapshot":str(snapshot)
    }).encode())


def clear_pending_publication(work):
    # A crash before clearing is safe: projection upserts are idempotent.
    (work/"pending-publication.json").unlink(missing_ok=True)
    fd=os.open(work,os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def pending_wat(work, *, acquire=None, now=None):
    """Persist a bounded batch until the existing frontier acknowledges it."""
    from mobster.video_search import video_navigation_url
    if acquire is None:
        from mobster.video_open_web import snapshot_candidates
        # Use the already supported bounded, diverse archive sample on
        # the operator lifecycle (eight prefixes, at most 16 MiB of WAT data).
        acquire=lambda: snapshot_candidates(samples=8)
    now=int(time.time()) if now is None else now
    path=work/"wat-discovery.json"
    state={"version":1,"next_due":0,"urls":[]}
    if path.exists():
        with path.open("rb") as stream:
            raw=stream.read(300001)
        if len(raw)>300000:
            raise ValueError("oversized WAT checkpoint")
        state=json.loads(raw)
        if (not isinstance(state,dict) or state.get("version")!=1
                or type(state.get("next_due")) is not int
                or not isinstance(state.get("urls"),list) or len(state["urls"])>128
                or any(not public_url(u) or document_page(u) or video_navigation_url(u)
                       for u in state["urls"])):
            raise ValueError("invalid WAT checkpoint")
    # Pending hints are not a durable crawl queue. Only the Rust frontier
    # owns admitted jobs. Expire unacknowledged hints after 24 hours so one
    # permanently rejected seed cannot prevent fresh snapshot discovery.
    expires=state.get("expires_at",state["next_due"]+64800)
    if type(expires) is not int:
        raise ValueError("invalid WAT expiry")
    if state["urls"] and now>=expires:
        print(json.dumps({"wat_status":"expired_pending","retired_hints":len(state["urls"])}),flush=True)
        state["urls"]=[]
        state["next_due"]=now
        atomic_write(path,json.dumps(state).encode())
    if state["urls"] or state["next_due"]>now:
        return path,state["urls"]
    try:
        urls=list(dict.fromkeys(u for u in acquire()
                               if public_url(u) and not document_page(u)
                               and not video_navigation_url(u)))[:128]
    except Exception as exc:
        # A snapshot source outage must not interrupt queued crawl work.
        print(json.dumps({"wat_status":"unavailable","error_type":type(exc).__name__}),flush=True)
        urls=[]
        delay=1800
        if isinstance(exc,HTTPError):
            try:
                delay=max(delay,retry_after_seconds(exc,now=now) or 0)
            finally:
                exc.close()
    else:
        delay=21600
    atomic_write(path,json.dumps({"version":1,"next_due":now+delay,
                                  "expires_at":now+86400,"urls":urls}).encode())
    return path,urls


def temporary_dataset_error(exc):
    # HTTPError subclasses URLError. Permanent HTTP failures and local
    # integrity/configuration/storage errors must not be treated as retries.
    if isinstance(exc,HTTPError):
        return exc.code in (408,429,500,502,503,504)
    return isinstance(exc,(DownloadDeferred,TimeoutError,ConnectionError,URLError,HTTPException))


def dataset_retry_due(work):
    """Read the workspace-wide acquisition cooldown while holding lifecycle lock."""
    path=Path(work)/"dataset-retry.json"
    if not path.exists():
        return 0
    if path.is_symlink() or not path.is_file():
        raise ValueError("invalid dataset retry checkpoint")
    with path.open("rb") as stream:
        raw=stream.read(4097)
    if len(raw)>4096:
        raise ValueError("oversized dataset retry checkpoint")
    state=json.loads(raw)
    if (not isinstance(state,dict) or state.get("version")!=1
            or type(state.get("next_due")) is not int or state["next_due"]<0):
        raise ValueError("invalid dataset retry checkpoint")
    return state["next_due"]


def defer_dataset(work, exc, *, now=None):
    now=int(time.time()) if now is None else now
    delay=(exc.retry_after if isinstance(exc,DownloadDeferred)
           else retry_after_seconds(exc,now=now) if isinstance(exc,HTTPError) else None)
    due=max(dataset_retry_due(work),now+max(3600,delay or 0))
    atomic_write(Path(work)/"dataset-retry.json",
                 json.dumps({"version":1,"next_due":due}).encode())
    return due


def lifecycle(binary,data,work,host_file,candidate_files,*,cycles=1,interval=900,
              pages=100,seconds=120,max_maps=2,crawl_rounds=1,dsn=None,encoder=None,
              run_cycle=cycle,run_publish=publish,sleep=time.sleep,auto_discover=False,
              dataset_crawl=None,dataset_mib=768,dataset_partitions=4,existing_samples=(),
              archive_parquet=(),archive_limit=120,archive_mib=24,run_archive=bootstrap,
              federated=False,run_catalogue=discover_with_bootstrap,lightweight_cdx=None,run_cdx=sample_cdx,
              run_topics=discover_topics,wat=False,run_wat=None,snapshot_hints=()):
    if not 1<=cycles<=96 or not 300<=interval<=86400:
        raise ValueError("invalid cycle/interval bounds")
    if type(crawl_rounds) is not int or not 1<=crawl_rounds<=20:
        raise ValueError("invalid ingestion rounds")
    if host_file is None and not auto_discover:
        raise ValueError('supply initial hosts or enable automatic discovery')
    if wat and not auto_discover:
        raise ValueError('WAT requires automatic discovery')
    if snapshot_hints and (not auto_discover or len(snapshot_hints)>128):
        raise ValueError('snapshot hints require bounded automatic discovery')
    if encoder is not None and not dsn:
        raise ValueError("embedding backfill requires explicit rehearsal publication")
    data,work=Path(data).resolve(),Path(work).resolve()
    if data==work or data in work.parents:
        raise ValueError("work must be outside crawler data")
    work.mkdir(parents=True,exist_ok=True)
    data.mkdir(parents=True,exist_ok=True)
    with (work/".lifecycle.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        last=None
        last_exported_snapshot=None
        last_exported_records=0
        if archive_parquet and not auto_discover:
            raise ValueError("archive bootstrap requires automatic discovery")
        if not 1<=archive_limit<=999 or not 1<=archive_mib<=256 or len(archive_parquet)>16:
            raise ValueError("invalid archive bootstrap budget")
        dataset_status="disabled" if not dataset_crawl else "ok"
        dataset_error=None
        dataset_due=dataset_retry_due(work) if dataset_crawl else 0
        if dataset_crawl and dataset_due>time.time():
            dataset_status="deferred"
            dataset_error="persisted_backoff"
        if dataset_crawl=='latest' and dataset_status!="deferred":
            try:
                dataset_crawl=latest_collection()
                print(json.dumps({'selected_collection':dataset_crawl}),flush=True)
            except Exception as exc:
                if not temporary_dataset_error(exc):
                    raise
                dataset_status="deferred"
                dataset_error=type(exc).__name__
                dataset_due=defer_dataset(work,exc)
                if isinstance(exc,HTTPError):
                    exc.close()
        if lightweight_cdx and not auto_discover:
            raise ValueError('lightweight CDX requires automatic discovery')
        cdx_selection_status="disabled" if not lightweight_cdx else "ok"
        if lightweight_cdx=='latest':
            try:
                lightweight_cdx=latest_collection()
            except (OSError,ValueError,EOFError) as exc:
                # An unavailable optional collection directory must not stop
                # publisher discovery or the already persisted crawl frontier.
                lightweight_cdx=None
                cdx_selection_status="unavailable"
                print(json.dumps({"cdx_collection_status":"unavailable",
                                  "error_type":type(exc).__name__}),flush=True)
        for n in range(cycles):
            if min(shutil.disk_usage(data).free,shutil.disk_usage(work).free)<512*1024**2:
                raise RuntimeError("disk reserve reached")
            hosts=approved_hosts(host_file) if host_file is not None else []
            extra=[]
            stage="discovery"
            try:
                # Retry an already validated export before starting another
                # crawl. A failed DB connection must not lose an idle frontier's
                # last export or trigger unnecessary repeated crawling.
                if dsn:
                    stage="publication"
                    retry=pending_publication(work,dsn)
                    if retry is not None:
                        scope=set(hosts)
                        registry=work/"publisher-registry.sqlite"
                        if auto_discover and registry.exists():
                            with closing(sqlite3.connect(registry.resolve().as_uri()+"?mode=ro",uri=True,timeout=5)) as db:
                                scope.update(h for h, in db.execute("SELECT host FROM publisher"))
                        publication=run_publish(retry,scope,dsn,encoder=encoder)
                        clear_pending_publication(work)
                        last={"cycle":n+1,"status":"ok","latest_snapshot":str(retry),
                              "publication_recovered":True,**publication,
                              "cdx_collection_status":cdx_selection_status}
                        atomic_write(work/"lifecycle-status.json",json.dumps(last).encode())
                        print(json.dumps(last),flush=True)
                        if n+1<cycles: sleep(interval)
                        continue
                stage="discovery"
                rotated=[]
                if dataset_crawl and dataset_status!="deferred":
                    stage="dataset"
                    try:
                        rotated=rotate(work/"datasets"/dataset_crawl,dataset_crawl,max_mib=dataset_mib,
                                       max_partitions=dataset_partitions,existing=existing_samples)
                    except Exception as exc:
                        if not temporary_dataset_error(exc):
                            raise
                        # Never retry an interrupted optional acquisition in
                        # this invocation. Keep committed inputs and native
                        # frontier available; preserve partial download state.
                        dataset_status="deferred"
                        dataset_error=type(exc).__name__
                        dataset_due=defer_dataset(work,exc)
                        if isinstance(exc,HTTPError):
                            exc.close()
                    stage="discovery"
                if dataset_status=="deferred":
                    print(json.dumps({"dataset_status":dataset_status,
                                      "dataset_error_type":dataset_error,
                                      "dataset_retry_at":dataset_due,
                                      "rotation_retry_in_invocation":False}),flush=True)
                if auto_discover:
                    stage="local_dataset_supplement"
                    supplement=supplement_cached_seeds(work)
                    print(json.dumps({"local_dataset_supplement":supplement}),flush=True)
                    stage="discovery"
                cached=cached_seed_files(work) if auto_discover else []
                inputs=list(dict.fromkeys(Path(p).resolve() for p in [*candidate_files,*rotated,*cached]))
                extra=list(dict.fromkeys(u for path in inputs for u in read_lines(path)))
                if cached:
                    print(json.dumps({"local_dataset_files":len(cached),
                                      "combined_candidate_urls":len(extra)}),flush=True)
                options=dict(max_maps=max_maps,pages=pages,seconds=seconds,rounds=crawl_rounds)
                # Historical primary-video observations are discovery hints,
                # never fresh validation or automatic publication.
                archive_urls=[u for u in dict.fromkeys(snapshot_hints)
                              if public_url(u) and candidate_host(u) and not document_page(u)
                              and candidate_host(u) not in ('youtube.com','youtu.be')
                              and not candidate_host(u).endswith('.youtube.com')]
                if archive_urls:
                    options["archive_candidates"]=archive_urls
                    extra.extend(archive_urls)
                    print(json.dumps({"historical_video_hints":len(archive_urls)}),flush=True)
                archive_status=None
                if archive_parquet:
                    stage="archive"
                    # Each configured local partition gets an isolated immutable
                    # archive checkpoint. Process one per cycle, round robin.
                    import hashlib
                    source=Path(archive_parquet[n%len(archive_parquet)]).resolve()
                    info=source.stat()
                    key=hashlib.sha256(f"{source}:{info.st_size}:{info.st_mtime_ns}".encode()).hexdigest()[:24]
                    archive_urls=list(dict.fromkeys([*archive_urls,*run_archive([source],work/"archive-bootstrap"/key,binary,
                                             limit=archive_limit,max_mib=archive_mib,allow_partial=True)]))
                    progress=work/"archive-bootstrap"/key/"archive-progress.json"
                    archive_status=json.loads(progress.read_text()).get("status") if progress.exists() else "unknown"
                    options["archive_candidates"]=archive_urls
                    extra.extend(archive_urls)
                    stage="discovery"
                catalogue_urls=[]
                if federated and auto_discover:
                    stage="federated_discovery"
                    catalogue_path=work/"federated-catalogue.json"
                    catalogue_urls=run_catalogue(catalogue_path)
                    options["catalogue_path"]=catalogue_path
                    options["catalogue_candidates"]=catalogue_urls
                    extra.extend(catalogue_urls)
                    print(json.dumps({"federated_candidates":len(catalogue_urls)}),flush=True)
                    stage="discovery"
                topic_urls=[]
                if federated and auto_discover:
                    stage="public_topic_discovery"
                    topic_path=work/"public-topic-catalogue.json"
                    try:
                        topic_urls=run_topics(topic_path,dsn=dsn)
                    except (OSError,ValueError,EOFError) as exc:
                        print(json.dumps({"public_topic_catalogue":"unavailable","error_type":type(exc).__name__}),flush=True)
                    options["topic_path"]=topic_path
                    options["topic_candidates"]=topic_urls
                    extra.extend(topic_urls)
                    stage="discovery"
                cdx_urls=[]
                if lightweight_cdx:
                    stage="lightweight_cdx"
                    cdx_work=work/"lightweight-cdx"/lightweight_cdx
                    cdx_urls=run_cdx(cdx_work,lightweight_cdx)
                    options["cdx_work"]=cdx_work
                    options["cdx_candidates"]=cdx_urls
                    extra.extend(cdx_urls)
                    stage="discovery"
                wat_urls=[]
                if wat:
                    wat_path,wat_urls=pending_wat(work,acquire=run_wat)
                    options["wat_state"]=wat_path
                    # Archived candidates enter the existing bounded origin
                    # rotation, not a manual publisher approval queue.
                    # Retain the existing YouTube HTML crawl exclusion.
                    wat_urls=[u for u in wat_urls if candidate_host(u)
                              and candidate_host(u) not in ('youtube.com','youtu.be')
                              and not candidate_host(u).endswith('.youtube.com')]
                if auto_discover:
                    hosts,selected,added=expand_scope(data,work,hosts,extra,[*wat_urls,*catalogue_urls,*topic_urls,*archive_urls,*cdx_urls])
                    if wat:
                        known=set(hosts)
                        permitted_wat=[u for u in wat_urls if candidate_host(u) in known]
                        options["wat_candidates"]=permitted_wat
                        print(json.dumps({"wat_discovered":len(wat_urls),
                                          "wat_deferred":len(wat_urls)-len(permitted_wat)}),flush=True)
                    options["sitemap_hosts"]=selected
                    print(json.dumps({"automatic_scope":len(hosts),"new_hosts":added,
                                      "sitemap_hosts":len(selected)}),flush=True)
                publication={"database_applied":False,"embeddings_written":0}
                stage="discovery"
                result=run_cycle(binary,data,work,hosts,extra,**options)
                if result.get("latest_snapshot"):
                    last_exported_snapshot=result["latest_snapshot"]
                    last_exported_records=result.get("exported_records",0)
                snapshot=None
                if dsn and result["latest_snapshot"]:
                    stage="publication"
                    snapshot=checked_snapshot(work,result["latest_snapshot"])
                    save_pending_publication(work,dsn,snapshot)
                if auto_discover:
                    stage="discovery"
                    update_discovery_schedule(work,selected)
                if snapshot is not None:
                    stage="publication"
                    publication=run_publish(snapshot,set(hosts),dsn,encoder=encoder)
                    clear_pending_publication(work)
                last={"cycle":n+1,"status":"ok",**result,**publication,"archive_status":archive_status,
                      "cdx_collection_status":cdx_selection_status,
                      "dataset_status":dataset_status,"dataset_error_type":dataset_error,
                      "dataset_retry_at":dataset_due if dataset_status=="deferred" else None,
                      "last_exported_snapshot":last_exported_snapshot,
                      "last_exported_records":last_exported_records}
            except Exception as exc:
                last={"cycle":n+1,"status":"error","stage":stage,"error_type":type(exc).__name__,
                      "database_applied":False if stage!="publication" else None}
                atomic_write(work/"lifecycle-status.json",json.dumps(last).encode())
                print(json.dumps(last),flush=True)
                raise RuntimeError("lifecycle stopped; check stage status") from None
            atomic_write(work/"lifecycle-status.json",json.dumps(last).encode())
            print(json.dumps(last),flush=True)
            if n+1<cycles: sleep(interval)
        return last


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--binary",type=Path,required=True)
    p.add_argument("--data",type=Path,required=True)
    p.add_argument("--work",type=Path,required=True)
    p.add_argument("--approved-hosts",type=Path,help="optional initial publisher seed file")
    p.add_argument("--candidates",type=Path,action="append",default=[])
    p.add_argument("--cycles",type=int,default=1)
    p.add_argument("--interval",type=int,default=900)
    p.add_argument("--pages",type=int,default=100)
    p.add_argument("--seconds",type=int,default=120)
    p.add_argument("--max-maps",type=int,default=2)
    p.add_argument("--crawl-rounds",type=int,default=1,
                   help="drain ready work in bounded ingestion rounds before the next discovery interval")
    p.add_argument("--apply-rehearsal",action="store_true")
    p.add_argument("--rehearsal-host")
    p.add_argument("--embeddings",action="store_true")
    p.add_argument("--auto-discover",action="store_true",help="automatically expand bounded provisional crawl scope")
    p.add_argument("--wat",action=argparse.BooleanOptionalAction,default=None,
                   help="enable or disable bounded open-web WAT discovery (default: enabled for host-free cold start without cached inputs)")
    p.add_argument("--federated-catalogue",action="store_true",help="include public federated publisher catalogue discovery")
    p.add_argument("--lightweight-cdx",help="rotate bounded public CDX range and publisher-prefix discovery; latest or collection ID")
    p.add_argument("--dataset-crawl",help="opt in to downloading additional URL-index partitions")
    p.add_argument("--dataset-mib",type=int,default=768)
    p.add_argument("--dataset-partitions",type=int,default=4)
    p.add_argument("--existing-sample",type=Path,action="append",default=[])
    p.add_argument("--archive-parquet",type=Path,action="append",default=[])
    p.add_argument("--archive-limit",type=int,default=120)
    p.add_argument("--archive-mib",type=int,default=24)
    args=p.parse_args()
    if args.approved_hosts is None:
        args.auto_discover=True
    if args.wat is None:
        # Cached acquisition can resume entirely from its existing inputs.
        # Preserve autonomous WAT cold start when no inputs are configured.
        args.wat=(args.approved_hosts is None and not args.candidates
                  and not args.dataset_crawl and not args.archive_parquet
                  and not args.federated_catalogue and not args.lightweight_cdx
                  and not cached_seed_files(args.work))
    if args.wat and not args.auto_discover: p.error('WAT requires --auto-discover')
    if args.federated_catalogue and not args.auto_discover: p.error("federated catalogue requires --auto-discover")
    if args.archive_parquet and not args.auto_discover: p.error("archive bootstrap requires --auto-discover")
    if args.lightweight_cdx and not args.auto_discover: p.error('lightweight CDX requires --auto-discover')
    if args.dataset_crawl and not args.auto_discover: p.error("dataset rotation requires --auto-discover")
    if len(args.candidates)>8: p.error("at most eight candidate files")
    if args.embeddings and not args.apply_rehearsal: p.error("embeddings require rehearsal publication")
    dsn=checked_database_url(args.rehearsal_host) if args.apply_rehearsal else None
    encoder=None
    if args.embeddings:
        from mobster.video_semantic_search import make_encoder
        encoder=make_encoder(os.environ["MOBSTER_E5_LOCAL_PATH"],os.environ["MOBSTER_E5_REVISION"])
    lifecycle(args.binary,args.data,args.work,args.approved_hosts,args.candidates,
              cycles=args.cycles,interval=args.interval,pages=args.pages,seconds=args.seconds,
              max_maps=args.max_maps,crawl_rounds=args.crawl_rounds,dsn=dsn,encoder=encoder,auto_discover=args.auto_discover,
              dataset_crawl=args.dataset_crawl,dataset_mib=args.dataset_mib,
              dataset_partitions=args.dataset_partitions,existing_samples=args.existing_sample,
              archive_parquet=args.archive_parquet,archive_limit=args.archive_limit,archive_mib=args.archive_mib,
              federated=args.federated_catalogue,lightweight_cdx=args.lightweight_cdx,wat=args.wat)


if __name__=="__main__":
    main()
