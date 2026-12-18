"""Download a small, reproducible sample of public Common Crawl URL-index files.

No AWS account, remote SQL, WARC payloads or database writes.
"""
import argparse
import gzip
import json
import re
import sys
import time
import http.client
import math
from email.utils import parsedate_to_datetime
from urllib.error import URLError, HTTPError
from pathlib import Path
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler

BASE = "https://data.commoncrawl.org/"
MAX_MANIFEST = 4 * 1024**2
MAX_EXPANDED = 8 * 1024**2
MIB = 1024**2
CRAWL = re.compile(r"CC-MAIN-\d{4}-\d{2}")


class DownloadDeferred(RuntimeError):
    """Temporary transfer failure; keep the existing plan and partial file."""
    def __init__(self, message, *, retry_after=3600):
        super().__init__(message)
        self.retry_after=retry_after


def retry_after_seconds(error, *, now=None):
    """Honor both HTTP Retry-After formats; malformed values defer conservatively."""
    value=(error.headers or {}).get("Retry-After","").strip()
    if not value:
        return None
    try:
        if value.isascii() and value.isdigit():
            return int(value)
        clock=time.time() if now is None else now
        return max(0,math.ceil(parsedate_to_datetime(value).timestamp()-clock))
    except (ValueError,TypeError,OverflowError,OSError,AttributeError):
        return 3600


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def paths_from_manifest(raw, crawl):
    if len(raw) > MAX_MANIFEST or not CRAWL.fullmatch(crawl):
        raise ValueError("invalid manifest")
    import io
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
        expanded = stream.read(MAX_EXPANDED+1)
    if len(expanded)>MAX_EXPANDED:
        raise ValueError("expanded manifest too large")
    prefix=f"cc-index/table/cc-main/warc/crawl={crawl}/subset=warc/"
    pattern=re.compile(re.escape(prefix)+r"part-[A-Za-z0-9._-]+\.parquet")
    return sorted({line for line in expanded.decode("utf-8").splitlines()
                   if pattern.fullmatch(line) and ".." not in line})


def sample_paths(paths, count):
    if not 1<=count<=16 or len(paths)<count:
        raise ValueError("insufficient partitions or invalid sample count")
    # Spread samples over sorted partition IDs rather than the first domain range.
    return [paths[(2*i+1)*len(paths)//(2*count)] for i in range(count)]


def choose_partitions(paths, count, budget, size_of, *, excluded=()):
    """Try spaced partitions first; inspect at most 32 object headers.

    Never download data here. Return exactly count files or report the
    smallest measured feasible total, rather than suggesting count=0.
    """
    excluded=set(excluded)
    remaining=[path for path in paths if path not in excluded]
    primary = sample_paths(remaining, count)
    candidates = list(dict.fromkeys(primary + sample_paths(remaining, min(len(remaining), max(8, count * 2)))))
    # Rotation previously excluded a file but still selected another near
    # the same midpoint. For a single new partition, prefer a distant
    # manifest-ID stratum, subject to the existing object-size budget.
    # Partition IDs are a spread heuristic, not verified geography.
    if excluded and count == 1:
        positions={path:i for i,path in enumerate(paths)}
        used=[positions[path] for path in excluded if path in positions]
        if used:
            candidates.sort(key=lambda path:(-min(abs(positions[path]-i) for i in used),
                                             positions[path]))
    measured = []
    for path in candidates:
        size = size_of(path)
        if type(size) is not int or size <= 0:
            raise ValueError("missing partition size")
        measured.append((path, size))
        # Keep preferred spread whenever it fits; use the smallest inspected
        # alternatives only if the initial sample is too large.
        if len(measured) >= count:
            preferred = measured[:count]
            if sum(size for _, size in preferred) <= budget:
                return preferred
            fitting = sorted(measured, key=lambda pair: (pair[1], pair[0]))[:count]
            if sum(size for _, size in fitting) <= budget:
                return sorted(fitting)
    smallest = sum(size for _, size in sorted(measured, key=lambda pair: pair[1])[:count])
    minimum_mib = (smallest + MIB - 1) // MIB
    raise ValueError(
        f"No {count}-partition sample fits {budget // MIB} MiB among "
        f"{len(measured)} inspected objects. Smallest measured total: "
        f"{minimum_mib} MiB. No dataset downloaded. Use a budget at least "
        f"{minimum_mib} MiB only if storage/data allow, or use the small CDX smoke path."
    )


def verify_parquet(path, size):
    if path.stat().st_size != size or size < 8:
        raise ValueError("incorrect partition size")
    with path.open("rb") as stream:
        if stream.read(4)!=b"PAR1":
            raise ValueError("invalid parquet header")
        stream.seek(-4,2)
        if stream.read(4)!=b"PAR1":
            raise ValueError("invalid parquet footer")


def download_partition(request, path, size, etag, destination, *, attempts=6, sleep=time.sleep):
    """Resume only the same object using conditional, validated byte ranges."""
    if attempts<1:
        raise ValueError("positive download attempts required")
    target=destination/Path(path).name
    partial=target.with_suffix(".partial")
    if target.exists():
        verify_parquet(target,size)
        return target
    for attempt in range(attempts):
        offset=partial.stat().st_size if partial.exists() else 0
        if offset>size:
            raise ValueError("partial exceeds declared size")
        if offset==size:
            verify_parquet(partial,size)
            partial.rename(target)
            return target
        headers={"If-Match":etag}
        if offset:
            headers["Range"]=f"bytes={offset}-"
        try:
            with request(path,headers=headers) as response:
                if response.headers.get("Content-Encoding","identity")!="identity":
                    raise ValueError("unexpected transfer encoding")
                if response.headers.get("ETag")!=etag:
                    raise ValueError("partition changed or ETag missing; refusing resume")
                if offset:
                    if response.status!=206 or response.headers.get("Content-Range")!=f"bytes {offset}-{size-1}/{size}":
                        raise ValueError("invalid resume range; partial preserved")
                elif response.status!=200:
                    raise ValueError("unexpected initial response status")
                if int(response.headers.get("Content-Length","-1"))!=size-offset:
                    raise ValueError("unexpected response length")
                received=offset
                progress=received//(16*MIB)
                with partial.open("ab") as stream:
                    while received<size:
                        # read1 saves available blocks rather than waiting for a
                        # full MiB during a slow or intermittent connection.
                        data=response.read1(min(256*1024,size-received))
                        if not data:
                            raise EOFError("connection ended before partition completed")
                        stream.write(data)
                        received+=len(data)
                        if received//(16*MIB)>progress:
                            progress=received//(16*MIB)
                            print(f"Downloaded {received/MIB:.1f}/{size/MIB:.1f} MiB",file=sys.stderr,flush=True)
            verify_parquet(partial,size)
            partial.rename(target)
            return target
        except HTTPError as exc:
            if exc.code not in (408,429,500,502,503,504):
                raise
            error=str(exc)
            delay=retry_after_seconds(exc)
            exc.close()
            # Do not ignore longer publisher backoff requests.
            if delay is not None and delay>120:
                raise DownloadDeferred("Server requested backoff; partial preserved",
                                       retry_after=delay) from exc
            retry_delay=delay if delay is not None else 2**attempt
        except (TimeoutError,ConnectionError,URLError,http.client.HTTPException,EOFError) as exc:
            error=str(exc)
            retry_delay=2**attempt
        saved=partial.stat().st_size if partial.exists() else 0
        print(f"Transfer interrupted ({error}); saved {saved/MIB:.1f} MiB; attempt {attempt+1}/{attempts}",file=sys.stderr,flush=True)
        if attempt+1<attempts:
            sleep(retry_delay)
    raise DownloadDeferred("Download retries exhausted; partial preserved",
                           retry_after=max(3600,retry_delay))


def acquire(crawl, destination, count=1, max_mib=512, *, opener=None, plan_only=False, excluded=()):
    if not CRAWL.fullmatch(crawl) or not 1<=max_mib<=2048 or not 1<=count<=16:
        raise ValueError("invalid download bounds")
    client=opener or build_opener(ProxyHandler({}),NoRedirect())
    def request(path, method="GET", headers=None):
        return client.open(Request(BASE+path,method=method,headers={
            "User-Agent":"MobsterIndexSample/1.0","Accept-Encoding":"identity",**(headers or {})}),timeout=90)
    plan=destination/"download-plan.json"
    with request(f"crawl-data/{crawl}/cc-index-table.paths.gz") as response:
        raw=response.read(MAX_MANIFEST+1)
    paths=paths_from_manifest(raw,crawl)
    metadata={}
    def size_of(path):
        with request(path,"HEAD") as response:
            size=int(response.headers["Content-Length"])
            etag=response.headers.get("ETag","")
            if not re.fullmatch(r'"[^"\\r\\n]+"',etag):
                raise ValueError("strong object ETag required for resume")
            metadata[path]=(size,etag)
            return size
    if not plan_only and plan.exists():
        saved=json.loads(plan.read_text(encoding="utf-8"))
        entries=saved["partitions"]
        if saved["crawl"]!=crawl or len(entries)!=count:
            raise ValueError("saved plan does not match requested crawl/count")
        chosen=[]
        for entry in entries:
            path=entry["path"]
            if path not in paths or path in [p for p,_ in chosen]:
                raise ValueError("saved plan has invalid partition")
            size=size_of(path)
            if metadata[path]!=(entry["bytes"],entry["etag"]):
                raise ValueError("remote partition changed; partial preserved")
            chosen.append((path,size))
        if sum(n for _,n in chosen)>max_mib*MIB:
            raise ValueError("saved plan exceeds requested budget")
    else:
        if not plan_only and destination.exists() and any(destination.iterdir()):
            raise ValueError("nonempty destination without a download plan")
        chosen=choose_partitions(paths,count,max_mib*MIB,size_of,excluded=excluded)
    if plan_only:
        return {"crawl":crawl,"partitions":[{"source":BASE+p,"bytes":n}
                for p,n in chosen],"bytes":sum(n for _,n in chosen),"plan_only":True,"indexed":False}
    destination.mkdir(parents=True,exist_ok=True)
    if not plan.exists():
        payload={"crawl":crawl,"partitions":[{"path":p,"bytes":n,"etag":metadata[p][1]} for p,n in chosen]}
        with plan.open("x",encoding="utf-8") as stream:
            json.dump(payload,stream)
    records=[]
    for path,size in chosen:
        target=download_partition(request,path,size,metadata[path][1],destination)
        records.append({"file":target.name,"source":BASE+path,"bytes":size})
    report={"crawl":crawl,"partitions":records,"bytes":sum(n for _,n in chosen),"indexed":False}
    temp=destination/"sample.json.tmp"
    temp.write_text(json.dumps(report,indent=2),encoding="utf-8")
    temp.replace(destination/"sample.json")
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--crawl",required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--partitions",type=int,default=1)
    parser.add_argument("--max-mib",type=int,default=512)
    parser.add_argument("--plan-only",action="store_true",help="inspect object sizes without downloading partitions")
    args=parser.parse_args()
    print(json.dumps(acquire(args.crawl,args.output,args.partitions,args.max_mib,plan_only=args.plan_only)))


if __name__=="__main__":
    main()
