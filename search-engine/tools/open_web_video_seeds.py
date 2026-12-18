"""Extract diverse candidate watch-page URLs from local Common Crawl URL-index Parquet.

No search provider calls, media downloads, remote SQL, database writes or index
admission. All candidates must be reviewed and live-crawled by Mobster.
"""
import argparse
import json
import csv
import io
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit, unquote
import re

MAX_FILES = 16
MAX_INPUT_BYTES = 2 * 1024**3
MAX_SEEDS = 10000

# Match path segments, not arbitrary substrings in hostnames or query values.
# Podcast is a topic/format, not proof of audio-only content. Explicit watch,
# video or episode paths remain weak hypotheses until the native video check.
WATCH = r'/(watch|watch-online|video|videos|episode|episodes|talks|on-demand)/[^/]+|/v/[a-z0-9_-]{3,}/?$|/(shorts|reels|w)/([a-z0-9_-]{11}|[a-z0-9_-]{22}|[a-f0-9-]{36})/?$'
DOCUMENT = r'/(wiki|blog|blogs|article|articles|news|forums|forum|community|posts|threads|signup|subscribe|category|categories|tag|tags|topics|page|collections|products|product|shop|store|docs|documentation|people|photos|cookies|privacy|terms|playlist|playlists)(/|$)|/(index|default)(\.[a-z0-9]+)?(/|$)'
# Coarse triage only; unknown domains still require publisher review.
SENSITIVE = r'(^|[^a-z0-9])(adult|porn|xxx|sex|nude|nsfw|fetish|erotic|escort)([^a-z0-9]|$)'


QUERY = """
        WITH candidates AS (
            SELECT url, lower(url_host_registered_domain) AS domain,
                   max(fetch_time) AS captured
            FROM read_parquet(?)
            WHERE fetch_status=200 AND content_mime_type='text/html'
              AND url_protocol='https' AND url_host_registered_domain IS NOT NULL
              AND length(url) BETWEEN 1 AND 2048
              AND url NOT IN (SELECT unnest(CAST(? AS VARCHAR[])))
              AND NOT regexp_matches(lower(url_path), ?)
              AND NOT regexp_matches(lower(url_host_registered_domain || '/' || url_path), ?)
              AND (regexp_matches(lower(url_path), ?)
                   OR (lower(url_path)='/watch' AND regexp_matches(coalesce(url_query,''),'(^|&)v=[A-Za-z0-9_-]+(&|$)')))
            GROUP BY url, lower(url_host_registered_domain)
        ), balanced AS (
            SELECT url, domain, captured,
                   row_number() OVER (PARTITION BY domain ORDER BY captured DESC NULLS LAST,url) AS slot
            FROM candidates
        )
        SELECT url, domain FROM balanced WHERE slot<=?
        ORDER BY slot, md5(domain), domain, url LIMIT ?
        """
SETTINGS = (
    "SET threads=2",
    "SET memory_limit='256MB'",
    "SET max_temp_directory_size='512MB'",
    "SET autoinstall_known_extensions=false",
    "SET autoload_known_extensions=false",
)


def parameters(paths,limit,per_domain,*,excluded=()):
    if not 1 <= limit <= MAX_SEEDS or not 1 <= per_domain <= 50:
        raise ValueError("invalid candidate budget")
    excluded=list(dict.fromkeys(excluded))
    if len(excluded)>MAX_SEEDS or any(not isinstance(u,str) or len(u)>2048 for u in excluded):
        raise ValueError("invalid previously sampled candidate list")
    return [list(map(str,paths)),excluded,DOCUMENT,SENSITIVE,WATCH,per_domain,limit]


def select_candidates(connection, paths, limit, per_domain, *, excluded=()):
    return connection.execute(QUERY,parameters(paths,limit,per_domain,excluded=excluded)).fetchall()


def sql_literal(value):
    if type(value) is int:
        return str(value)
    if isinstance(value,list):
        return "["+",".join(sql_literal(v) for v in value)+"]"
    if not isinstance(value,str) or any(ord(c)<32 for c in value):
        raise ValueError("invalid SQL literal")
    return "'"+value.replace("'","''")+"'"


def select_candidates_cli(binary,paths,limit,per_domain,*,excluded=(),run=subprocess.run):
    # The SQL template is fixed; values are escaped once, not shell expanded.
    pieces=QUERY.split("?")
    params=parameters(paths,limit,per_domain,excluded=excluded)
    if len(pieces)!=len(params)+1:
        raise RuntimeError("query parameter mismatch")
    sql=pieces[0]+"".join(sql_literal(value)+tail for value,tail in zip(params,pieces[1:]))
    script=";\n".join(SETTINGS)+";\n"+sql+";\n"
    result=run([binary,"-batch","-bail","-csv","-header","-init","/dev/null",":memory:"],
               input=script,text=True,capture_output=True,check=True)
    reader=csv.DictReader(io.StringIO(result.stdout))
    if reader.fieldnames!=["url","domain"]:
        raise ValueError("unexpected DuckDB CLI output")
    rows=[]
    for item in reader:
        if set(item)!={"url","domain"} or None in item.values():
            raise ValueError("invalid CLI result")
        rows.append((item["url"],item["domain"]))
        if len(rows)>limit:
            raise ValueError("CLI result exceeds requested limit")
    return rows


def export_candidates(rows, output):
    urls = set()
    domains = set()
    with output.open("x", encoding="utf-8") as stream:
        for url, domain in rows:
            if not isinstance(url, str) or any(c.isspace() or ord(c)<32 or c=="\\" for c in url):
                continue
            try:
                parsed = urlsplit(url)
                if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None or parsed.password is not None or parsed.port not in (None,443):
                    continue
            except ValueError:
                continue
            decoded_path=unquote(parsed.path).lower()
            if (re.search(DOCUMENT,decoded_path) or
                    re.search(SENSITIVE, (parsed.hostname+'/'+decoded_path).lower())):
                continue
            if url in urls:
                continue
            urls.add(url)
            domains.add(domain)
            stream.write(url+"\n")
    return {"candidate_urls": len(urls), "registered_domains": len(domains),
            "indexed": False, "database_applied": False, "publisher_review_required": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("parquet", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--engine",choices=("auto","python","cli"),default="auto")
    parser.add_argument("--limit", type=int, default=1000)
    parser.add_argument("--per-domain", type=int, default=10)
    args = parser.parse_args()
    paths = [p.resolve() for p in args.parquet]
    if (not 1 <= len(paths) <= MAX_FILES or len(set(paths)) != len(paths)
            or any(not p.is_file() or p.suffix != ".parquet" for p in paths)
            or sum(p.stat().st_size for p in paths) > MAX_INPUT_BYTES):
        parser.error("provide up to 16 local Parquet files, total <=2 GiB")
    if args.engine!="cli":
        try:
            import duckdb
        except ImportError:
            duckdb=None
    else:
        duckdb=None
    if duckdb is not None:
        with duckdb.connect() as db:
            for setting in SETTINGS:
                db.execute(setting)
            rows=select_candidates(db,paths,args.limit,args.per_domain)
    else:
        binary=shutil.which("duckdb")
        if args.engine=="python" or binary is None:
            parser.error("DuckDB unavailable; on Termux install the native duckdb package with pkg install duckdb")
        try:
            rows=select_candidates_cli(binary,paths,args.limit,args.per_domain)
        except subprocess.CalledProcessError as exc:
            parser.exit(1, "DuckDB CLI failed:\n"+(exc.stderr or str(exc))+"\n")
    print(json.dumps(export_candidates(rows, args.output)))


if __name__ == "__main__":
    main()
