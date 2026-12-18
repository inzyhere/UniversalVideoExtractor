"""Public search discovery. Results are hints, never playback grants."""
from collections import Counter
from dataclasses import dataclass
from typing import Callable, Iterable
import json
import hmac
import logging
import os
import re
import threading
import unicodedata
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener

from .video_provider_discovery import NoRedirect
from .video_search import peertube_page, archive_page, tokens, _EPISODE, row
from .video_watch import landing_target, target
from .video_discovery_urls import canonical_youtube_watch

# Only submitted bounded search phrases may reach discovery providers.
# Never attach account IDs, location, authorization headers or history.
# Block explicit private markers and unrelated numeric identifiers.
_PRIVATE = re.compile(
    r'\b(?:my|mine|me|our|password|passcode|token|secret|address|email|phone|private|'
    r'login|patient|diagnosis|medical|bank|account|suicide|pregnant|hiv|cancer|porn|sex|'
    r'depression|anxiety|therapy|prescription|disease|symptoms|pregnancy|abortion|'
    r'addiction|assault|abuse|passport|ssn|otp|pin|key|wallet|near|address|family|'
    r'मेरा|मेरी|पासवर्ड|میرا|پاسورڈ)\b', re.I)
_SEASON = re.compile(r'\b(?:season|series)\s+0*\d{1,3}\b', re.I)
_WEAK = {'season', 'episode', 'movie', 'series', 'interviews', 'interview',
         'tutorial', 'tutorials', 'highlights', 'music', 'official', 'live', 'songs'}


def public_words(query):
    text = unicodedata.normalize('NFKC', query).casefold().strip()
    if len(text) > 100 or _PRIVATE.search(text):
        return None
    text = _SEASON.sub(' ', _EPISODE.sub(' ', text))
    if any(c != ' ' and unicodedata.category(c)[0] not in 'LM' for c in text):
        return None
    words = tokens(text)
    if not 1 <= len(words) <= 10:
        return None
    return words


def keyword(query):
    from wordfreq import get_frequency_dict
    words = public_words(query)
    if not words:
        return None
    choices = []
    for word in words:
        cjk = '\u3040' <= word[0] <= '\u30ff' or '\u4e00' <= word[0] <= '\u9fff'
        if not (2 if cjk else 3) <= len(word) <= 20:
            continue
        language = ('ja' if cjk else 'hi' if '\u0900' <= word[0] <= '\u097f' else
                    'ur' if '\u0600' <= word[0] <= '\u06ff' else
                    'ru' if '\u0400' <= word[0] <= '\u04ff' else 'en')
        frequency = get_frequency_dict(language, 'small').get(word)
        if frequency:
            choices.append((word in _WEAK, frequency, word))
    return min(choices)[2] if choices else None


def lookup_phrase(query):
    """Submitted search intent only; never account context or private identifiers.

    Keep complete entity names and structured season/episode identifiers.
    External providers receive this bounded phrase, not search history.
    """
    normalized = ' '.join(unicodedata.normalize('NFKC', query).casefold().split())
    if not public_words(normalized):
        return None
    return normalized


@dataclass(frozen=True)
class Provider:
    name: str
    lookup: Callable[[str], Iterable[dict]]
    interval: int
    # Generic independent web indices supply hints for any public publisher.
    web_hints: bool = False


def _client():
    return build_opener(NoRedirect())


def _request(url, headers, body=None, *, timeout=3):
    request = Request(url, headers={'Accept': 'application/json', **headers}, data=body)
    with _client().open(request, timeout=timeout) as response:
        raw = response.read(524289)
    if len(raw) > 524288:
        raise ValueError('oversized discovery response')
    return json.loads(raw)


def crawlable_hint(hit):
    """Opaque page paths may enter validation, never the serving index."""
    return hit.get('_metadata_evidence') is True or hit.get('_web_page_hint') is True


def _hints(items, field, *, structured_video=False, public_web_pages=False):
    if not isinstance(items, list) or len(items)>20:
        raise ValueError('invalid discovery response')
    for item in items:
        if not isinstance(item, dict):
            continue
        raw = item.get(field)
        url = canonical_youtube_watch(raw) or raw
        # A structured Google result can point to a publisher's real video
        # page without a conventional /watch or /video path. This remains a
        # weak discovery hint; publisher-side primary evidence is required.
        pagemap = item.get('pagemap') if structured_video else None
        objects = pagemap.get('videoobject') if isinstance(pagemap, dict) else None
        evidence = isinstance(objects, list) and any(
            isinstance(obj, dict) and isinstance(obj.get('name'), str)
            and obj['name'].strip() and any(
                isinstance(obj.get(k), str) and obj[k].strip()
                for k in ('thumbnailurl', 'embedurl', 'contenturl', 'duration'))
            for obj in objects[:20])
        if not target(url, metadata_evidence=evidence or public_web_pages):
            # General web results may include an article/directory containing
            # useful outbound video-page evidence. Keep a distinct hint type;
            # never pass it through the serving-video row constructor.
            if (public_web_pages or evidence) and landing_target(url):
                from urllib.parse import urlsplit
                title=item.get('title')
                if isinstance(title,str) and title.strip():
                    yield {'url':url,'domain':urlsplit(url).hostname,'title':title.strip()[:300],
                           'content_type':'discovery_only','_landing_page_hint':True}
            continue
        hit = row(item.get('title'), url, provider='candidate')
        if hit:
            if evidence:
                hit['_metadata_evidence'] = True
            elif public_web_pages and not target(url):
                hit['_web_page_hint'] = True
            yield hit


def google(word):
    # Programmable Search is web, not a Google Videos API. Restrict results
    # to structured video hints and check the original publisher independently.
    params = urlencode({'q': word+' more:pagemap:videoobject', 'safe': 'active',
                        'cx': os.environ['MOBSTER_GOOGLE_CX'], 'num': 10})
    data = _request('https://customsearch.googleapis.com/customsearch/v1?'+params,
                    {'X-Goog-Api-Key': os.environ['MOBSTER_GOOGLE_SEARCH_KEY']})
    return _hints(data.get('items', []), 'link', structured_video=True)


def brave(word):
    params = urlencode({'q': word, 'safesearch': 'strict', 'count': 12})
    data = _request('https://api.search.brave.com/res/v1/videos/search?'+params,
                    {'X-Subscription-Token': os.environ['MOBSTER_BRAVE_SEARCH_KEY']})
    return _hints(data['results'], 'url')


def firecrawl(word, *, exclude_domains=()):
    """Anonymous official web search API: URL hints only, never scrape.

    Deliberately send no authentication or billing account credentials.
    Daily per-IP free caps and Retry-After are honored; no quota workaround.
    """
    params = {'query':word+' video','limit':12,
              'sources':[{'type':'web'}],'safe':True,'timeout':5000}
    if exclude_domains:
        # Official search filter; no additional calls, no permanent block.
        params['excludeDomains'] = list(exclude_domains)
    body = json.dumps(params).encode()
    data = _request('https://api.firecrawl.dev/v2/search',
                    {'Content-Type':'application/json'}, body, timeout=7)
    if data.get('success') is not True or not isinstance(data.get('data'), dict):
        raise ValueError('invalid web discovery response')
    return _hints(data['data'].get('web', []), 'url', public_web_pages=True)


def dominant_hint_host(rows):
    """One strongly dominant publisher, from distinct accepted public hints.

    This is discovery routing only: no account history, search text, or
    publisher-specific static policy. A tiny response is not evidence.
    """
    seen = set()
    counts = Counter()
    for hit in rows:
        url = hit['url']
        if url in seen:
            continue
        seen.add(url)
        host = urlsplit(url).hostname
        if host:
            counts[host.removeprefix('www.')] += 1
    total = sum(counts.values())
    if total < 4:
        return None
    host, count = counts.most_common(1)[0]
    return host if count * 5 >= total * 4 else None


def publisher_named(word, host):
    # Keep a search explicitly naming a publisher unrestricted. Labels may
    # include a hyphen; compare both parts and a joined spelling.
    query_words = set(tokens(word))
    query_joined = ''.join(tokens(word))
    for label in host.split('.')[:-1]:
        if len(label) < 3 or label == 'www':
            continue
        parts = tokens(label)
        joined = ''.join(parts)
        if query_words.intersection(p for p in parts if len(p) >= 3):
            return True
        if len(joined) >= 4 and joined in query_joined:
            return True
    return False


class AdaptiveFirecrawl:
    """Allow a diversity retry only for the same submitted phrase.

    Reuse the provider budget. Retain one ephemeral keyed digest, never a
    raw query or user identity. Unrelated demand starts unrestricted.
    """
    def __init__(self):
        self.lock = threading.Lock()
        self.salt = os.urandom(32)
        self.pending = None

    def __call__(self, word):
        key = hmac.digest(self.salt,word.encode('utf-8'),'sha256')
        with self.lock:
            prior, self.pending = self.pending, None
        host = prior[1] if prior and hmac.compare_digest(prior[0],key) else None
        excluded = (host,) if host and not publisher_named(word, host) else ()
        if excluded:
            logging.info('Web discovery diversity provider=firecrawl temporary_exclusion=%s', host)
        rows = list(firecrawl(word, exclude_domains=excluded))
        # Always return to a general lookup after a diversity attempt, even if
        # the remote provider ignores the filter or returns zero candidates.
        if not excluded:
            observed = dominant_hint_host(rows)
            if observed:
                logging.info('Web discovery diversity provider=firecrawl observed_dominant=%s', observed)
                with self.lock:
                    self.pending = (key,observed)
        return rows


def freeserp(word):
    """Independent keyless full-web index. Only URLs/titles as crawl hints.

    The documented endpoint invites programmatic use without accounts or
    billing. Identify the application and use the shared provider budget.
    Never request the site's cached full text, profile summaries, or scores.
    """
    params = urlencode({'index': 'web', 'q': word+' video', 'size': 12})
    data = _request('https://freeserp.ai/api.php?'+params,
                    {'User-Agent':'MobsterVideoBot/1.0',
                     'X-Agent':'MobsterVideoBot/1.0'}, timeout=6)
    if (not isinstance(data, dict) or data.get('ok') is not True or
            data.get('index') != 'web' or data.get('engine_fallback')):
        raise ValueError('independent web index unavailable')
    # The service may silently fall back to a homepage-profile index.
    # Never interpret its profiles or page snippets as actual video evidence.
    if 'results' not in data:
        raise ValueError('invalid independent web response')
    return _hints(data['results'], 'url', public_web_pages=True)


def tavily_key():
    # Reuse the deployed server-side variable. Reject ambiguous dual
    # configuration rather than silently selecting a different billing account.
    existing = os.getenv('MOBSTER_TAVILY_API_KEY', '').strip()
    alternate = os.getenv('MOBSTER_TAVILY_KEY', '').strip()
    if existing and alternate and existing != alternate:
        return None
    return existing or alternate or None


def tavily_free_credit_available(usage):
    """Require a known free plan, positive remaining credits, and no paid allowance.

    Missing/nullable billing fields are ambiguous; stop rather than infer zero.
    This supplements, not replaces, the provider-side hard spending stop.
    """
    if not isinstance(usage, dict):
        return False
    account, key = usage.get('account'), usage.get('key')
    if not isinstance(account, dict) or not isinstance(key, dict):
        return False
    plan = account.get('current_plan')
    if not isinstance(plan, str) or plan.strip().casefold() not in ('researcher', 'free', 'researcher (free)'):
        return False
    used, limit = account.get('plan_usage'), account.get('plan_limit')
    paid, paid_limit = account.get('paygo_usage'), account.get('paygo_limit')
    if not all(type(v) is int for v in (used, limit, paid, paid_limit)):
        return False
    # Leave one spare credit to reduce races with other users of the account.
    if not (0 <= used < limit - 1 and 0 < limit <= 1000 and paid == paid_limit == 0):
        return False
    key_used, key_limit = key.get('usage'), key.get('limit')
    if type(key_used) is not int or key_used < 0:
        return False
    if 'limit' not in key:
        return False
    return key_limit is None or (type(key_limit) is int and key_used < key_limit)


def tavily(word):
    key = tavily_key()
    if not key:
        raise ValueError('Tavily credential unavailable or ambiguous')
    headers = {'Authorization': 'Bearer '+key}
    if not tavily_free_credit_available(_request('https://api.tavily.com/usage', headers)):
        raise ValueError('Tavily free-credit or spending status unverified')
    body = json.dumps({'query': word+' video', 'max_results': 10, 'search_depth': 'basic',
                       'auto_parameters': False, 'include_answer': False,
                       'include_raw_content': False}).encode()
    data = _request('https://api.tavily.com/search',
                    {'Authorization': 'Bearer '+key,
                     'Content-Type': 'application/json'}, body)
    return _hints(data['results'], 'url', public_web_pages=True)


def providers():
    # Key presence alone is never authorization to use credits or retain URLs.
    yield Provider('sepia', lambda w: peertube_page(_client(), w, 0, 20, evidence=True)[0], 5)
    yield Provider('archive', lambda w: archive_page(_client(), w, 0, 20, discovery_recall=True)[0], 5)
    grants = set(os.getenv('MOBSTER_FREE_URL_DISCOVERY', '').split(','))
    for name, method, required in (
        ('google', google, ('MOBSTER_GOOGLE_CX', 'MOBSTER_GOOGLE_SEARCH_KEY')),
        ('brave', brave, ('MOBSTER_BRAVE_SEARCH_KEY',)),
    ):
        if name in grants and all(os.getenv(k) for k in required):
            yield Provider(name, method, 3600, web_hints=True)
    if 'firecrawl' in grants:
        yield Provider('firecrawl', AdaptiveFirecrawl(), 60, web_hints=True)
    if 'freeserp' in grants:
        # Public docs request reasonable traffic (a few calls/second).
        # One global reservation per five seconds is deliberately conservative.
        yield Provider('freeserp', freeserp, 5, web_hints=True)
    if 'tavily' in grants and tavily_key():
        yield Provider('tavily', tavily, 3600, web_hints=True)
