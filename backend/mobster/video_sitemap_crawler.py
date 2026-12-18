"""Operator-approved, bounded publisher video sitemap harvesting.

No search-request-driven crawling, HTML execution, video downloads or redirects.
Fetches run outside the serving request in an approved background worker.
"""
import argparse
from collections import deque
import gzip
import http.client
import ipaddress
import json
import logging
import os
from pathlib import Path
import re
import socket
import ssl
import time
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

from .video_index import MAX_XML, MAX_ROWS, NS, parse_sitemap, import_documents
from .video_search import public_url, watch_page, video_navigation_url

AGENT = "MobsterVideoBot"
MAX_ROBOTS = 512 * 1024
MAX_QUEUE = 2000
MAX_MAPS = 12
MAX_ROWS_PER_RUN = MAX_ROWS
MAX_WEAK_HINTS = 64


def same_origin(url, origin):
    safe = public_url(url)
    if not safe:
        return False
    a,b = urlsplit(safe),urlsplit(origin)
    return a.hostname == b.hostname and a.port in (None,443)


def public_addresses(host):
    addresses = list(dict.fromkeys(info[4][0] for info in socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)))
    if not addresses or any(not ipaddress.ip_address(ip).is_global for ip in addresses):
        raise ValueError("non-public publisher address")
    # Respect resolver preference while giving the other IP family a chance
    # if the preferred route is unreachable. All answers are validated first.
    first=addresses[0]
    alternate=next((ip for ip in addresses
                    if ipaddress.ip_address(ip).version!=ipaddress.ip_address(first).version),None)
    return list(dict.fromkeys([first,*([alternate] if alternate else []),*addresses]))[:3]


class PublisherHTTPError(ValueError):
    def __init__(self,status,location=None,retry_after=None):
        super().__init__("publisher HTTP "+str(status))
        self.status=status
        self.retry_after=retry_after
        self.has_redirect=bool(location) and 300<=status<400
        # Kept only for safe permanent-redirect nomination; never logged.
        self.location=location if self.has_redirect and isinstance(location,str) and len(location)<=2048 else None


def diagnostic(url,stage,error=None,**fields):
    # Do not print query strings, credentials, response bodies or raw exception
    # messages. Even operator-supplied sitemap paths can contain private tokens.
    p=urlsplit(url)
    result={"host":p.hostname,"stage":stage,**fields}
    if error is not None:
        result["error_type"]=type(error).__name__
        if isinstance(error,PublisherHTTPError):
            result["http_status"]=error.status
            result["redirect_offered"]=error.has_redirect
        elif isinstance(error,ET.ParseError):
            result["xml_position"]=list(error.position)
        elif isinstance(error,socket.gaierror):
            result["dns_errno"]=error.errno
    return result


class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host, addresses):
        super().__init__(host,443,timeout=5,context=ssl.create_default_context())
        self.addresses = tuple(addresses)

    def connect(self):
        # Retry only TCP establishment on prevalidated public addresses.
        # Once TLS starts, certificate failures are terminal; never replay
        # an HTTP request or evade an HTTP denial via a different address.
        error=None
        for address in self.addresses:
            try:
                raw = socket.create_connection((address,443),timeout=5)
            except OSError as exc:
                error=exc
                continue
            try:
                self.sock = self._context.wrap_socket(raw,server_hostname=self.host)
                return
            except Exception:
                raw.close()
                raise
        raise error or OSError("publisher has no usable public address")


def retention_header_permits(value):
    """Recognize only explicitly nonrestrictive X-Robots-Tag directives.

    Never override denial (including other-agent denial), unknown directives,
    snippet/preview limits, expiry, or cache privacy restrictions. This keeps
    prior fail-closed behavior except well-defined unrestricted directives.
    """
    if value is None or not value.strip():
        return True
    if len(value)>4096:
        return False
    unrestricted = {'all','index','follow','max-snippet:-1',
                    'max-video-preview:-1','max-image-preview:large'}
    directives = [re.sub(r'\s*:\s*', ':', part.strip().lower())
                  for part in value.split(',')]
    return bool(directives) and all(part in unrestricted for part in directives)


def fetch(url, origin, max_bytes, *, watch=False, metadata=False, accept="application/xml,text/xml,text/plain,application/gzip"):
    if not same_origin(url,origin):
        raise ValueError("outside approved publisher")
    p=urlsplit(url)
    connection=PinnedHTTPS(p.hostname,public_addresses(p.hostname))
    deadline=time.monotonic()+20
    try:
        target=(p.path or "/")+("?" + p.query if p.query else "")
        connection.request("GET",target,
            headers={"User-Agent":AGENT+"/1.0","Accept-Encoding":"identity",
                     "Accept":accept})
        response=connection.getresponse()
        if response.status!=200:
            raise PublisherHTTPError(response.status,response.getheader("Location"),response.getheader("Retry-After"))
        if watch or metadata:
            cache = response.getheader("Cache-Control","").lower()
            exclusion = None
            if not retention_header_permits(response.getheader("X-Robots-Tag")):
                exclusion = "robots_header"
            elif "no-store" in cache or "private" in cache:
                exclusion = "cache_privacy"
            elif response.headers.get_content_type() != ("application/json" if metadata else "text/html"):
                exclusion = "media_type"
            if exclusion:
                logging.info("Publisher host=%s transport_exclusion=%s",p.hostname,exclusion)
                return b""
        if response.getheader("Content-Encoding","identity").lower()!="identity":
            raise ValueError("unsupported HTTP encoding")
        chunks=bytearray()
        while True:
            if time.monotonic()>deadline:
                raise TimeoutError("publisher fetch deadline")
            block=response.read1(min(65536,max_bytes+1-len(chunks)))
            if not block:
                break
            chunks.extend(block)
            if len(chunks)>max_bytes:
                raise ValueError("publisher response too large")
        return bytes(chunks)
    finally:
        connection.close()


def normalize_robot_pattern(pattern):
    """Decode percent-encoded unreserved ASCII per RFC 9309/3986.

    Keep encoded reserved bytes literal (and normalize hexadecimal case);
    malformed escapes remain fail-closed. Actual encoded request targets
    are still refused by this crawler's URL policy.
    """
    if re.search(r'%(?![0-9A-Fa-f]{2})', pattern):
        raise ValueError("malformed robots escape")
    def replace(match):
        value=int(match.group()[1:],16)
        char=chr(value)
        return char if re.fullmatch(r'[A-Za-z0-9._~-]', char) else match.group().upper()
    return re.sub(r'%[0-9A-Fa-f]{2}',replace,pattern)


def robots_policy(raw):
    """Conservative policy: honour every applicable denial, including wildcard
    and end anchors. Allow rules never override denials in this crawler.
    Unsupported encoding or unavailable robots stops the source."""
    if not isinstance(raw,bytes) or len(raw)>MAX_ROBOTS:
        raise ValueError("invalid robots")
    body=raw.decode("utf-8-sig")
    if "\x00" in body or body.lstrip().startswith("<"):
        raise ValueError("not robots text")
    groups=[]; agents=[]; rules=[]; maps=[]; delay=2.0
    def flush():
        if agents: groups.append((list(agents),list(rules)))
    for line in body.splitlines():
        line=line.split("#",1)[0].strip()
        if ":" not in line: continue
        key,value=line.split(":",1)
        key,value=key.strip().lower(),value.strip()
        if key=="sitemap":
            if len(maps)<MAX_QUEUE: maps.append(value)
        elif key=="user-agent":
            if rules:
                flush(); agents=[]; rules=[]
            agents.append(value.lower())
        elif key in ("allow","disallow") and agents:
            if value:
                rules.append((key,value))
        elif key=="crawl-delay" and agents:
            try:
                seconds=float(value)
                if not 0<=seconds<=60: raise ValueError()
                delay=max(delay,seconds)
            except ValueError:
                raise ValueError("unsupported crawl delay") from None
    flush()
    denies=[]
    for names,entries in groups:
        if any(name=="*" or AGENT.lower().startswith(name) for name in names if name):
            for kind,pattern in entries:
                if kind=="disallow":
                    if len(pattern)>2048: raise ValueError("unsupported robots rule")
                    anchored=pattern.endswith("$")
                    # Split wildcard syntax before normalization so escaped
                    # metacharacters remain literal.
                    path=pattern[:-1] if anchored else pattern
                    expr=".*".join(re.escape(normalize_robot_pattern(part)) for part in path.split("*"))
                    denies.append(re.compile("^"+expr+("$" if anchored else "")))
                    if len(denies)>5000: raise ValueError("too many robots rules")
    def allowed(url):
        p=urlsplit(url)
        # Deny encoded paths conservatively rather than misinterpret robots rules.
        if "%" in p.path or "%" in p.query or any(part in {".",".."} for part in p.path.split("/")): return False
        return not any(rule.search((p.path or "/")+("?" + p.query if p.query else "")) for rule in denies)
    return allowed,maps,delay


def decode_xml(raw):
    if raw.startswith(b"\x1f\x8b"):
        import io
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
            raw=stream.read(MAX_XML+1)
    if len(raw)>MAX_XML: raise ValueError("expanded sitemap too large")
    decoded=raw.decode("utf-8-sig")
    if "\x00" in decoded or "<!DOCTYPE" in decoded.upper() or "<!ENTITY" in decoded.upper():
        raise ValueError("unsupported sitemap XML")
    return raw,ET.fromstring(decoded)


def harvest(origin, pending=None, seen=None, *, fetcher=fetch, sleeper=time.sleep, max_maps=MAX_MAPS, on_error=None, on_diagnostic=None, on_weak_candidates=None, on_video_candidates=None):
    if not 1<=max_maps<=MAX_MAPS: raise ValueError("invalid crawl budget")
    p=urlsplit(origin)
    if not public_url(origin) or p.path not in ("","/") or p.query:
        raise ValueError("approved publisher must be HTTPS origin")
    origin="https://"+p.hostname
    try:
        allowed,maps,delay=robots_policy(fetcher(origin+"/robots.txt",origin,MAX_ROBOTS))
    except (OSError,ValueError,http.client.HTTPException) as exc:
        if on_diagnostic is not None: on_diagnostic(diagnostic(origin,"robots",exc))
        raise
    if on_diagnostic is not None:
        on_diagnostic(diagnostic(origin,"robots_ok",advertised=len(maps)))
    if pending is not None and (not isinstance(pending,list) or len(pending)>MAX_QUEUE):
        raise ValueError("invalid pending queue")
    if seen is not None and (not isinstance(seen,list) or len(seen)>MAX_QUEUE):
        raise ValueError("invalid seen queue")
    done=set(seen or [])
    if any(not isinstance(x,str) or not same_origin(x,origin) for x in done):
        raise ValueError("invalid seen origin")
    initial=maps if pending is None else pending
    if on_weak_candidates is not None and pending is None and not maps:
        # Conventional sitemap discovery only after successful robots policy.
        initial=[origin+"/sitemap.xml"]
    queue=deque(dict.fromkeys(initial))
    if len(queue)>MAX_QUEUE: raise ValueError("too many sitemap URLs")
    documents={}
    weak_hints={}
    video_hints={}
    declared_video_urls=set()
    retry=[]
    requests=0
    while queue and requests<max_maps:
        url=queue.popleft()
        if url in done or not same_origin(url,origin) or not allowed(url): continue
        sleeper(delay)
        requests+=1
        stage="sitemap_fetch"
        try:
            response=fetcher(url,origin,MAX_XML)
            stage="sitemap_xml"
            raw,root=decode_xml(response)
            stage="sitemap_parse"
            if root.tag=="{"+NS["s"]+"}sitemapindex":
                children=[n.text.strip() for n in root.findall("s:sitemap/s:loc",NS) if n.text]
                if on_weak_candidates is not None:
                    # Prioritize likely video maps without excluding others.
                    children.sort(key=lambda u: not bool(re.search(r"video|watch",urlsplit(u).path,re.I)) if same_origin(u,origin) else True)
                for child in children:
                    if same_origin(child,origin) and child not in done and child not in queue and child not in retry and allowed(child):
                        if len(queue)>=MAX_QUEUE: raise ValueError("sitemap frontier exceeds budget")
                        queue.append(child)
            elif root.tag=="{"+NS["s"]+"}urlset":
                nominations={}
                def note_video(link,title):
                    from .video_watch import target
                    if (len(nominations)<MAX_WEAK_HINTS and same_origin(link,origin)
                            and target(link,metadata_evidence=True) and allowed(link)):
                        nominations[link]=title
                batch=parse_sitemap(raw,url,on_video_hint=note_video if on_video_candidates else None)
                batch=[d for d in batch if allowed(d[1])]
                if on_diagnostic is not None:
                    on_diagnostic(diagnostic(url,"urlset",eligible=len(batch),xml_bytes=len(raw)))
                if len(documents)+len(batch)>MAX_ROWS_PER_RUN:
                    queue.appendleft(url)
                    break
                documents.update((d[0],d) for d in batch)
                if on_weak_candidates is not None or on_video_candidates is not None:
                    for node in root.findall("s:url",NS):
                        hint=public_url(node.findtext("s:loc",default="",namespaces=NS))
                        if not hint or not same_origin(hint,origin):
                            continue
                        # An explicit video declaration belongs to the strict
                        # metadata lane even when the same URL also appears
                        # as a plain entry in another map in this harvest.
                        if node.findall("v:video",NS):
                            if hint in declared_video_urls:
                                video_hints.pop(hint,None)
                            elif hint in nominations and len(video_hints)<MAX_WEAK_HINTS:
                                video_hints[hint]=nominations[hint]
                            declared_video_urls.add(hint)
                            weak_hints.pop(hint,None)
                            continue
                        if (len(weak_hints)<MAX_WEAK_HINTS and hint not in declared_video_urls
                                and allowed(hint) and watch_page(hint)
                                and not video_navigation_url(hint)):
                            weak_hints.setdefault(hint,None)
            else:
                raise ValueError("unsupported sitemap root")
        except (OSError,EOFError,ValueError,ET.ParseError,http.client.HTTPException) as exc:
            # Missing resources are terminal for this crawl cycle. Other
            # failures are deferred until the next round, not retried in-loop.
            missing=isinstance(exc,PublisherHTTPError) and exc.status in (404,410)
            if missing:
                done.add(url)
            else:
                retry.append(url)
            if on_error is not None: on_error("sitemap_unavailable")
            if on_diagnostic is not None: on_diagnostic(diagnostic(url,stage,exc))
            # Respect upstream throttling or access denial for the whole host.
            if isinstance(exc,PublisherHTTPError) and exc.status in (401,403,429,503):
                break
            if len(done)>MAX_QUEUE: raise ValueError("completed frontier exceeds budget")
            continue
        done.add(url)
        if len(done)>MAX_QUEUE: raise ValueError("completed frontier exceeds budget")
    following=list(dict.fromkeys([*queue,*retry]))
    if len(following)>MAX_QUEUE: raise ValueError("retry frontier exceeds budget")
    if on_weak_candidates is not None:
        strong={d[1] for d in documents.values()}
        on_weak_candidates([u for u in weak_hints if u not in strong])
    if on_video_candidates is not None:
        on_video_candidates(video_hints)
    return list(documents.values()),following,sorted(done),requests


def main():
    parser=argparse.ArgumentParser(description="Harvest approved publisher video sitemaps")
    parser.add_argument("--origin",required=True)
    parser.add_argument("--checkpoint",type=Path,required=True)
    parser.add_argument("--max-maps",type=int,default=6)
    parser.add_argument("--apply",action="store_true")
    parser.add_argument("--diagnose",action="store_true",help="Print bounded per-stage failure categories")
    args=parser.parse_args()
    state={}
    if args.checkpoint.exists():
        with args.checkpoint.open("rb") as f:
            raw=f.read(10*1024*1024+1)
        if len(raw)>10*1024*1024: raise ValueError("checkpoint too large")
        state=json.loads(raw)
        if state.get("origin")!=args.origin: raise ValueError("checkpoint source mismatch")
    # An exhausted queue starts a fresh cycle on next explicit run.
    pending=state.get("pending") or None
    seen=state.get("seen") if pending is not None else None
    errors=[]
    report=(lambda event: print(json.dumps(event),flush=True)) if args.diagnose else None
    docs,following,done,requests=harvest(args.origin,pending,seen,max_maps=args.max_maps,
        on_error=errors.append,on_diagnostic=report)
    print(json.dumps({"eligible":len(docs),"requests":requests,"pending":len(following),
                      "applied":args.apply,"status":"partial_failure" if errors else "ok"}))
    if not args.apply: return
    import psycopg
    with psycopg.connect(os.environ["DATABASE_URL"],connect_timeout=5) as db:
        import_documents(db,docs)
    # Persist only after database commit. Crash before rename safely replays upserts.
    args.checkpoint.parent.mkdir(parents=True,exist_ok=True)
    temp=args.checkpoint.with_name(args.checkpoint.name+".tmp")
    with temp.open("w",encoding="utf-8") as f:
        json.dump({"origin":args.origin,"pending":following,"seen":done},f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp,args.checkpoint)

if __name__=="__main__":
    main()
