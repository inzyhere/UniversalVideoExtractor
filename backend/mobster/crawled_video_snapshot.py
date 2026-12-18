"""Bridge trusted local Rust/Tantivy crawler snapshots to existing Neon serving index.

Operator-only, bounded and metadata-only. Does not fetch URLs or query providers.
Projection upserts retain real fetch timestamps; an export does not refresh a URL.
"""
import argparse
from datetime import datetime,timezone,timedelta
from collections import Counter
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from .video_index import MAX_XML,MAX_ROWS
from .video_search import public_url,document_page,identity,episode,row,specific_video_metadata,video_navigation_url

def normalized_description(value):
    """None is unknown or malformed; an explicit empty string means absent."""
    if not isinstance(value,str) or "\x00" in value:
        return None
    try:
        if len(value.encode("utf-8"))>1024:
            return None
    except UnicodeError:
        return None
    return value.strip()


def description_status(record):
    """Measure optional publisher metadata without changing video admission."""
    value=record.get("description")
    normalized=normalized_description(value)
    if normalized is None:
        return "missing" if value is None else "invalid"
    return "present" if normalized else "missing"


def parse_snapshot(raw,now=None,*,diagnostics=None,metadata_diagnostics=None):
    def count(reason):
        if diagnostics is not None:
            diagnostics[reason]=diagnostics.get(reason,0)+1
    if not isinstance(raw,bytes) or len(raw)>MAX_XML: raise ValueError("invalid snapshot size")
    data=json.loads(raw)
    if not isinstance(data,dict) or data.get("version")!=1 or data.get("kind")!="crawler_video_snapshot" or data.get("admission")!="primary-video-v1":
        raise ValueError("invalid snapshot format")
    records=data.get("records")
    if not isinstance(records,list) or len(records)>MAX_ROWS: raise ValueError("invalid records")
    now=now or datetime.now(timezone.utc)
    docs={}
    descriptions={}
    for record in records:
        count("raw_records")
        if not isinstance(record,dict):
            count("invalid_record")
            continue
        url=public_url(record.get("url")); source=public_url(record.get("fetchedUrl"))
        if not url or not source:
            count("invalid_public_url")
            continue
        if document_page(url) or document_page(source) or video_navigation_url(source):
            count("document_or_navigation")
            continue
        if urlsplit(url).hostname!=urlsplit(source).hostname:
            count("cross_origin")
            continue
        thumb=public_url(record.get("thumbnail"))
        stamp=record.get("observedAt")
        if not thumb:
            count("invalid_thumbnail")
            continue
        if type(stamp) is not int:
            count("invalid_observation_time")
            continue
        try:
            observed=datetime.fromtimestamp(stamp,timezone.utc)
        except (ValueError,OverflowError,OSError):
            count("invalid_observation_time")
            continue
        if not now-timedelta(days=30)<=observed<=now:
            count("outside_freshness_window")
            continue
        candidate=row(record.get("title"),url,thumbnail=thumb,duration=record.get("duration"),
            published=record.get("publishedAt"),provider="Mobster Index")
        if not candidate:
            count("invalid_video_row")
            continue
        if not specific_video_metadata(candidate['title'],url,thumb):
            count("nonspecific_video_metadata")
            continue
        date=None
        if candidate["published_at"]:
            try:
                date=datetime.fromisoformat(candidate["published_at"].replace("Z","+00:00"))
                if date.tzinfo is None: date=date.replace(tzinfo=timezone.utc)
            except ValueError: pass
        key=identity(url)
        if len(key)>2048:
            count("invalid_identity")
            continue
        pair=episode(candidate["title"]) or (None,None)
        doc=(key,url,source,urlsplit(url).hostname,candidate["title"],thumb,
            int(candidate["duration"]) if candidate["duration"] else None,date,*pair,
            normalized_description(record.get("description")),observed)
        previous=docs.get(key)
        if previous is not None:
            count("duplicate_within_shard")
        else:
            count("eligible_within_shard")
        if (previous is None or previous[-1]<observed
                or (previous[-1]==observed and previous[:10]==doc[:10]
                    and previous[10] is None and doc[10] is not None)):
            docs[key]=doc
            if metadata_diagnostics is not None:
                descriptions[key]=description_status(record)
    if metadata_diagnostics is not None:
        for status in descriptions.values():
            name="description_"+status
            metadata_diagnostics[name]=metadata_diagnostics.get(name,0)+1
    return list(docs.values())

def import_snapshot(connection,docs):
    if not isinstance(docs,list) or len(docs)>MAX_ROWS: raise ValueError("invalid batch")
    # Older live-watch callers supply the original eleven fields. Preserve
    # that contract, treating their absent description as unknown.
    rows=[]
    for doc in docs:
        if not isinstance(doc,(tuple,list)) or len(doc) not in (11,12):
            raise ValueError("invalid snapshot row")
        if len(doc)==11:
            doc=(*doc[:-1],None,doc[-1])
        rows.append((*doc[:10],normalized_description(doc[10]),doc[-1]))
    with connection.cursor() as cur:
        cur.executemany("""INSERT INTO mobster_video_search_document
          (canonical_key,watch_url,publisher_sitemap,domain,title,thumbnail_url,duration_seconds,published_at,
           season_number,episode_number,video_description,observed_at,admission_kind)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'primary_watch')
          ON CONFLICT(canonical_key) DO UPDATE SET watch_url=excluded.watch_url,
            publisher_sitemap=excluded.publisher_sitemap,title=excluded.title,
            thumbnail_url=excluded.thumbnail_url,duration_seconds=excluded.duration_seconds,
            published_at=excluded.published_at,admission_kind=excluded.admission_kind,season_number=excluded.season_number,
            episode_number=excluded.episode_number,observed_at=excluded.observed_at,
            video_description=CASE
              WHEN excluded.video_description IS NULL
                AND mobster_video_search_document.observed_at=excluded.observed_at
                AND (mobster_video_search_document.watch_url,
                     mobster_video_search_document.publisher_sitemap,
                     mobster_video_search_document.title,
                     mobster_video_search_document.thumbnail_url,
                     mobster_video_search_document.admission_kind)
                   IS NOT DISTINCT FROM
                    (excluded.watch_url,excluded.publisher_sitemap,excluded.title,
                     excluded.thumbnail_url,excluded.admission_kind)
              THEN mobster_video_search_document.video_description
              ELSE excluded.video_description END
          WHERE mobster_video_search_document.domain=excluded.domain
            AND mobster_video_search_document.observed_at<=excluded.observed_at
            AND (mobster_video_search_document.observed_at<excluded.observed_at
                 OR (mobster_video_search_document.watch_url,
                     mobster_video_search_document.publisher_sitemap,
                     mobster_video_search_document.title,
                     mobster_video_search_document.thumbnail_url,
                     mobster_video_search_document.duration_seconds,
                     mobster_video_search_document.published_at,
                     mobster_video_search_document.admission_kind,
                     mobster_video_search_document.season_number,
                     mobster_video_search_document.episode_number)
                 IS DISTINCT FROM
                    (excluded.watch_url,excluded.publisher_sitemap,excluded.title,
                     excluded.thumbnail_url,excluded.duration_seconds,excluded.published_at,
                     excluded.admission_kind,excluded.season_number,excluded.episode_number)
                 OR (excluded.video_description IS NOT NULL AND
                     mobster_video_search_document.video_description IS DISTINCT FROM excluded.video_description))""",rows)
    return len(docs)

SHARD_ROWS=500
MAX_SHARDS=10000

def directory_manifest(directory):
    with (directory/"manifest.json").open("rb") as f:
        raw=f.read(4097)
    if len(raw)>4096: raise ValueError("oversized snapshot manifest")
    value=json.loads(raw)
    if not isinstance(value,dict) or value.get("version")!=1 or value.get("kind")!="crawler_video_snapshot_manifest" or value.get("admission")!="primary-video-v1":
        raise ValueError("invalid snapshot manifest")
    shards,total=value.get("shards"),value.get("records")
    if type(shards) is not int or type(total) is not int or not 0<=shards<=MAX_SHARDS or not 0<=total<=MAX_SHARDS*SHARD_ROWS or value.get("shardRows")!=SHARD_ROWS:
        raise ValueError("invalid manifest bounds")
    if shards!=(total+SHARD_ROWS-1)//SHARD_ROWS:
        raise ValueError("manifest count mismatch")
    expected={"manifest.json",*(f"part-{i:06}.json" for i in range(shards))}
    if {p.name for p in directory.iterdir()}!=expected:
        raise ValueError("incomplete or unexpected snapshot files")
    return shards,total

def directory_batches(directory,manifest,now,*,diagnostics=None,metadata_diagnostics=None):
    shards,total=manifest
    for i in range(shards):
        path=directory/f"part-{i:06}.json"
        if path.is_symlink() or not path.is_file(): raise ValueError("invalid shard file")
        with path.open("rb") as f: raw=f.read(MAX_XML+1)
        docs=parse_snapshot(raw,now,diagnostics=diagnostics,metadata_diagnostics=metadata_diagnostics)
        records=json.loads(raw)["records"]
        expected=min(SHARD_ROWS,total-i*SHARD_ROWS)
        if len(records)!=expected: raise ValueError("shard count mismatch")
        yield docs

def main():
    parser=argparse.ArgumentParser(description="Import independently crawled video metadata")
    parser.add_argument("snapshot",type=Path)
    parser.add_argument("--apply",action="store_true")
    args=parser.parse_args()
    if args.snapshot.is_dir():
        manifest=directory_manifest(args.snapshot)
        now=datetime.now(timezone.utc)
        # Validate all shards before any database write, retaining only a
        # bounded batch in memory. Operator must keep the directory immutable.
        diagnostics=Counter()
        metadata=Counter()
        eligible=sum(len(batch) for batch in directory_batches(args.snapshot,manifest,now,diagnostics=diagnostics,metadata_diagnostics=metadata))
        if args.apply:
            import psycopg
            with psycopg.connect(os.environ["DATABASE_URL"],connect_timeout=5) as db:
                for batch in directory_batches(args.snapshot,manifest,now):
                    import_snapshot(db,batch)
        print(json.dumps({"eligible":eligible,"shards":manifest[0],"records":manifest[1],"applied":args.apply,"projection_diagnostics":dict(diagnostics),"metadata_diagnostics":dict(metadata)}))
        return
    diagnostics=Counter()
    metadata=Counter()
    with args.snapshot.open("rb") as f: docs=parse_snapshot(f.read(MAX_XML+1),diagnostics=diagnostics,metadata_diagnostics=metadata)
    if args.apply:
        import psycopg
        with psycopg.connect(os.environ["DATABASE_URL"],connect_timeout=5) as db:
            import_snapshot(db,docs)
    print(json.dumps({"eligible":len(docs),"domains":len({d[3] for d in docs}),"applied":args.apply,"projection_diagnostics":dict(diagnostics),"metadata_diagnostics":dict(metadata)}))

if __name__=="__main__":
    main()
