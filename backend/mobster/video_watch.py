"""Bounded, origin-authorized primary watch-page revalidation."""
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
import json
import logging
import re
import time
from urllib.parse import urljoin, urlsplit

from .video_search import (public_url, watch_page, video_navigation_url, document_page,
                           duration_seconds, specific_video_metadata)
from .video_discovery_urls import canonical_youtube_watch, canonical_public_embed_watch, metadata_only_origin
from .video_sitemap_crawler import (MAX_ROBOTS, PublisherHTTPError, fetch,
                                    robots_policy, same_origin)


def target(url, *, metadata_evidence=False):
    """Never put arbitrary query strings, session paths or player URLs in the queue."""
    if (not public_url(url) or document_page(url) or video_navigation_url(url)
            or (not metadata_evidence and not watch_page(url))):
        return False
    p = urlsplit(url)
    if p.hostname in {'youtube.com', 'www.youtube.com', 'm.youtube.com', 'youtu.be'}:
        # Keep existing query-free single-video targets valid. For watch
        # query strings accept only the normalized public video identity.
        canonical = canonical_youtube_watch(url)
        return bool(canonical and (not p.query or canonical == url))
    return plain_page(url)


def plain_page(url, *, root=False):
    """Shared safe HTTPS path boundary for document and watch crawl hints."""
    if not public_url(url):
        return False
    p=urlsplit(url)
    return (not p.fragment and not p.query and (root or p.path not in ('', '/'))
            and p.netloc == p.hostname and len(p.hostname) <= 253 and len(url.encode()) <= 2048
            and (p.path in ('', '/') and root or re.fullmatch(r'/[\w./~-]+', p.path) is not None)
            and not set(p.path.split('/')) & {'.', '..'}
            and not p.path.lower().endswith(('.mp4', '.webm', '.m3u8', '.mpd', '.pdf', '.jpg', '.jpeg', '.png', '.gif', '.webp', '.svg', '.zip', '.exe', '.apk', '.mp3', '.mov', '.mkv', '.ogg', '.wav', '.aac', '.m4a', '.flac', '.avi', '.xml', '.json')))


def landing_target(url):
    """A nominated document/directory is discovery-only, never a watch record."""
    if not plain_page(url,root=True) or target(url,metadata_evidence=True):
        return False
    return bool(document_page(url) or video_navigation_url(url) or urlsplit(url).path in ('','/'))


def schema_types(value):
    values = value if isinstance(value, list) else [value]
    result = set()
    for item in values:
        if not isinstance(item, str):
            continue
        for prefix in ('https://schema.org/', 'http://schema.org/', 'schema:'):
            if item.startswith(prefix):
                item = item[len(prefix):]
                break
        result.add(item)
    return result


def video_thumbnail(value, title, url):
    items = value if isinstance(value, list) else [value]
    for item in items[:32]:
        if isinstance(item, dict):
            if 'ImageObject' not in schema_types(item.get('@type')):
                continue
            item = item.get('contentUrl') or item.get('url')
        thumb = public_url(item)
        if thumb and not urlsplit(thumb).query and specific_video_metadata(title, url, thumb):
            return thumb
    return None


@dataclass(frozen=True)
class Observation:
    title: str
    thumbnail: str
    duration: int | None
    rating: str | None
    links: tuple
    published: datetime | None
    open_license: str | None = None
    # Public cross-origin watch links are discovery hints only.
    external_links: tuple = ()
    metadata_endpoint: str | None = None
    description: str | None = None


class WatchPage(HTMLParser):
    def __init__(self, url):
        super().__init__()
        self.url = url
        self.videos = []
        self.canonical = []
        self.links = {}
        self.external_links = {}
        self.declared_links = {}
        self.anchor = None
        self.jsonld = False
        self.denied = False
        self.hard_denied = False
        self.opted_out = False
        self.access_restricted = False
        self.primary = False
        self.og_types = set()
        self.webpages = []
        self.graph = {}

    def note_public_embed(self, raw, title=''):
        # Explicit player declarations are nomination evidence only. Never
        # put the original iframe/player URL on the network frontier.
        if not isinstance(raw, str) or len(raw) > 2048 or len(self.declared_links) >= 8:
            return
        try:
            watch = canonical_public_embed_watch(urljoin(self.url, raw))
        except ValueError:
            return
        if watch and watch != self.url and target(watch):
            self.declared_links.setdefault(watch, title[:300] if isinstance(title, str) else '')

    def handle_starttag(self, name, attrs):
        a = dict(attrs)
        rel = (a.get('rel') or '').lower().split()
        if name == 'link' and 'canonical' in rel:
            href = a.get('href')
            self.canonical.append(urljoin(self.url, href) if href else None)
        if name == 'meta':
            key = (a.get('name') or a.get('property') or '').lower()
            value = (a.get('content') or '').lower()
            if key in ('og:title', 'og:image', 'og:image:secure_url', 'og:video',
                       'og:video:url', 'og:video:secure_url', 'og:url', 'video:duration',
                       'og:description'):
                self.graph.setdefault(key, set()).add(a.get('content') or '')
            if key in ('robots', 'mobsterbot', 'mobstervideobot') and re.search(
                    r'\b(noindex|none|nofollow|noarchive|nosnippet|noimageindex)\b', value):
                self.denied = True
                self.hard_denied = True
                self.opted_out = True
            if key == 'og:type':
                self.og_types.add(value)
                if value in ('video', 'video.movie', 'video.episode', 'video.tv_show', 'video.other'):
                    self.primary = True
                else:
                    self.denied = True
                    # A generic site type is not affirmative article evidence;
                    # only an explicit schema mainEntity may disambiguate it.
                    if value not in ('','website'):
                        self.hard_denied = True
        if name == 'a':
            self.anchor = None
            link = urljoin(self.url, a.get('href') or '')
            # Use the same narrow canonical public video identity as the
            # discovery adapters, stripping only recognized tracking fields.
            link = canonical_youtube_watch(link) or link
            if 'nofollow' not in rel and link != self.url and target(link):
                if same_origin(link, self.url):
                    if len(self.links) < 8:
                        self.links.setdefault(link, (a.get('title') or '')[:300])
                        self.anchor = link
                elif len(self.external_links) < 8 or link in self.external_links:
                    self.external_links.setdefault(link, (a.get('title') or '')[:300])
                    self.anchor = link
        if name == 'iframe' and 'nofollow' not in rel:
            embedded = a.get('src')
            if not embedded or embedded == 'about:blank':
                embedded = a.get('data-src')
            self.note_public_embed(embedded, a.get('title') or '')
        if name == 'script':
            self.jsonld = (a.get('type') or '').lower() == 'application/ld+json'

    def handle_endtag(self, name):
        if name == 'a':
            self.anchor = None
        if name == 'script':
            self.jsonld = False

    def handle_data(self, data):
        if not self.jsonld:
            if self.anchor and data.strip():
                bucket = self.links if self.anchor in self.links else self.external_links
                bucket[self.anchor] = (
                    bucket[self.anchor] + ' ' + data.strip())[:300]
            return
        try:
            todo = [json.loads(data)]
        except ValueError:
            # A broken, unrelated script must not discard valid page metadata.
            # Still refuse alternative admission when JSON-LD is malformed.
            self.denied = True
            self.hard_denied = True
            return
        while todo:
            node = todo.pop()
            if isinstance(node, list):
                todo.extend(node)
            elif isinstance(node, dict):
                kinds = schema_types(node.get('@type'))
                if 'VideoObject' in kinds:
                    self.videos.append(node)
                    self.note_public_embed(node.get('embedUrl'), node.get('name'))
                    # Only explicitly declared page URLs, never player,
                    # stream, iframe, image or executable URLs. These are
                    # nominations and must be verified by the child job.
                    page_ref = node.get('mainEntityOfPage')
                    if isinstance(page_ref,dict):
                        page_ref = page_ref.get('url') or page_ref.get('@id')
                    for ref in (node.get('url'), page_ref):
                        if len(self.declared_links)>=8:
                            break
                        if not isinstance(ref,str) or len(ref)>2048:
                            continue
                        try:
                            link=urljoin(self.url,ref)
                            link=canonical_youtube_watch(link) or link
                            if link != self.url and target(link,metadata_evidence=True):
                                name=node.get('name')
                                self.declared_links.setdefault(link,name[:300] if isinstance(name,str) else '')
                        except ValueError:
                            continue
                if kinds.intersection({'WebPage','ItemPage'}):
                    self.webpages.append(node)
                    if node.get('isAccessibleForFree') in (False,'false') or any(k in node for k in
                        ('requiresSubscription','regionsAllowed','ineligibleRegion','expires')):
                        self.access_restricted = True
                if any(word in kind for kind in kinds for word in ('Article', 'Blog', 'Posting', 'Review')):
                    self.denied = True
                    self.hard_denied = True
                todo.extend(node.values())

    def page_identity(self):
        """Require exact publisher identity and reject conflicting declarations."""
        declared = self.graph.get('og:url')
        if ((declared and declared != {self.url})
                or (self.canonical and set(self.canonical) != {self.url})):
            return False, False
        return True, bool(self.canonical or declared)

    def primary_schema(self, video):
        """Recognize explicit schema main-entity binding, not arbitrary embeds."""
        def matches_page(reference):
            def page_id(value):
                return isinstance(value,str) and (value == self.url or value.startswith(self.url+'#'))
            if isinstance(reference,str):
                return page_id(reference)
            if isinstance(reference,dict):
                declared = reference.get('url')
                identifier = reference.get('@id')
                if 'url' in reference and declared != self.url:
                    return False
                if '@id' in reference and not (page_id(identifier) or
                        declared == self.url and isinstance(identifier,str) and identifier.startswith('#')):
                    return False
                return declared == self.url or page_id(identifier)
            return False
        if matches_page(video.get('mainEntityOfPage')):
            return True
        for page in self.webpages:
            if not matches_page(page):
                continue
            entity = page.get('mainEntity')
            if entity is video:
                return True
            ref = entity.get('@id') if isinstance(entity,dict) else entity
            vid = video.get('@id')
            # A graph-local identity may be referenced from a separate node.
            # No URL or identifier from the graph is ever fetched.
            if (isinstance(ref,str) and isinstance(vid,str) and ref == vid and
                    (vid == self.url or vid.startswith(self.url+'#') or vid.startswith('#'))):
                return True
        return False

    def observation(self, *, public_metadata=False):
        if len(self.videos) != 1 or self.opted_out or self.access_restricted:
            return None
        video = self.videos[0]
        if public_metadata:
            consistent, anchored = self.page_identity()
            explicit_primary = self.primary_schema(video)
            if (self.hard_denied or len(self.og_types)>1 or not consistent
                    or not (explicit_primary or self.primary and anchored)):
                return None
        elif self.denied or not self.primary or self.canonical != [self.url]:
            return None
        title = video.get('name')
        thumb = video_thumbnail(video.get('thumbnailUrl'), title, self.url)
        seconds = duration_seconds(video.get('duration'))
        player = public_url(video.get('embedUrl')) or public_url(video.get('contentUrl'))
        if (video.get('url', self.url) != self.url or not player or player == self.url
                or (video.get('isAccessibleForFree') is not True
                    and not (public_metadata and 'isAccessibleForFree' not in video))
                or any(k in video for k in ('expires', 'regionsAllowed', 'ineligibleRegion',
                                            'requiresSubscription', 'hasPart', 'potentialAction'))
                or not thumb
                or not isinstance(title, str) or len(title) > 300
                or (not seconds and not public_metadata)
                or not specific_video_metadata(title, self.url, thumb)):
            return None
        rating = video.get('contentRating')
        if video.get('isFamilyFriendly') is not True or rating not in ('TV-G', 'TV-Y', 'G'):
            rating = None
        published = None
        try:
            date = datetime.fromisoformat(video.get('uploadDate', ''))
            if date.tzinfo is not None and date <= datetime.now(timezone.utc):
                published = date
        except (TypeError, ValueError):
            pass
        # Accept only explicit machine-readable reuse licenses on the video
        # itself, not a page-level copyright claim or inferred permission.
        license_url = video.get('license')
        open_license = license_url if isinstance(license_url, str) and re.fullmatch(
            r'https://creativecommons\.org/(?:licenses/(?:by|by-sa)/(?:3\.0|4\.0)|publicdomain/(?:zero|mark)/1\.0)/?',
            license_url) else None
        from .crawled_video_snapshot import normalized_description
        description = normalized_description(video.get('description'))
        if public_metadata:
            # It is public metadata, not a reuse license or editorial approval.
            return Observation(title.strip(), thumb, seconds or None, None,
                tuple(self.links), published, external_links=tuple(self.external_links.items()),
                metadata_endpoint=self.url,description=description)
        return Observation(title.strip(), thumb, seconds, rating, tuple(self.links), published,
                           open_license, tuple(self.external_links.items()), description=description)


    def graph_observation(self):
        """Publisher-declared single video, without guessing missing duration.

        Used only in the metadata-only public lane. No player fetch or reuse
        permission. An article, conflicting URL, multi-video or explicitly
        restricted page is not admitted by this fallback.
        """
        consistent, anchored = self.page_identity()
        if (self.denied or self.access_restricted or not self.primary or self.videos
                or not consistent or not anchored):
            return None
        def single(*keys):
            values = set().union(*(self.graph.get(k, ()) for k in keys))
            return next(iter(values)) if len(values) == 1 else None
        declared = self.graph.get('og:url')
        if declared and declared != {self.url}:
            return None
        title = single('og:title')
        thumb = video_thumbnail(single('og:image', 'og:image:secure_url'), title, self.url)
        player = public_url(single('og:video', 'og:video:url', 'og:video:secure_url'))
        if not player or player == self.url or not thumb or not isinstance(title, str) or len(title)>300:
            return None
        seconds = duration_seconds(single('video:duration')) or None
        from .crawled_video_snapshot import normalized_description
        return Observation(title.strip(), thumb, seconds, None, tuple(self.links), None,
                           external_links=tuple(self.external_links.items()), metadata_endpoint=self.url,
                           description=normalized_description(single('og:description')))


class InconclusiveWatch(ValueError):
    """Keep public link candidates separate from verified video evidence."""
    def __init__(self, page, delay, *, include_declared=False):
        self.delay = delay
        super().__init__('watch evidence inconclusive')
        self.metadata_links = set(page.declared_links) if include_declared else set()
        self.links = dict((*page.links.items(), *page.external_links.items()))
        if include_declared:
            self.links.update(page.declared_links)


class DiscoveryLanding(InconclusiveWatch):
    """A non-video landing page is exhausted after extracting one-hop hints."""
    def __init__(self,page,delay):
        super().__init__(page,delay,include_declared=True)


class PermanentWatchMove(InconclusiveWatch):
    """Only a nomination; never fetch or serve the redirect target here."""
    def __init__(self, destination, delay):
        ValueError.__init__(self,'publisher watch URL moved')
        self.delay = delay
        self.links = {destination: ''}
        self.metadata_links = {destination}


def observe(url, origin, fetcher=fetch, sleep=time.sleep, *, public_metadata=False):
    # Queued jobs may originate from independent primary-video metadata.
    # The caller already selected the candidate; live evidence is still required.
    is_landing = public_metadata and landing_target(url)
    if metadata_only_origin(url):
        raise ValueError('publisher requires metadata-only observation')
    if (not target(url,metadata_evidence=True) and not is_landing) or not same_origin(url,origin):
        raise ValueError('outside publisher')
    if is_landing:
        from .video_crawl_runner import open_web_target
        if not open_web_target(url,discovery_landing=True):
            raise ValueError('outside publisher policy')
    policy = robots_policy(fetcher(origin + '/robots.txt', origin, MAX_ROBOTS))
    allowed, _, delay = policy
    if not allowed(url):
        logging.info('Watch host=%s result=robots_denied', urlsplit(origin).hostname)
        return None, delay
    sleep(delay)
    try:
        raw = fetcher(url, origin, 768 * 1024, accept='text/html', watch=True)
    except PublisherHTTPError as error:
        logging.info("Watch host=%s HTTP=%s", urlsplit(origin).hostname, error.status)
        if error.status in (301,308) and error.location and public_metadata:
            try:
                destination = urljoin(url,error.location)
            except ValueError:
                return None, delay
            # Permanent publisher redirects are new crawl nominations only.
            # Do not follow temporary/session redirects or admit the old URL.
            # The destination is independently leased and robots checked.
            from .video_crawl_runner import open_web_target
            if (destination != url and open_web_target(destination,metadata_evidence=True)
                    and (not same_origin(destination,origin) or allowed(destination))):
                raise PermanentWatchMove(destination,delay) from None
        if error.status in (401, 403, 404, 410, 451) or error.has_redirect:
            return None, delay
        raise
    # An empty response from the watch transport indicates an explicit
    # retention/access restriction or a non-HTML response.
    if not raw:
        logging.info("Watch host=%s result=transport_exclusion", urlsplit(origin).hostname)
        return None, delay
    page = WatchPage(url)
    page.feed(raw.decode('utf-8'))
    page.close()
    if page.opted_out or page.access_restricted:
        return None, delay
    if any(v.get('isAccessibleForFree') in (False,'false') or
           any(k in v for k in ('expires', 'regionsAllowed', 'ineligibleRegion',
                                'requiresSubscription')) for v in page.videos):
        return None, delay
    if is_landing:
        # Even valid embedded/single-video metadata on a document is never
        # served here. Only independently rechecked child watch pages qualify.
        logging.info('Discovery landing host=%s links=%d declared=%d',
                     urlsplit(origin).hostname,len(page.links)+len(page.external_links),
                     len(page.declared_links))
        raise DiscoveryLanding(page,delay)
    observation = page.observation()
    if observation is None and public_metadata:
        observation = page.observation(public_metadata=True) or page.graph_observation()
        # Only a genuinely inconclusive, non-conflicting public HTML page
        # can fall back to the registered same-origin publisher endpoint.
        # Explicit denial/withdrawal above can never reach this branch.
        if (observation is None and not page.hard_denied and not page.videos and len(page.og_types)<=1
                and page.canonical in ([], [url]) and delay <= 10
                and page.graph.get('og:url', {url}) == {url}
                and len(set().union(*(page.graph.get(k, ()) for k in
                    ('og:video','og:video:url','og:video:secure_url')))) <= 1):
            from .video_provider_admission import (publisher_video_registry,
                video_endpoint, verify_video_response)
            try:
                endpoint = video_endpoint(url, publisher_video_registry())
                if endpoint:
                    record = verify_video_response(url, endpoint, fetcher=fetcher,
                                                   sleeper=sleep, policy=policy)
                    if record:
                        observation = Observation(record[4], record[5], record[6],
                                                  None, (), None, metadata_endpoint=endpoint,
                                                  description=record[10] if len(record)>10 else None)
                        logging.info('Watch host=%s result=publisher_json', urlsplit(origin).hostname)
            except Exception as error:
                logging.info('Watch host=%s publisher_json=%s',
                             urlsplit(origin).hostname, type(error).__name__)
    if observation is None:
        # A different schema, generic OG type or missing metadata does not
        # establish withdrawal. Retry without refreshing the old timestamp.
        logging.info('Watch host=%s primary=%s videos=%d canonical=%s links=%d',
                     urlsplit(origin).hostname, page.primary, len(page.videos),
                     page.canonical == [url], len(page.links)+len(page.external_links))
        raise InconclusiveWatch(page, delay, include_declared=public_metadata)
    return observation, delay
