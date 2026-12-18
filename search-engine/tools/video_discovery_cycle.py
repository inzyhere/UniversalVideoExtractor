#!/usr/bin/env python3
"""One bounded discovery/ingestion cycle; review new publishers separately."""
import argparse
from collections import Counter, defaultdict, deque
from contextlib import closing
import fcntl
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time
from urllib.parse import urlsplit, unquote, parse_qsl, urlencode, urlunsplit

from discover_video_publishers import approved_hosts, atomic_write, discover, acknowledge
from video_ingestion import candidate_host, is_navigation, read_lines, ingest, frontier_status
from mobster.video_search import public_url, document_page
from mobster.video_discovery_urls import canonical_youtube_watch
from federated_video_catalogue import acknowledge_catalogue
from public_topic_catalogue import acknowledge_topics
from lightweight_video_discovery import acknowledge as acknowledge_cdx
from open_web_video_seeds import WATCH as ARCHIVE_WATCH

WATCH = re.compile(r"/(?:watch|watch-online|video|videos|episode|episodes|shorts|reels|talks|w)/[^/?]+", re.I)
MAX_INVENTORY = 200
MAX_SEEDS = 10000
# Per-cycle budgets for unverified hints, not publisher-wide coverage limits.
MAX_WEAK_PER_HOST = 8
MAX_OBSERVED_PER_HOST = 4
_COLLECTION_ORDER = {'discussed', 'downloaded', 'favorited', 'featured',
                     'longest', 'rated', 'viewed', 'watched', 'popular', 'latest', 'recent', 'trending'}


def group(host):
    return host.removeprefix("www.")


def is_watch(url):
    if not candidate_host(url) or not public_url(url) or document_page(url) or is_navigation(url):
        return False
    path = unquote(urlsplit(url).path)
    parts = [p.casefold() for p in path.split("/") if p]
    # Links scraped from watch pages can be relative UI routes or email
    # addresses resolved as paths. Do not spend weak-hint crawl slots on
    # those or explicit collection pagination. Metadata-backed candidates
    # retain their separate path through merge_seeds.
    if (any(re.fullmatch(r"[^/@\s]+@[^/@\s]+\.[^/@\s]+",p) for p in parts)
            or (parts and parts[-1] in {"cookie-settings","cookie-preferences"})
            or any(p=="page" and parts[i+1].isdigit()
                   for i,p in enumerate(parts[:-1]))):
        return False
    # A collection browse/sort route is weak negative evidence, not a
    # judgement about the publisher. Explicit video metadata has its own lane.
    if "browse" in parts or (len(parts) >= 2 and
            parts[-1] in _COLLECTION_ORDER and
            any(p in ("video", "videos") for p in parts[:-1])):
        return False
    return bool(WATCH.search(url.split("?",1)[0]) or
                re.search(ARCHIVE_WATCH,path,re.I) or re.search(r"/watch\?v=[\w-]+",url))


def publisher_inventory(data, approved, extra, *, now=None, exploration_limit=0):
    """Read observed links and queued watch URLs; never fetch unknown hosts."""
    now = int(time.time()) if now is None else now
    reviewed = {group(h) for h in approved}
    approved = set(approved)
    evidence = defaultdict(set)
    counts = Counter()
    examples = {}
    seen=set()
    path = Path(data) / "frontier.sqlite"
    if path.exists():
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=5)) as db:
            for src,dst in db.execute("""SELECT source_host,destination_host FROM host_link_edges
                     WHERE last_seen_at>=? ORDER BY last_seen_at DESC,source_host,destination_host
                     LIMIT 100000""",(now-30*86400,)):
                if src in approved and dst not in approved:
                    evidence[dst].add(group(src))
            for url,host in db.execute("""SELECT url,host FROM frontier WHERE depth>0
                     AND state IN ('queued','done') ORDER BY discovered_at DESC,url LIMIT 100000"""):
                if host not in approved and candidate_host(url)==host and is_watch(url) and url not in seen:
                    seen.add(url)
                    counts[host]+=1
                    examples.setdefault(host,url)
    for url in extra:
        host=candidate_host(url)
        if host and host not in approved and is_watch(url) and url not in seen:
            seen.add(url)
            counts[host]+=1
            examples.setdefault(host,url)
    # Link evidence alone is not evidence of video hosting. Review list only
    # includes hosts with at least one video-shaped URL.
    # Stable digest breaks equal-evidence ties without concentrating crawl
    # scope in alphabetically adjacent publisher names.
    ranked=sorted(counts,key=lambda h:(group(h) in reviewed,-len(evidence[h]),-min(counts[h],50),
                                      hashlib.sha256(h.encode()).digest(),h))
    # The display inventory is bounded, but a nomination pass can reserve
    # an independent sample of low-evidence origins beyond the first page.
    # These are crawl hypotheses, never verified video or safety evidence.
    if not 0 <= exploration_limit <= MAX_INVENTORY:
        raise ValueError("invalid exploration limit")
    selected=ranked[:MAX_INVENTORY]
    if exploration_limit:
        singletons=[h for h in ranked if group(h) not in reviewed and counts[h]==1 and not evidence[h]]
        # A known base/www group is not the same as an authorized exact
        # origin. Keep real candidate URLs on the other origin discoverable.
        aliases=[h for h in ranked if group(h) in reviewed]
        selected=list(dict.fromkeys([*selected,*singletons[:exploration_limit],*aliases[:exploration_limit]]))
    return [{"host":h,"observed_linking_publishers":len(evidence[h]),
             "candidate_observations":counts[h],"example_url":examples[h],
             "status":"review_required"} for h in selected]


def observed_seed_url(url):
    """Collapse known YouTube time offsets in weak observed-link hints only."""
    p=urlsplit(url)
    if p.hostname!="www.youtube.com" or p.path!="/watch":
        return url
    try:
        pairs=parse_qsl(p.query,keep_blank_values=True,strict_parsing=True,max_num_fields=12)
    except ValueError:
        return url
    if len({key for key,_ in pairs})!=len(pairs):
        return url
    offsets=[value for key,value in pairs if key=="t"]
    if len(offsets)!=1 or not re.fullmatch(r"[0-9]{1,10}s?",offsets[0]):
        return url
    cleaned=urlunsplit(p._replace(query=urlencode([(k,v) for k,v in pairs if k!="t"])))
    return canonical_youtube_watch(cleaned) or url


def reviewed_frontier_candidates(data, approved):
    """Promote observed watch URLs only after their exact host is reviewed."""
    path=Path(data)/"frontier.sqlite"
    if not path.exists() or not approved:
        return []
    lanes=defaultdict(list)
    group_counts=Counter()
    seen=set()
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=5)) as db:
        # Sitemap cooldowns are unrelated to links already in the frontier.
        # Inspect a bounded shared window, then interleave exact approved hosts.
        for url,host in db.execute("""SELECT url,host FROM frontier
            WHERE depth>0 AND state='queued'
            ORDER BY discovered_at ASC,url LIMIT 100000"""):
            if (host in approved and group_counts[group(host)]<MAX_OBSERVED_PER_HOST and
                    candidate_host(url)==host and public_url(url) and
                    not document_page(url) and is_watch(url)):
                seed=observed_seed_url(url)
                if seed in seen:
                    continue
                # Existing depth-zero jobs own retry and recrawl scheduling.
                if seed!=url and db.execute(
                        "SELECT 1 FROM frontier WHERE url=? AND depth=0 LIMIT 1",(seed,)).fetchone():
                    continue
                seen.add(seed)
                lanes[host].append(seed)
                group_counts[group(host)]+=1
    return [lanes[h][i] for i in range(max(map(len,lanes.values()),default=0))
            for h in sorted(lanes) if i<len(lanes[h])][:MAX_SEEDS]


def fresh_direct_hints(data, urls):
    """Reserve direct weak slots for new seeds or depth-positive promotions.

    The native frontier owns every existing explicit seed, including stale
    completed and terminal failed jobs. Re-enqueue cannot reset these jobs.
    Source-acknowledged inputs retain their independent acknowledgement path.
    """
    urls=list(dict.fromkeys(urls))
    path=Path(data)/"frontier.sqlite"
    if not path.exists() or not urls:
        return urls
    suppressed=set()
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=5)) as db:
        for start in range(0,len(urls),400):
            batch=urls[start:start+400]
            placeholders=",".join("?" for _ in batch)
            for url, in db.execute(
                    "SELECT url FROM frontier WHERE depth=0 AND url IN ("+placeholders+")",
                    batch):
                suppressed.add(url)
    return [url for url in urls if url not in suppressed]


def merge_seeds(sources, approved, *, metadata_candidates=()):
    lanes=defaultdict(list)
    seen=set()
    metadata=tuple(dict.fromkeys(metadata_candidates))
    # Preserve the existing metadata-backed priority. A hint does not
    # grant publication; the native crawler still validates it.
    for url in metadata:
        host=candidate_host(url)
        if (host in approved and public_url(url) and not document_page(url)
                and not is_navigation(url)):
            seen.add(url)
            lanes[host].append(url)

    # Each source gets a turn within each publisher group. Previously a
    # continually full observed/sitemap lane could exhaust the entire weak
    # quota before CDX or direct hints were even considered.
    weak=defaultdict(dict)
    for source_id,source in enumerate(sources):
        source_seen=set()
        for url in source:
            host=candidate_host(url)
            if (host not in approved or url in seen or url in source_seen
                    or not public_url(url) or document_page(url)
                    or is_navigation(url) or not is_watch(url)):
                continue
            source_seen.add(url)
            bucket=weak[group(host)].setdefault(source_id,deque())
            # Any overlap with earlier sources already consumes the shared
            # group quota, so eight distinct candidates per source suffice.
            if len(bucket)<MAX_WEAK_PER_HOST:
                bucket.append((host,url))
    for buckets in weak.values():
        remaining=MAX_WEAK_PER_HOST
        active=deque(buckets.values())
        while active and remaining:
            bucket=active.popleft()
            while bucket and bucket[0][1] in seen:
                bucket.popleft()
            if not bucket:
                continue
            host,url=bucket.popleft()
            seen.add(url)
            lanes[host].append(url)
            remaining-=1
            if bucket:
                active.append(bucket)

    # Balanced, deterministic host ordering rather than a single big sitemap.
    result=[]
    for n in range(max(map(len,lanes.values()),default=0)):
        for host in sorted(lanes):
            if n<len(lanes[host]):
                result.append(lanes[host][n])
                if len(result)>=MAX_SEEDS: return result
    return result


def cycle(binary,data,work,hosts,extra,*,max_maps=2,pages=100,seconds=120,rounds=1,
          run_discovery=discover,run_ingestion=ingest,sitemap_hosts=None,archive_candidates=(),
          catalogue_path=None,catalogue_candidates=(),cdx_work=None,cdx_candidates=(),
          topic_path=None,topic_candidates=(),wat_candidates=(),wat_state=None):
    data,work=Path(data).resolve(),Path(work).resolve()
    if data==work or data in work.parents:
        raise ValueError("work directory must be outside crawler data")
    if not 1<=pages<=1000 or not 1<=seconds<=3600 or not 1<=rounds<=20:
        raise ValueError("invalid crawl budget")
    work.mkdir(parents=True,exist_ok=True)
    with (work/".cycle.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        approved=set(hosts)
        weak_sitemap=[]
        sitemap=run_discovery(hosts if sitemap_hosts is None else sitemap_hosts,work/"publisher-state",work/"sitemap-seeds.txt",
                              max_maps=max_maps,require_ack=True,weak_sink=weak_sitemap,weak_filter=is_watch)
        weak_set=set(weak_sitemap)
        strong_sitemap=[u for u in sitemap if u not in weak_set]
        # Previously observed links can enter the seed queue independently
        # of the sitemap schedule. The Rust origin policy still gates fetching.
        observed=reviewed_frontier_candidates(data,approved)
        direct=fresh_direct_hints(data,extra)
        # Share the same group budget fairly across independent weak sources.
        seeds=merge_seeds([observed,weak_sitemap,cdx_candidates,direct],approved,metadata_candidates=[*wat_candidates,*catalogue_candidates,*topic_candidates,*archive_candidates,*strong_sitemap])
        atomic_write(work/"combined-seeds.txt",("".join(u+"\n" for u in seeds)).encode())
        result=None
        acknowledged=0
        # A persisted frontier is independent of fresh discovery output.
        if seeds or frontier_status(data,approved)["ready"]:
            result=run_ingestion(binary,data,work/"exports",seeds,approved,
                                 rounds=rounds,pages=pages,seconds=seconds)
            accepted=result.get("acknowledged_seeds",[])
            acknowledged=acknowledge(work/"publisher-state",accepted)
            if catalogue_path is not None:
                acknowledge_catalogue(catalogue_path,set(accepted))
            if cdx_work is not None:
                acknowledge_cdx(cdx_work,set(accepted))
            if topic_path is not None:
                acknowledge_topics(topic_path,set(accepted))
        # Remove WAT hints only after the existing Rust frontier acknowledges
        # admission. Unselected or deferred hosts survive into the next cycle.
        wat_acknowledged=0
        if wat_state is not None and result is not None:
            state=json.loads(Path(wat_state).read_text(encoding="utf-8"))
            accepted_wat=set(wat_candidates)&set(accepted)
            pending=[url for url in state["urls"] if url not in accepted_wat]
            wat_acknowledged=len(state["urls"])-len(pending)
            state["urls"]=pending
            atomic_write(Path(wat_state),json.dumps(state).encode())
        review=publisher_inventory(data,approved,extra)
        atomic_write(work/"publisher-review.json",json.dumps(review,ensure_ascii=False,indent=2).encode())
        selected=set(seeds)
        acknowledged_set=set(accepted) if result else set()
        source_counts={name:{"offered":len(set(urls)),
                             "selected":len(set(urls)&selected),
                             "acknowledged":len(set(urls)&acknowledged_set)}
                       for name,urls in (("observed_links",observed),
                           ("ordinary_sitemap",weak_sitemap),("cdx",cdx_candidates),
                           ("direct_hints",direct),("wat",wat_candidates),
                           ("video_sitemap",strong_sitemap))}
        summary={"source_candidate_counts":source_counts,"approved_hosts":len(hosts),"sitemap_candidates":len(sitemap),"sitemap_weak_candidates":len(weak_sitemap),
                 "sitemap_acknowledged":acknowledged,"wat_candidates":len(wat_candidates),"wat_acknowledged":wat_acknowledged,"public_topic_candidates":len(topic_candidates),"combined_seeds":len(seeds),"fresh_direct_hints":len(direct),"suppressed_direct_hints":len(set(extra))-len(direct),"reviewed_link_candidates":len(observed),"new_review_candidates":len(review),
                 "latest_snapshot":result["snapshot"] if result else None,
                 "exported_records":result.get("exported_records",0) if result else None,
                 "exported_shards":result.get("shards",0) if result else None,
                 "seed_acknowledgements":len(set(accepted)) if result else 0,
                 "frontier":frontier_status(data,approved),
                 "database_applied":False}
        atomic_write(work/"last-cycle.json",json.dumps(summary,indent=2).encode())
        print(json.dumps(summary),flush=True)
        return summary


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--approved-hosts",type=Path,required=True)
    parser.add_argument("--candidates",type=Path,action="append",default=[])
    parser.add_argument("--data",type=Path,required=True)
    parser.add_argument("--work",type=Path,required=True)
    parser.add_argument("--binary",type=Path,required=True)
    parser.add_argument("--max-maps",type=int,default=2)
    parser.add_argument("--pages",type=int,default=100)
    parser.add_argument("--seconds",type=int,default=120)
    parser.add_argument("--rounds",type=int,default=1)
    args=parser.parse_args()
    if len(args.candidates)>8: parser.error("at most eight local candidate files")
    extra=[url for path in args.candidates for url in read_lines(path)]
    cycle(args.binary,args.data,args.work,approved_hosts(args.approved_hosts),extra,
          max_maps=args.max_maps,pages=args.pages,seconds=args.seconds,rounds=args.rounds)


if __name__=="__main__":
    main()
