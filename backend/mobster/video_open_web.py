"""Bounded independent URL discovery from Common Crawl WAT metadata.

A snapshot is a source of candidate URLs, not current video or safety evidence.
Reuse the existing origin transport, verifier, and canonical PostgreSQL index.
No full archive download, raw query forwarding, playback grant, or provider
specific host allowlist. Uses the existing robots-aware crawl policy.
"""
from datetime import datetime, timezone
from hashlib import sha256
import gzip
import io
import json
import logging
import re
from urllib.parse import urljoin, urlsplit
from urllib.request import Request
from urllib.error import HTTPError, URLError
from socket import gaierror

from .video_discovery_providers import Provider, _client
from .video_discovery_urls import canonical_youtube_watch
from .video_watch import target
from .video_search import public_url, document_page, video_navigation_url

CATALOGUE = 'https://index.commoncrawl.org/collinfo.json'
DATA = 'https://data.commoncrawl.org/'
MAX_MANIFEST = 4 * 1024 * 1024
MAX_SAMPLE = 2 * 1024 * 1024
MAX_EXPANDED = 16 * 1024 * 1024


def read_prefix(url, limit, *, opener=None):
    request = Request(url, headers={'Range': 'bytes=0-' + str(limit-1),
                                    'User-Agent': 'MobsterVideoBot/1.0',
                                    'Accept-Encoding': 'identity'})
    with (opener or _client()).open(request, timeout=8) as response:
        return response.read(limit)


def choose_wat_paths(*, reader=read_prefix, now=None, samples=1):
    if type(samples) is not int or not 1 <= samples <= 8:
        raise ValueError('invalid WAT sample budget')
    catalogue = json.loads(reader(CATALOGUE, 512 * 1024))
    if not isinstance(catalogue, list):
        raise ValueError('invalid crawl catalogue')
    releases = sorted({x['id'] for x in catalogue if isinstance(x, dict)
                       and isinstance(x.get('id'), str)
                       and re.fullmatch(r'CC-MAIN-20\d{2}-\d{2}', x['id'])}, reverse=True)
    if not releases:
        return ()
    release = releases[0]
    raw = reader(DATA + 'crawl-data/' + release + '/wat.paths.gz', MAX_MANIFEST)
    paths = []
    pattern = re.compile(r'crawl-data/' + release + r'/segments/[0-9.]+/wat/[A-Za-z0-9.-]+\.wat\.gz')
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
        total = 0
        while total < MAX_EXPANDED:
            try:
                line = stream.readline(1024)
            except EOFError:
                break
            if not line:
                break
            total += len(line)
            value = line.decode('ascii', errors='ignore').strip()
            if pattern.fullmatch(value):
                paths.append(value)
    paths = list(dict.fromkeys(paths))
    if not paths:
        return ()
    clock = now or datetime.now(timezone.utc)
    window = int(clock.timestamp()) // 21600
    offset = int.from_bytes(sha256(str(window).encode()).digest()[:8], 'big') % len(paths)
    # Spread reads across the manifest rather than repeatedly sampling its
    # neighbouring files. Distinct offsets even for a short manifest.
    count = min(samples, len(paths))
    return tuple(paths[(offset + i * len(paths) // count) % len(paths)]
                 for i in range(count))


def choose_wat(*, reader=read_prefix, now=None):
    paths = choose_wat_paths(reader=reader, now=now)
    return paths[0] if paths else None


def metadata_video_hint(page, html):
    """Snapshot head tags nominate a crawl seed, never a verified video."""
    if not target(page, metadata_evidence=True):
        return False
    head = html.get('Head')
    metas = head.get('Metas') if isinstance(head, dict) else None
    if not isinstance(metas, list) or len(metas) > 256:
        return False
    tags = {}
    for meta in metas:
        if not isinstance(meta, dict):
            continue
        name = meta.get('property') or meta.get('name')
        value = meta.get('content')
        if not isinstance(name, str) or not isinstance(value, str):
            continue
        key = name.strip().lower()
        if key in ('robots', 'mobsterbot', 'mobstervideobot') and re.search(
                r'\b(noindex|none|nofollow|noarchive|nosnippet|noimageindex)\b', value.lower()):
            return False
        tags.setdefault(key, set()).add(value.strip())
    kinds = tags.get('og:type', set())
    if len(kinds) != 1 or next(iter(kinds)).lower() not in (
            'video', 'video.movie', 'video.episode', 'video.tv_show', 'video.other'):
        return False
    # Require corroborating video and thumbnail metadata, but do not
    # resolve or fetch the advertised media or image URLs.
    players = tags.get('og:video', set()) | tags.get('og:video:url', set()) | tags.get('og:video:secure_url', set())
    images = tags.get('og:image', set()) | tags.get('og:image:url', set()) | tags.get('og:image:secure_url', set())
    return any(public_url(x) for x in players) and any(public_url(x) for x in images)


def remember_hint(hosts, url, strong):
    """Bound per-origin hints; archived video evidence can replace weak hints."""
    host = urlsplit(url).hostname
    if host not in hosts and len(hosts) >= 128:
        return
    bucket = hosts.setdefault(host, {})
    if url in bucket:
        bucket[url] = bucket[url] or strong
    elif len(bucket) < 4:
        bucket[url] = strong
    elif strong:
        weak = next((u for u, evidence in reversed(tuple(bucket.items())) if not evidence), None)
        if weak is not None:
            del bucket[weak]
            bucket[url] = True


def select_hints(hosts, limit):
    """Prefer evidence across origins, then fair URL-shaped fallback."""
    selected = []
    for strong in (True, False):
        groups = [tuple(u for u, evidence in bucket.items() if evidence == strong)
                  for bucket in hosts.values()]
        for offset in range(4):
            for group in groups:
                if offset < len(group):
                    selected.append((group[offset], strong))
                    if len(selected) == limit:
                        return selected
    return selected


def hint_title(url, head=None, anchor=None):
    """Return bounded public discovery text, not verified video metadata."""
    from .video_search import tokens
    if isinstance(head, dict):
        for meta in (head.get('Metas') or [])[:256] if isinstance(head.get('Metas'), list) else ():
            if isinstance(meta, dict) and str(meta.get('property') or meta.get('name')).lower() == 'og:title':
                value = meta.get('content')
                if isinstance(value, str) and tokens(value[:300]):
                    return value[:300]
        value = head.get('Title')
        if isinstance(value, str) and tokens(value[:300]):
            return value[:300]
    if isinstance(anchor, str) and tokens(anchor[:300]):
        return anchor[:300]
    # No host, query-string or user identifiers: only the observed public
    # path's slug may provide a weak routing hint.
    return re.sub(r'[/_.~-]+', ' ', urlsplit(url).path)[:300]


def extract_hints(raw, *, limit=32, titles=None):
    """Preserve archived video evidence separately from weak URL-shape hints."""
    if type(limit) is not int or not 1 <= limit <= 128:
        raise ValueError('invalid candidate budget')
    hosts = {}
    consumed = 0
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
        while consumed < MAX_EXPANDED:
            try:
                line = stream.readline(min(1024 * 1024, MAX_EXPANDED-consumed))
            except EOFError:
                break
            if not line:
                break
            consumed += len(line)
            if not line.startswith(b'{') or not line.endswith(b'\n'):
                continue
            try:
                envelope = json.loads(line)['Envelope']
                header = envelope['WARC-Header-Metadata']
                if header.get('WARC-Type') != 'response':
                    continue
                page = header['WARC-Target-URI']
                html = envelope['Payload-Metadata']['HTTP-Response-Metadata']['HTML-Metadata']
                if not isinstance(page, str) or not isinstance(html, dict):
                    continue
                # An explicit non-video page type is contrary evidence for
                # a self-URL hint, even when its path contains /videos/.
                # Ordinary outbound links remain discovery hints.
                head = html.get('Head')
                metas = head.get('Metas', []) if isinstance(head, dict) else []
                kinds = set()
                directives = set()
                if isinstance(metas, list):
                    for meta in metas[:256]:
                        if not isinstance(meta, dict):
                            continue
                        key = meta.get('property') or meta.get('name')
                        value = meta.get('content')
                        if not isinstance(key, str) or not isinstance(value, str):
                            continue
                        if key.lower() == 'og:type':
                            kinds.add(value.strip().lower())
                        if key.lower() in ('robots', 'mobsterbot', 'mobstervideobot'):
                            directives.update(re.findall(r'[a-z]+', value.lower()))
                opted_out = bool(directives & {'noindex','none','noarchive','nosnippet','noimageindex','nofollow'})
                strong = metadata_video_hint(page, html)
                canonical = canonical_youtube_watch(page) or page
                if not opted_out and (strong or (not kinds and target(canonical))):
                    remember_hint(hosts, canonical, strong)
                    if titles is not None and canonical in hosts.get(urlsplit(canonical).hostname, {}):
                        titles[canonical] = hint_title(canonical, head)
                if directives & {'nofollow','none'}:
                    continue
                links = html.get('Links', [])
                if isinstance(links, list):
                    for link in links[:100]:
                        if (isinstance(link, dict) and link.get('path') == 'A@/href'
                                and isinstance(link.get('url'), str)
                                and 'nofollow' not in str(link.get('rel', '')).lower()):
                            value = urljoin(page, link['url'])
                            url = canonical_youtube_watch(value) or value
                            if url != canonical and target(url):
                                remember_hint(hosts, url, False)
                                if titles is not None and url in hosts.get(urlsplit(url).hostname, {}):
                                    titles.setdefault(url, hint_title(url, anchor=None if opted_out else link.get('text')))
            except (ValueError, TypeError, KeyError, AttributeError):
                continue
    return select_hints(hosts, limit)


def extract_urls(raw, *, limit=32):
    return tuple(url for url, _ in extract_hints(raw, limit=limit))


def snapshot_candidates(*, reader=read_prefix, now=None, samples=1, titles=None):
    """Acquire bounded seed hints across distinct WAT files, without DB writes."""
    paths = choose_wat_paths(reader=reader, now=now, samples=samples)
    hosts = {}
    failures = 0
    for path in paths:
        try:
            sample_titles = {} if titles is not None else None
            hints = extract_hints(reader(DATA + path, MAX_SAMPLE),
                                  limit=128 if samples > 1 else 32, titles=sample_titles)
        except HTTPError as exc:
            # Every sample shares the archive host. A throttle or explicit
            # Retry-After is a source-level pause, not a reason to try another file.
            if exc.code in (429, 503) or (exc.headers or {}).get('Retry-After'):
                raise
            exc.close()
            failures += 1
            continue
        except URLError as exc:
            if isinstance(exc.reason, gaierror):
                raise
            failures += 1
            continue
        except gaierror:
            raise
        except (OSError, ValueError, EOFError):
            failures += 1
            continue
        for url, strong in hints:
            remember_hint(hosts, url, strong)
            if titles is not None and url in hosts.get(urlsplit(url).hostname, {}):
                titles[url] = sample_titles.get(url) or hint_title(url)
    if paths and failures == len(paths):
        raise OSError('all WAT samples unavailable')
    selected = select_hints(hosts, 32 if samples == 1 else 128)
    logging.info('WAT samples=%d failed=%d evidence_hints=%d shape_hints=%d',
                 len(paths), failures, sum(strong for _, strong in selected),
                 sum(not strong for _, strong in selected))
    return tuple(url for url, _ in selected)


def discover_once(connect, *, reader=read_prefix, public_metadata=False):
    """Discover new origins and schedule public hints in the existing frontier."""
    from .video_demand import reserve
    from .video_frontier import enqueue, enqueue_metadata_only
    from .video_crawl_runner import nominate_open_web, open_web_target
    with connect() as db:
        if not reserve(db, Provider('open-web-wat', lambda _: (), 21600)):
            return 0
    titles = {}
    urls = snapshot_candidates(reader=reader, samples=8, titles=titles)
    # Registration is scheduling, not a license or editorial certification.
    # The existing worker rechecks robots and network policy before fetching.
    with connect() as db:
        discovered = nominate_open_web(db, urls, metadata_evidence=True)
        queued = enqueue(db, tuple(url for url in urls if open_web_target(url, metadata_evidence=True)),
                         0, metadata_evidence=True, hint_titles=titles)
        if public_metadata:
            # A WAT-discovered watch page subject to metadata-only policy is
            # ineligible for the HTML frontier. Reuse the same leased JSON
            # observer, per-host budget, explicit disables and withdrawal path.
            queued += enqueue_metadata_only(db,urls,0,hint_titles=titles)
    logging.info('Open web snapshot candidates=%d new_origins=%d queued=%d',
                 len(urls), discovered, queued)
    return queued
