"""Bounded automatic PeerTube metadata admission, never a playback grant.

Sepia hits are hints. Independently query the original public PeerTube API
using the existing DNS-pinned, robots-aware transport. No arbitrary stream
URL, credentials, HTML execution, or per-publisher editorial trust.
"""
import json
import re
import time
import threading
import uuid
from datetime import datetime, timezone
from urllib.parse import urlsplit

from .video_provider_discovery import normalize_video
from .video_search import duration_seconds, episode, identity, public_url, row, specific_video_metadata
from .video_sitemap_crawler import MAX_ROBOTS, fetch, robots_policy

REVIEW_SOURCE = 'peertube-public-api-v1'
WEB_REVIEW_SOURCE = 'web-strict-rating-v1'
STRICT_SEARCH_PROVIDERS = frozenset({'google', 'brave'})
GENERAL_RATINGS = frozenset({'G', 'TV-G', 'TV-Y'})


def verify_peer(hit, *, fetcher=fetch, sleeper=time.sleep):
    try:
        uid = str(uuid.UUID(hit['provider_video_uuid']))
        url = public_url(hit['url'])
        if not url or uid != hit['provider_video_uuid']:
            return None
        p = urlsplit(url)
        if p.query or p.netloc != p.hostname or not (
                p.path == '/videos/watch/' + uid or
                re.fullmatch(r'/w/[A-Za-z0-9_-]{8,64}', p.path)):
            return None
        origin = 'https://' + p.hostname
        endpoint = origin + '/api/v1/videos/' + uid
        allowed, _, delay = robots_policy(fetcher(origin + '/robots.txt', origin, MAX_ROBOTS))
        if not allowed(url) or not allowed(endpoint):
            return None
        sleeper(delay)
        raw = fetcher(endpoint, origin, 512 * 1024, accept='application/json', metadata=True)
        if not raw:
            return None
        data = json.loads(raw)
        if not isinstance(data, dict) or data.get('uuid') != uid or data.get('isLocal') is not True:
            return None
        video = normalize_video(data, 'home')
        if not video or identity(video['sourcePage']) != identity(url):
            return None
        state = data.get('state')
        if not isinstance(state, dict) or type(state.get('id')) is not int or state['id'] != 1:
            return None
        if data.get('isFamilyFriendly') is False:
            return None
        thumb = data.get('thumbnailPath')
        if not isinstance(thumb, str) or thumb.startswith('//') or not re.fullmatch(r'/[A-Za-z0-9_./~-]+', thumb) or set(thumb.split('/')) & {'.', '..'}:
            return None
        thumbnail = public_url(origin + thumb)
        seconds = duration_seconds(data.get('duration'))
        candidate = row(video['title'], url, thumbnail=thumbnail, duration=seconds,
                        published=data.get('publishedAt'), creator=video.get('creator'), provider='PeerTube')
        if not candidate or not thumbnail or not seconds or not specific_video_metadata(candidate['title'], url, thumbnail):
            return None
        # Preserve independently returned publisher data, not the search hint.
        date = None
        try:
            date = datetime.fromisoformat((candidate['published_at'] or '').replace('Z', '+00:00'))
            if date.tzinfo is None or date > datetime.now(timezone.utc):
                date = None
        except ValueError:
            pass
        return (identity(url), url, endpoint, p.hostname, candidate['title'], thumbnail,
                seconds, date, *(episode(candidate['title']) or (None, None)))
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def persist_peer(db, record):
    """Short-lived provider-screened admission; preserve operator decisions.

    Non-NSFW plus public/open-license/published checks are provider evidence,
    not a human content review. Never modify an existing unrelated decision.
    """
    return _persist_screened(db, record, REVIEW_SOURCE)


def _persist_screened(db, record, source):
    if source not in (REVIEW_SOURCE, WEB_REVIEW_SOURCE):
        raise ValueError('unsupported evidence source')
    key, url, endpoint, domain, title, thumb, seconds, date, season, number = record
    with db.transaction(), db.cursor() as cur:
        cur.execute("""SELECT 1 FROM mobster_video_crawl_source
            WHERE origin=%s AND NOT enabled""", ('https://' + domain,))
        if cur.fetchone():
            return False
        cur.execute("""INSERT INTO mobster_video_search_document AS d
            (canonical_key,watch_url,publisher_sitemap,domain,title,thumbnail_url,duration_seconds,
             published_at,season_number,episode_number,observed_at,admission_kind)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,clock_timestamp(),'primary_watch')
            ON CONFLICT(canonical_key) DO UPDATE SET
                watch_url=excluded.watch_url,publisher_sitemap=excluded.publisher_sitemap,
                title=excluded.title,thumbnail_url=excluded.thumbnail_url,
                duration_seconds=excluded.duration_seconds,published_at=excluded.published_at,
                season_number=excluded.season_number,episode_number=excluded.episode_number,
                observed_at=excluded.observed_at,admission_kind='primary_watch',video_description=NULL
            WHERE d.domain=excluded.domain AND d.observed_at<=excluded.observed_at
                AND NOT EXISTS (SELECT 1 FROM mobster_video_search_safety_review r
                    WHERE r.canonical_key=d.canonical_key
                    AND (r.review_source<>%s OR r.classification<>'general'))
            RETURNING observed_at""", (*record, source))
        observed = cur.fetchone()
        if not observed:
            return False
        cur.execute("""INSERT INTO mobster_video_search_safety_review AS r
            (canonical_key,reviewed_observed_at,reviewed_watch_url,reviewed_title,
             reviewed_thumbnail_url,classification,review_source,reviewed_at,expires_at)
            VALUES (%s,%s,%s,%s,%s,'general',%s,now(),now()+interval '24 hours')
            ON CONFLICT(canonical_key) DO UPDATE SET
                reviewed_observed_at=excluded.reviewed_observed_at,
                reviewed_watch_url=excluded.reviewed_watch_url,reviewed_title=excluded.reviewed_title,
                reviewed_thumbnail_url=excluded.reviewed_thumbnail_url,
                reviewed_at=excluded.reviewed_at,expires_at=excluded.expires_at
            WHERE r.review_source=%s AND r.classification='general'
                AND r.rating_origin IS NULL AND r.reviewed_observed_at<=excluded.reviewed_observed_at
            RETURNING canonical_key""",
            (key, observed[0], url, title, thumb, source, source))
        if not cur.fetchone():
            raise ValueError('concurrent or existing review takes precedence')
    return True


def verify_archive(hit, *, fetcher=fetch, sleeper=time.sleep):
    """Verify public movie metadata using Archive's documented item API.

    An uploader-declared license is metadata evidence, not proof of rights
    or a content safety review. Never resolve media file URLs.
    """
    origin = 'https://archive.org'
    url = hit.get('url')
    if not isinstance(url, str):
        return None
    match = re.fullmatch(r'https://archive\.org/details/([A-Za-z0-9_.-]{1,180})', url)
    if not match or match[1] in ('.', '..'):
        return None
    identifier = match[1]
    endpoint = origin + '/metadata/' + identifier
    allowed, _, delay = robots_policy(fetcher(origin + '/robots.txt', origin, MAX_ROBOTS))
    if not allowed(url) or not allowed(endpoint):
        return None
    sleeper(delay)
    raw = fetcher(endpoint, origin, 1024 * 1024, accept='application/json', metadata=True)
    if not raw:
        return None
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get('metadata'), dict):
        return None
    meta = data['metadata']
    if meta.get('identifier') != identifier or meta.get('mediatype') != 'movies':
        return None
    for obj in (meta, data):
        for field in ('access-restricted-item', 'is_dark', 'dark', 'private'):
            if obj.get(field) not in (None, False, 0, 'false', '0'):
                return None
    # Public item metadata and source-page links do not confer a media
    # reuse license. Do not require a Creative Commons grant merely to list
    # an independently verified public movie in the metadata index.
    files = data.get('files')
    if not isinstance(files, list) or len(files) > 1000:
        return None
    lengths = set()
    for item in files:
        if not isinstance(item, dict) or item.get('private') not in (None, False, 0, 'false', '0'):
            continue
        name = item.get('name')
        if not isinstance(name, str) or not name.lower().endswith(('.mp4', '.webm', '.ogv', '.mov', '.mkv')):
            continue
        seconds = duration_seconds(item.get('length'))
        if not seconds and isinstance(item.get('length'), str) and re.fullmatch(r'[0-9]{1,6}\.\d{1,6}', item['length']):
            seconds = duration_seconds(int(float(item['length'])))
        if seconds:
            lengths.add(seconds)
    if not lengths or max(lengths)-min(lengths) > 2:
        return None
    thumbnail = origin + '/services/img/' + identifier
    candidate = row(meta.get('title'), url, thumbnail=thumbnail,
                    duration=max(lengths), provider='Internet Archive')
    if not candidate or not specific_video_metadata(candidate['title'], url, thumbnail):
        return None
    from .crawled_video_snapshot import normalized_description
    description=normalized_description(meta.get('description'))
    return (identity(url), url, endpoint, 'archive.org', candidate['title'],
            thumbnail, max(lengths), None, *(episode(candidate['title']) or (None, None)),
            description)


def verify_public_watch(hit, *, observer=None):
    """Independently inspect a public watch page with explicit reuse evidence.

    An unknown origin cannot grant itself trusted editorial review. This
    returns indexable metadata only, not a public general-audience result.
    """
    record, _ = inspect_public_watch(hit, observer=observer)
    return record


def inspect_public_watch(hit, *, observer=None, public_metadata=False):
    """Verify publisher evidence; a public listing is not a reuse grant.

    Keep the historical explicit-license requirement for the strict lane.
    Only server-produced search hints may nominate opaque paths; the original
    public page must still independently prove primary-video evidence.
    """
    from .video_watch import observe, target
    from .video_discovery_providers import crawlable_hint
    url = hit.get('url')
    if not isinstance(url, str) or not target(url, metadata_evidence=crawlable_hint(hit)):
        return None, None
    p = urlsplit(url)
    origin = 'https://' + p.hostname
    observation, _ = (observer or observe)(url, origin)
    if observation is None or (not public_metadata and not observation.open_license):
        return None, None
    record = (identity(url), url, url, p.hostname, observation.title,
              observation.thumbnail, observation.duration, observation.published,
              *(episode(observation.title) or (None, None)))
    return record, observation.rating


def eligible_web_screening(provider, rating):
    """Two separate screening signals; not independent human review.

    Provider name is set by the server adapter, never by the candidate page.
    Tavily and unknown providers do not supply a strict SafeSearch signal.
    """
    return provider in STRICT_SEARCH_PROVIDERS and rating in GENERAL_RATINGS


def persist_screened_watch(db, record, *, provider, rating):
    if not eligible_web_screening(provider, rating):
        return False
    return _persist_screened(db, record, WEB_REVIEW_SOURCE)


def persist_public_watch(db, record):
    """Index an independently observed public video without inventing a review.

    Never replace an existing reviewed item, including a blocked decision.
    Never add or modify publisher crawler grants. An eleventh field may be
    the independently observed, bounded publisher video description.
    """
    from .crawled_video_snapshot import normalized_description
    if len(record) not in (10,11):
        raise ValueError('invalid public video record')
    values = (*record[:10], normalized_description(record[10]) if len(record)==11 else None)
    with db.transaction(), db.cursor() as cur:
        cur.execute("""SELECT 1 FROM mobster_video_crawl_source
            WHERE origin=%s AND NOT enabled""", ('https://' + record[3],))
        if cur.fetchone():
            return False
        cur.execute("""INSERT INTO mobster_video_search_document AS d
            (canonical_key,watch_url,publisher_sitemap,domain,title,thumbnail_url,
             duration_seconds,published_at,season_number,episode_number,
             video_description,observed_at,admission_kind)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,clock_timestamp(),'primary_watch')
            ON CONFLICT(canonical_key) DO UPDATE SET
                watch_url=excluded.watch_url,publisher_sitemap=excluded.publisher_sitemap,
                title=excluded.title,thumbnail_url=excluded.thumbnail_url,
                duration_seconds=excluded.duration_seconds,published_at=excluded.published_at,
                season_number=excluded.season_number,episode_number=excluded.episode_number,
                observed_at=excluded.observed_at,admission_kind=excluded.admission_kind,
                video_description=excluded.video_description
            WHERE d.domain=excluded.domain AND d.observed_at<=excluded.observed_at
              AND NOT EXISTS (SELECT 1 FROM mobster_video_search_safety_review r
                              WHERE r.canonical_key=d.canonical_key)
            RETURNING canonical_key""", values)
        return cur.fetchone() is not None


def peer_refresh_hint(url, endpoint):
    """Reconstruct only a previously verified local API identity."""
    if not public_url(url) or not public_url(endpoint):
        return None
    p, api = urlsplit(url), urlsplit(endpoint)
    if (p.netloc != p.hostname or api.netloc != p.netloc
            or p.query or api.query or p.fragment or api.fragment):
        return None
    prefix = '/api/v1/videos/'
    if not api.path.startswith(prefix):
        return None
    uid = api.path[len(prefix):]
    try:
        if str(uuid.UUID(uid)) != uid:
            return None
    except (ValueError, TypeError, AttributeError):
        return None
    if not (p.path == '/videos/watch/' + uid or re.fullmatch(r'/w/[A-Za-z0-9_-]{8,64}', p.path)):
        return None
    return {'url': url, 'provider_video_uuid': uid}


def refresh_peer_once(connect, *, verifier=verify_peer):
    """Bounded cross-instance renewal; failures never extend old admission.

    Use the existing provider budget for a shared global and per-item cooldown.
    No raw queries or new source grants; no network while holding a DB lock.
    """
    from hashlib import sha256
    with connect() as db, db.cursor() as cur:
        cur.execute("""SELECT d.canonical_key,d.watch_url,d.publisher_sitemap,d.observed_at
            FROM mobster_video_search_document d
            JOIN mobster_video_search_safety_review r USING(canonical_key)
            LEFT JOIN mobster_video_crawl_source s ON s.origin='https://'||d.domain
            LEFT JOIN mobster_video_provider_budget b ON b.provider=
                'peer-renewal:'||encode(sha256(convert_to(d.canonical_key,'UTF8')),'hex')
            WHERE (b.provider IS NULL OR b.next_at<=now())
              AND r.review_source=%s AND r.classification='general'
              AND r.rating_origin IS NULL
              AND d.admission_kind='primary_watch'
              AND r.reviewed_observed_at=d.observed_at
              AND r.expires_at BETWEEN now()-interval '7 days' AND now()+interval '2 hours'
              AND (s.origin IS NULL OR s.enabled)
            ORDER BY r.expires_at,d.canonical_key LIMIT 32""", (REVIEW_SOURCE,))
        candidates = cur.fetchall()
        if not candidates:
            return False
        cur.execute("""INSERT INTO mobster_video_provider_budget AS b(provider,next_at)
            VALUES ('peer-renewal',now()+interval '60 seconds')
            ON CONFLICT(provider) DO UPDATE SET next_at=excluded.next_at
            WHERE b.next_at<=now() RETURNING provider""")
        if not cur.fetchone():
            return False
        # A bounded shortlist and per-item retry cooldown avoid one bad
        # publisher monopolizing every renewal round.
        chosen = None
        for key, url, endpoint, stamp in candidates:
            hint = peer_refresh_hint(url, endpoint)
            if hint is None:
                continue
            budget = 'peer-renewal:' + sha256(key.encode()).hexdigest()
            cur.execute("""INSERT INTO mobster_video_provider_budget AS b(provider,next_at)
                VALUES (%s,now()+interval '2 hours')
                ON CONFLICT(provider) DO UPDATE SET next_at=excluded.next_at
                WHERE b.next_at<=now() RETURNING provider""", (budget,))
            if cur.fetchone():
                chosen = (key, stamp, hint)
                break
        cur.execute("""DELETE FROM mobster_video_provider_budget
            WHERE left(provider,13)='peer-renewal:' AND next_at<now()-interval '7 days'""")
    if chosen is None:
        return False
    key, stamp, hint = chosen
    record = verifier(hint)
    if record is None or record[0] != key:
        return False
    with connect() as db, db.cursor() as cur:
        cur.execute("""SELECT 1 FROM mobster_video_search_document d
            JOIN mobster_video_search_safety_review r USING(canonical_key)
            WHERE d.canonical_key=%s AND d.observed_at=%s
              AND r.review_source=%s AND r.classification='general'
              AND r.reviewed_observed_at=d.observed_at
            FOR UPDATE OF d""", (key, stamp, REVIEW_SOURCE))
        if not cur.fetchone():
            return False
        return persist_peer(db, record)


_registry_lock = threading.Lock()
_registry_cache = (0, ())


def publisher_video_registry():
    """Reuse the published registry, not a static list of publishers.

    Cache failures briefly; independent HTML discovery must keep working.
    No URL from the registry is fetched before origin and scheme validation.
    """
    from .video_discovery_providers import _request
    global _registry_cache
    with _registry_lock:
        if time.monotonic() < _registry_cache[0]:
            return _registry_cache[1]
        try:
            registry = _request('https://oembed.com/providers.json', {})
            if not isinstance(registry, list) or len(registry) > 2000:
                raise ValueError('invalid publisher registry')
            _registry_cache = (time.monotonic() + 86400, registry)
        except Exception:
            # Do not keep stale schemes after the refresh window.
            _registry_cache = (time.monotonic() + 60, ())
        return _registry_cache[1]


def safe_video_endpoint(url, endpoint):
    if not isinstance(endpoint, str) or not public_url(endpoint):
        return False
    origin = 'https://' + urlsplit(url).hostname
    return (endpoint.startswith(origin+'/') and
            re.fullmatch(r'/[a-zA-Z0-9_./-]+', endpoint[len(origin):]) is not None
            and '..' not in endpoint and 'oembed' in endpoint.lower())


def video_endpoint(url, registry):
    """Match an official oEmbed scheme without delegating to another host."""
    from fnmatch import fnmatchcase
    from .video_watch import target
    if not target(url, metadata_evidence=True):
        return None
    for entry in registry:
        services = entry.get('endpoints') if isinstance(entry, dict) else None
        if not isinstance(services, list):
            continue
        for service in services:
            raw = service.get('url') if isinstance(service, dict) else None
            if not isinstance(raw, str):
                continue
            endpoint = raw.replace('{format}','json')
            schemes = service.get('schemes')
            if not safe_video_endpoint(url, endpoint) or not isinstance(schemes, list):
                continue
            if any(fnmatchcase(url, pattern) for pattern in schemes if isinstance(pattern,str)):
                return endpoint
    return None


class MetadataWithdrawn(ValueError):
    """Publisher explicitly denies retention or public access."""


def verify_video_response(url, endpoint, *, fetcher=fetch, sleeper=time.sleep,
                          policy=None, withdrawal_errors=False):
    """Fetch only the publisher JSON endpoint. Never render the HTML field.

    Durable refresh callers distinguish withdrawal from uncertain metadata.
    Historical callers retain their None result contract.
    """
    from urllib.parse import urlencode
    from .video_watch import target
    if not target(url, metadata_evidence=True) or not safe_video_endpoint(url, endpoint):
        return None
    origin = 'https://' + urlsplit(url).hostname
    if not url.isascii() or '&' in url:
        return None
    api = endpoint + '?' + urlencode({'url':url,'format':'json'},safe=':/?=')
    allowed, _, delay = policy if policy is not None else robots_policy(fetcher(origin+'/robots.txt',origin,MAX_ROBOTS))
    if not allowed(api) or not allowed(url):
        if withdrawal_errors:
            raise MetadataWithdrawn('robots denied metadata or watch URL')
        return None
    sleeper(delay)
    raw = fetcher(api,origin,65536,accept='application/json', metadata=True)
    if not raw:
        if withdrawal_errors:
            raise MetadataWithdrawn('publisher transport excluded metadata')
        return None
    obj = json.loads(raw)
    if not isinstance(obj, dict):
        return None
    try:
        if 'cache_age' in obj and int(obj['cache_age']) < 2592000:
            return None
    except (TypeError, ValueError, OverflowError):
        return None
    if obj.get('isAccessibleForFree') is False or any(
            k in obj for k in ('requiresSubscription','regionsAllowed','ineligibleRegion','expires')):
        if withdrawal_errors:
            raise MetadataWithdrawn('publisher restricted metadata')
        return None
    title, thumb = obj.get('title'), public_url(obj.get('thumbnail_url'))
    if (obj.get('type') != 'video' or str(obj.get('version')) != '1.0'
            or not isinstance(obj.get('html'),str) or not obj['html'].strip()
            or any(type(obj.get(k)) is not int or obj[k]<=0 for k in ('width','height'))
            or not thumb or urlsplit(thumb).query or not specific_video_metadata(title,url,thumb)
            or len(title)>300):
        return None
    from .crawled_video_snapshot import normalized_description
    return (identity(url),url,endpoint,urlsplit(url).hostname,title.strip(),thumb,
            duration_seconds(obj.get('duration')) or None,None,*(episode(title) or (None,None)),
            normalized_description(obj.get('description')))
