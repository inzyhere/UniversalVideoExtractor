"""Standalone discovery-only smoke probe; no DB, Rust build or crawler state changes."""
import argparse
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from common_crawl_cdx_manifest import latest_collection
from common_crawl_index_sample import CRAWL
from federated_video_catalogue import discover_catalogue, PROBE_HOSTS
from lightweight_video_discovery import sample, targeted_sample
from video_ingestion import candidate_host, is_navigation
from mobster.video_search import public_url, document_page


def probe(crawl,*,run_catalogue=discover_catalogue,run_cdx=sample,resolve=latest_collection,cdx_cursor=0,bootstrap=False,targeted=False,federated_only=False,seed_output=None):
    # No existing production/rehearsal state is read or modified.
    with TemporaryDirectory(prefix="mobster-discovery-probe-") as temp:
        root=Path(temp)
        seeds=set()
        def lane(name,action,path):
            began=time.monotonic()
            captured=io.StringIO()
            try:
                with redirect_stdout(captured):
                    urls=action()
                state=json.loads(path.read_text()) if path.exists() else {}
                seeds.update(u for u in urls if public_url(u) and candidate_host(u)
                             and not document_page(u) and not is_navigation(u))
                # Only aggregate results and known diagnostic fields, not URL
                # lists, publisher names, raw exception text or credentials.
                diagnostics=[]
                for line in captured.getvalue().splitlines():
                    try:
                        row=json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(row,dict):
                        continue
                    safe={k:row[k] for k in (
                        "federated_stage","lightweight_cdx","status","error_type","failure_stage",
                        "failure_reason","http_status","reported_total","page_hosts","known_hosts",
                        "rows","candidates","next_offset","cursor","strata") if k in row}
                    if safe:
                        diagnostics.append(safe)
                result={"source":name,"status":"candidates_found" if urls else "no_candidates",
                        "candidate_count":len(urls),"publisher_count":len({candidate_host(u) for u in urls}),
                        "diagnostics":diagnostics}
                for key in ("directory_status","catalogue_attempted","catalogue_completed",
                            "windows_read","blocks_read","manifest_bytes","cursor","record_metrics","next_due",
                            "mode","queries_attempted","queries_completed"):
                    if key in state:
                        result[key]=state[key]
                if state.get("status") in ("deferred","no_valid_blocks") or state.get("directory_status")=="unavailable":
                    result["status"]="partial" if urls else "source_unavailable"
            except Exception as exc:
                result={"source":name,"status":"error","error_type":type(exc).__name__,
                        "candidate_count":0,"publisher_count":0}
            result["elapsed_seconds"]=round(time.monotonic()-began,2)
            return result
        catalogue_path=root/"federated.json"
        federation=lane("federated",lambda:run_catalogue(catalogue_path,**({"bootstrap_hosts":PROBE_HOSTS} if bootstrap else {})),catalogue_path)
        if federated_only:
            cdx={"source":"cdx","status":"skipped","candidate_count":0,"publisher_count":0}
        else:
            try:
                collection=resolve() if crawl=="latest" else crawl
                if not isinstance(collection,str) or not CRAWL.fullmatch(collection):
                    raise ValueError("invalid collection")
            except Exception as exc:
                cdx={"source":"cdx","status":"error","error_type":type(exc).__name__,
                     "candidate_count":0,"publisher_count":0}
            else:
                cdx=lane("cdx",lambda:targeted_sample(root/"cdx",collection) if targeted else run_cdx(root/"cdx",collection,**({"initial_cursor":cdx_cursor} if cdx_cursor else {})),root/"cdx"/"cdx-sampling.json")
                cdx["collection"]=collection
        if seed_output is not None and seeds:
            output=Path(seed_output)
            # Exclusive creation: never overwrite an earlier reviewed seed set.
            with output.open("x",encoding="utf-8") as stream:
                stream.write("".join(u+"\n" for u in sorted(seeds)))
        return {"federated":federation,"cdx":cdx,
                "both_sources_produced_candidates":all(x["candidate_count"]>0 for x in (federation,cdx)),
                "unique_candidate_count":len(seeds),"seed_file_written":bool(seed_output is not None and seeds),
                "indexed":False,"database_applied":False}


def probe_wat(*, seed_output=None, acquire=None, samples=1):
    """Test the independent snapshot lane without any publisher fetch or DB."""
    if acquire is None:
        from mobster.video_open_web import snapshot_candidates
        acquire = lambda: snapshot_candidates(samples=samples)
    began = time.monotonic()
    try:
        seeds = sorted({url for url in acquire() if public_url(url)
                        and candidate_host(url) and not document_page(url)
                        and not is_navigation(url)})
    except Exception as exc:
        return {"source": "wat", "status": "error", "error_type": type(exc).__name__,
                "candidate_count": 0, "publisher_count": 0, "seed_file_written": False,
                "indexed": False, "database_applied": False,
                "elapsed_seconds": round(time.monotonic()-began, 2)}
    if seed_output is not None and seeds:
        with Path(seed_output).open("x", encoding="utf-8") as stream:
            stream.write("".join(url+"\n" for url in seeds))
    return {"source": "wat", "status": "candidates_found" if seeds else "no_candidates",
            "candidate_count": len(seeds),
            "publisher_count": len({candidate_host(url) for url in seeds}),
            "seed_file_written": bool(seed_output is not None and seeds),
            "indexed": False, "database_applied": False,
            "elapsed_seconds": round(time.monotonic()-began, 2)}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--crawl",default="latest")
    parser.add_argument("--wat-only",action="store_true",help="sample the latest Common Crawl WAT snapshot, without providers or DB")
    parser.add_argument("--wat-samples",type=int,default=1,choices=range(1,9),help="number of distinct WAT files to sample (2 MiB each)")
    parser.add_argument("--cdx-cursor",type=int,default=0)
    parser.add_argument("--bootstrap-hosts",action="store_true",help="probe independently documented PeerTube hosts")
    parser.add_argument("--targeted-cdx",action="store_true",help="probe bounded watch URL prefixes instead of random ranges")
    parser.add_argument("--federated-only",action="store_true",help="skip CDX while its upstream is in backoff")
    parser.add_argument("--seed-output",type=Path,help="write deduplicated candidates to a new local seed file")
    args=parser.parse_args()
    if not 0<=args.cdx_cursor<=1000000:
        parser.error("invalid cursor")
    if args.targeted_cdx and args.cdx_cursor:
        parser.error("targeted CDX and byte-range cursor are mutually exclusive")
    if args.federated_only and (args.targeted_cdx or args.cdx_cursor):
        parser.error("CDX options cannot be used with --federated-only")
    if args.seed_output is not None and args.seed_output.exists():
        parser.error("seed output already exists")
    if args.wat_samples != 1 and not args.wat_only:
        parser.error("--wat-samples requires --wat-only")
    if args.wat_only:
        if (args.crawl != "latest" or args.cdx_cursor or args.bootstrap_hosts
                or args.targeted_cdx or args.federated_only):
            parser.error("--wat-only cannot be combined with catalogue/CDX options")
        report = probe_wat(seed_output=args.seed_output, samples=args.wat_samples)
        report['requested_samples'] = args.wat_samples
        print(json.dumps(report, indent=2))
        raise SystemExit(0 if report["candidate_count"] else 2)
    report=probe(args.crawl,cdx_cursor=args.cdx_cursor,bootstrap=args.bootstrap_hosts,targeted=args.targeted_cdx,
                 federated_only=args.federated_only,seed_output=args.seed_output)
    print(json.dumps(report,indent=2))
    if not (report["federated"]["candidate_count"] if args.federated_only else report["both_sources_produced_candidates"]):
        raise SystemExit(2)

if __name__=="__main__":
    main()
