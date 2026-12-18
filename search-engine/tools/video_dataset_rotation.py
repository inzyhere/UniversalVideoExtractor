"""Opt-in, restartable rotation of Common Crawl partitions for video discovery.

One bounded partition at a time; reuse local samples and existing DuckDB
extractor. Keep completed samples rather than deleting user data.
"""
import json
from pathlib import Path
import shutil
import subprocess

from common_crawl_index_sample import acquire, CRAWL, MIB, verify_parquet
from discover_video_publishers import atomic_write
from open_web_video_seeds import select_candidates_cli, export_candidates
from video_ingestion import read_lines

MAX_PARTITIONS=32
SUPPLEMENT="seeds-supplement-v1.txt"


def cached_seed_files(work):
    """Find completed local rotation inputs, without acquiring any data.

    Only published checkpoints count. Never ingest a partially downloaded or
    uncommitted partition, and never follow a checkpoint outside this root.
    """
    root=Path(work)/"datasets"
    if root.is_symlink():
        raise ValueError("invalid dataset root")
    if not root.is_dir():
        return []
    paths=[]
    for directory in sorted(root.iterdir()):
        if not CRAWL.fullmatch(directory.name) or not directory.is_dir():
            continue
        if directory.is_symlink():
            raise ValueError("invalid dataset directory")
        checkpoint=directory/"rotation.json"
        if not checkpoint.exists():
            continue
        if checkpoint.is_symlink():
            raise ValueError("invalid dataset checkpoint")
        with checkpoint.open("rb") as stream:
            raw=stream.read(65537)
        if len(raw)>65536:
            raise ValueError("oversized rotation checkpoint")
        state=json.loads(raw)
        if not isinstance(state,dict) or state.get("crawl")!=directory.name:
            raise ValueError("invalid rotation collection")
        completed=state.get("completed")
        if not isinstance(completed,list) or len(completed)>MAX_PARTITIONS:
            raise ValueError("invalid rotation checkpoint")
        for i,item in enumerate(completed):
            name=f"partition-{i:03d}"
            if (not isinstance(item,dict) or item.get("directory")!=name
                    or type(item.get("candidates")) is not int
                    or not 0<=item["candidates"]<=5000):
                raise ValueError("invalid completed partition")
            partition=directory/name
            seeds=partition/"seeds.txt"
            if partition.is_symlink() or seeds.is_symlink() or not seeds.is_file():
                raise ValueError("completed dataset seeds unavailable")
            paths.append(seeds.resolve())
            supplement=partition/SUPPLEMENT
            if supplement.is_symlink():
                raise ValueError("invalid supplemental seeds")
            if supplement.exists():
                if not supplement.is_file():
                    raise ValueError("invalid supplemental seeds")
                paths.append(supplement.resolve())
    return paths



def supplement_cached_seeds(work, *, extract=select_candidates_cli):
    """Extract one additional balanced sample from an already committed partition.

    Never download, overwrite original seeds, or read an incomplete partition.
    Called under the existing lifecycle lock. The atomic supplement itself is
    the completion checkpoint; even an empty result is recorded.
    """
    paths=cached_seed_files(work)
    binary=shutil.which("duckdb")
    if not binary:
        return {"status":"duckdb_unavailable"}
    if shutil.disk_usage(work).free<1024*MIB:
        return {"status":"disk_reserve"}
    skipped=[]
    for seeds in paths:
        if seeds.name!="seeds.txt":
            continue
        directory=seeds.parent
        output=directory/SUPPLEMENT
        if output.exists():
            continue
        plan=directory/"download-plan.json"
        if not plan.is_file() or plan.is_symlink():
            continue
        with plan.open("rb") as stream:
            raw=stream.read(65537)
        if len(raw)>65536:
            raise ValueError("oversized download plan")
        saved=json.loads(raw)
        crawl=directory.parent.name
        entries=saved.get("partitions")
        if saved.get("crawl")!=crawl or not isinstance(entries,list) or len(entries)!=1:
            raise ValueError("invalid local partition plan")
        entry=entries[0]
        source=entry["path"]
        prefix=f"cc-index/table/cc-main/warc/crawl={crawl}/subset=warc/"
        name=Path(source).name
        state=json.loads((directory.parent/"rotation.json").read_text())
        index=int(directory.name.removeprefix("partition-"))
        if (not source.startswith(prefix) or source!=prefix+name
                or not name.startswith("part-") or not name.endswith(".parquet")
                or state["completed"][index]["source"]!=source):
            raise ValueError("local partition identity mismatch")
        parquet=directory/name
        if parquet.is_symlink():
            raise ValueError("invalid local parquet")
        if not parquet.is_file():
            skipped.append({"collection":crawl,"partition":directory.name,"reason":"missing_parquet"})
            continue
        size=entry["bytes"]
        if type(size) is not int or not 8<=size<=2048*MIB:
            raise ValueError("invalid local parquet size")
        try:
            verify_parquet(parquet,size)
        except ValueError:
            # The retained archive is optional; do not extract from damaged
            # data or discard the previously committed candidate sample.
            skipped.append({"collection":crawl,"partition":directory.name,"reason":"invalid_parquet"})
            continue
        prior=list(dict.fromkeys(read_lines(seeds)))
        if len(prior)>5000:
            raise ValueError("invalid original seed count")
        try:
            rows=extract(binary,[parquet],5000,10,excluded=prior)
        except subprocess.CalledProcessError:
            return {"status":"extract_failed","collection":crawl,"partition":directory.name,
                    "skipped":skipped}
        old=set(prior)
        temp=directory/"supplement.tmp"
        temp.unlink(missing_ok=True)
        try:
            report=export_candidates(((u,d) for u,d in rows if u not in old),temp)
            atomic_write(output,temp.read_bytes())
        finally:
            temp.unlink(missing_ok=True)
        return {"status":"completed","collection":crawl,"partition":directory.name,
                "previous_candidates":len(prior),"additional_candidates":report["candidate_urls"],
                "skipped":skipped}
    return {"status":"no_usable_local_partition" if skipped else "no_pending_local_partition",
            "skipped":skipped}


def rotate(work,crawl,*,max_mib=768,max_partitions=4,existing=(),download=acquire,extract=select_candidates_cli):
    if not CRAWL.fullmatch(crawl) or not 1<=max_mib<=2048 or not 1<=max_partitions<=MAX_PARTITIONS:
        raise ValueError("invalid dataset rotation budget")
    work=Path(work)
    work.mkdir(parents=True,exist_ok=True)
    state_path=work/"rotation.json"
    state=json.loads(state_path.read_text()) if state_path.exists() else {"crawl":crawl,"completed":[]}
    if state["crawl"]!=crawl:
        raise ValueError("use a separate rotation directory for a different crawl")
    completed=state["completed"]
    if not isinstance(completed,list) or len(completed)>MAX_PARTITIONS:
        raise ValueError("invalid rotation checkpoint")
    # Reuse existing sample plans as exclusions, without reading/downloading
    # their data or changing those directories.
    excluded=set()
    for root in existing:
        plan=json.loads((Path(root)/"download-plan.json").read_text())
        if plan["crawl"]==crawl:
            excluded.update(entry["path"] for entry in plan["partitions"])
    for item in completed:
        excluded.add(item["source"])
    if len(completed)>=max_partitions:
        return [work/item["directory"]/"seeds.txt" for item in completed]
    directory=work/f"partition-{len(completed):03d}"
    directory.mkdir(exist_ok=True)
    if shutil.disk_usage(work).free<(max_mib+1024)*MIB:
        raise RuntimeError("dataset rotation paused: disk reserve")
    report=download(crawl,directory,count=1,max_mib=max_mib,excluded=excluded)
    item=report["partitions"][0]
    source=item["source"].removeprefix("https://data.commoncrawl.org/")
    if source in excluded:
        raise ValueError("rotation selected an already consumed partition")
    parquet=directory/item["file"]
    verify_parquet(parquet,item["bytes"])
    seeds=directory/"seeds.txt"
    # Atomic extraction publication; interrupted processing reuses download.
    if not seeds.exists():
        binary=shutil.which("duckdb")
        if not binary:
            raise RuntimeError("native DuckDB CLI required")
        rows=extract(binary,[parquet],5000,10)
        temp=directory/"seeds.tmp"
        temp.unlink(missing_ok=True)
        summary=export_candidates(rows,temp)
        atomic_write(seeds,temp.read_bytes())
        temp.unlink()
        print(json.dumps(summary),flush=True)
    completed.append({"source":source,"directory":directory.name,"candidates":len(read_lines(seeds))})
    atomic_write(state_path,json.dumps(state,indent=2).encode())
    print(json.dumps({"dataset_partition":len(completed),"candidates":completed[-1]["candidates"],
                      "dataset_rotation_complete":len(completed)>=max_partitions}),flush=True)
    return [work/item["directory"]/"seeds.txt" for item in completed]
