#!/usr/bin/env python3
"""Harvest reviewed publisher video sitemaps into live-crawl seeds.

No database access, query-time APIs, media downloads or Parquet dependency.
Persist per-publisher candidate URLs and sitemap progress atomically.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import fcntl
from http.client import HTTPException
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from mobster.video_sitemap_crawler import harvest
from mobster.video_search import public_url, specific_video_metadata
from video_ingestion import read_lines, candidate_host, is_navigation

MAX_HOSTS = 32
MAX_CANDIDATES = 10000
MAX_PER_HOST = 300
MAX_BUFFER = 5000
MAX_STATE = 16 * 1024 * 1024
REFRESH_SECONDS = 86400
MIN_REFRESH_SECONDS = 21600
MAX_REFRESH_SECONDS = 172800


def failure_delay(failures):
    return min(86400,3600*2**min(max(failures-1,0),5))


def refresh_delay(yield_score):
    # Candidate discovery yield, not a ranking or playback signal.
    return MIN_REFRESH_SECONDS if yield_score>=40 else (REFRESH_SECONDS if yield_score>=1 else MAX_REFRESH_SECONDS)


def atomic_write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def load_state(path, origin):
    if not path.exists():
        return {"origin": origin, "pending": None, "seen": [], "urls": [], "next_run": 0}
    with path.open("rb") as stream:
        raw = stream.read(MAX_STATE + 1)
    if len(raw) > MAX_STATE:
        raise ValueError("publisher checkpoint exceeds limit")
    state = json.loads(raw)
    if state.get("origin") != origin:
        raise ValueError("publisher checkpoint origin mismatch")
    if not isinstance(state.get("urls"),list) or len(state["urls"])>MAX_PER_HOST:
        raise ValueError("invalid checkpoint URLs")
    host = urlsplit(origin).hostname
    buffer=state.get("buffer",[])
    if not isinstance(buffer,list) or len(buffer)>MAX_BUFFER:
        raise ValueError("invalid checkpoint backlog")
    if any(not isinstance(u,str) or candidate_host(u)!=host or is_navigation(u)
           for u in [*state["urls"],*buffer]):
        raise ValueError("invalid checkpoint candidate")
    weak=state.get("weak_urls",[])
    if not isinstance(weak,list) or any(not isinstance(u,str) for u in weak) or not set(weak)<=set(state["urls"]+buffer):
        raise ValueError("invalid weak checkpoint candidates")
    return state


def discover_one(host, directory, max_maps, *, now=None, fetch=harvest, require_ack=False, weak_filter=None):
    now = int(time.time()) if now is None else now
    origin = "https://" + host
    path = directory / (host + ".json")
    state = load_state(path, origin)
    if require_ack and state["urls"]:
        return state["urls"], {"host":host,"status":"awaiting_admission","new":0,"total":len(state["urls"])}
    if now < state["next_run"]:
        return state["urls"], {"host":host,"status":"deferred","new":0,"total":len(state["urls"])}
    # Drain an already fetched sitemap batch before making more HTTP requests.
    # Each bounded seed batch remains persisted until its next due time.
    buffer=state.get("buffer",[])
    if buffer:
        urls=buffer[:MAX_PER_HOST]
        remaining=buffer[MAX_PER_HOST:]
        delay=60 if remaining else (failure_delay(state.get("failures",0))
              if state.get("failures",0) else (60 if state["pending"] else refresh_delay(state.get("yield_score",1))))
        state.update(urls=urls,buffer=remaining,next_run=now+delay,
                     weak_urls=[u for u in state.get("weak_urls",[]) if u in set(urls+remaining)])
        atomic_write(path,json.dumps(state).encode())
        return urls,{"host":host,"status":"backlog","new":len(urls),"total":len(urls),"remaining":len(remaining)}
    # At the start of a new cycle refresh candidates, not prior database rows.
    pending = state["pending"]
    seen = state["seen"] if pending is not None else None
    previous = state["urls"] if pending is not None else []
    errors = []
    weak=[]
    diagnostics=[]
    try:
        docs, following, done, requests = fetch(origin,pending,seen,max_maps=max_maps,
                                                on_error=errors.append,on_diagnostic=diagnostics.append,
                                                **({"on_weak_candidates":weak.extend} if require_ack else {}))
    except (OSError, ValueError, HTTPException) as exc:
        failures=min(10,int(state.get("failures",0))+1)
        state.update(failures=failures,next_run=now+failure_delay(failures))
        atomic_write(path,json.dumps(state).encode())
        return state["urls"], {"host":host,"status":"unavailable","error":type(exc).__name__,
                              "diagnostics":diagnostics[:12]}
    discovered = []
    for doc in docs:
        url = doc[1]
        if (public_url(url) and candidate_host(url)==host and not is_navigation(url)
                and specific_video_metadata(doc[4],url,doc[5])):
            discovered.append(url)
    # Harvest can return up to 5000 validated rows. Never truncate its
    # remaining rows or sitemap frontier simply because the output batch is 300.
    strong=set(discovered)
    weak=[u for u in dict.fromkeys(weak) if public_url(u) and candidate_host(u)==host
          and not is_navigation(u) and u not in strong
          and (weak_filter is None or weak_filter(u))][:64]
    combined=list(dict.fromkeys(discovered))
    combined.extend(weak[:MAX_BUFFER-len(combined)])
    # Preserve earlier small batches while an index is being traversed.
    if len(previous)+len(combined)<=MAX_PER_HOST:
        combined=list(dict.fromkeys(previous+combined))
    if len(combined)>MAX_BUFFER:
        raise ValueError("harvest exceeds candidate backlog budget")
    urls,buffer=combined[:MAX_PER_HOST],combined[MAX_PER_HOST:]
    if errors and not urls:
        urls=state["urls"]
    complete=not following
    failures=min(10,int(state.get("failures",0))+1) if errors else 0
    score=(3*int(state.get("yield_score",0))+min(len(set(discovered)),300)+3)//4
    # Cooldowns override refresh priority after a publisher error.
    delay=failure_delay(failures) if errors else (refresh_delay(score) if complete else 60)
    weak_set=(set(state.get("weak_urls",[]))|set(weak))-strong
    state={"origin":origin,"pending":None if complete else following,
           "seen":[] if complete else done,"urls":urls,"buffer":buffer,
           "weak_urls":[u for u in urls+buffer if u in weak_set],
           "yield_score":score,"failures":failures,
           "next_run":now+(60 if buffer else delay)}
    atomic_write(path,json.dumps(state).encode())
    return urls, {"host":host,"status":"partial" if errors else "ok",
                  "maps":requests,"new":len(set(urls)-set(previous)),"total":len(urls),"remaining":len(buffer),
                  "weak_candidates":len(weak),"diagnostics":diagnostics[:12]}


def approved_hosts(path, *, max_hosts=MAX_HOSTS):
    hosts=list(dict.fromkeys(read_lines(path)))
    if not 1<=len(hosts)<=max_hosts or any(
            len(h)>253 or candidate_host("https://"+h)!=h or not public_url("https://"+h)
            or any(not (c.isascii() and (c.isalnum() or c in ".-")) for c in h)
            for h in hosts):
        raise ValueError(f"provide 1..{max_hosts} exact public hostnames")
    return hosts


def discover(hosts, directory, output, *, max_maps=2, workers=3, run=discover_one, require_ack=False, weak_sink=None, weak_filter=None):
    if not 1<=max_maps<=6 or not 1<=workers<=4:
        raise ValueError("invalid discovery budget")
    directory.mkdir(parents=True,exist_ok=True)
    output.parent.mkdir(parents=True,exist_ok=True)
    with (directory/".discovery.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        # Never run www and bare aliases in parallel. The existing sitemap
        # crawler enforces per-origin robots, delays, DNS pinning and bounds.
        groups={}
        for h in hosts:
            groups.setdefault(h.removeprefix("www."),[]).append(h)
        def group(items):
            options={"require_ack":True} if require_ack else {}
            if weak_filter is not None:
                options["weak_filter"]=weak_filter
            return [run(h,directory,max_maps,**options) for h in items]
        batches=[]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for result in pool.map(group,groups.values()):
                for urls, report in result:
                    batches.append(urls)
                    print(json.dumps(report),flush=True)
        # Round robin across publishers, independent of completion timing.
        urls=list(dict.fromkeys(batch[n] for n in range(MAX_PER_HOST)
                                for batch in batches if n<len(batch)))[:MAX_CANDIDATES]
        if weak_sink is not None:
            weak=set()
            for host in hosts:
                state=load_state(directory/(host+".json"),"https://"+host)
                weak.update(state.get("weak_urls",[]))
            weak_sink.extend(u for u in urls if u in weak)
        atomic_write(output,("".join(u+"\n" for u in urls)).encode())
        print(json.dumps({"candidates":len(urls),"hosts":len(hosts),
                          "indexed":False,"database_applied":False}),flush=True)
        return urls


def acknowledge(directory, accepted):
    """Remove only explicitly persisted seed URLs; replay after a crash is safe."""
    if not accepted or not directory.is_dir():
        return 0
    by_host={}
    for url in accepted:
        host=candidate_host(url)
        if host:
            by_host.setdefault(host,set()).add(url)
    count=0
    with (directory/".discovery.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        for host,urls in by_host.items():
            path=directory/(host+".json")
            if not path.is_file():
                continue
            state=load_state(path,"https://"+host)
            previous=state["urls"]
            state["urls"]=[u for u in previous if u not in urls]
            removed=len(previous)-len(state["urls"])
            if removed:
                state["weak_urls"]=[u for u in state.get("weak_urls",[]) if u not in urls]
                atomic_write(path,json.dumps(state).encode())
                count+=removed
    return count


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--approved-hosts",type=Path,required=True)
    p.add_argument("--state",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--max-maps",type=int,default=2)
    p.add_argument("--workers",type=int,default=3)
    args=p.parse_args()
    discover(approved_hosts(args.approved_hosts),args.state,args.output,
             max_maps=args.max_maps,workers=args.workers)


if __name__=="__main__":
    main()
