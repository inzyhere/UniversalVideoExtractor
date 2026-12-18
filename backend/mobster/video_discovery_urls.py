"""Canonical identities for known video search-result URL formats.

No network access; these are discovery hints, not validation or playback grants.
"""
import re
from urllib.parse import parse_qsl, urlsplit

_YOUTUBE = {'youtube.com', 'www.youtube.com', 'm.youtube.com', 'youtu.be'}
_VIDEO_ID = re.compile(r'[A-Za-z0-9_-]{11}')


def canonical_youtube_watch(value):
    """Recognize only a single public video identity; discard tracking."""
    if not isinstance(value, str) or not 1 <= len(value) <= 2048:
        return None
    if any(c.isspace() or ord(c) < 32 or c == chr(92) for c in value):
        return None
    try:
        p = urlsplit(value)
        if p.scheme != 'https' or p.netloc not in _YOUTUBE or p.fragment or '%' in p.path:
            return None
        pairs = parse_qsl(p.query, keep_blank_values=True, strict_parsing=True, max_num_fields=12)
    except ValueError:
        return None
    if len({k for k, _ in pairs}) != len(pairs):
        return None
    if any(k != 'v' and k != 'si' and not k.startswith('utm_') for k, _ in pairs):
        return None
    values = dict(pairs)
    if p.netloc == 'youtu.be':
        match = re.fullmatch(r'/([A-Za-z0-9_-]{11})/?', p.path)
    elif p.path == '/watch':
        video = values.get('v', '')
        return 'https://www.youtube.com/watch?v=' + video if _VIDEO_ID.fullmatch(video) else None
    else:
        match = re.fullmatch(r'/(?:shorts|live)/([A-Za-z0-9_-]{11})/?', p.path)
    if match and 'v' not in values:
        return 'https://www.youtube.com/watch?v=' + match.group(1)
    return None


def canonical_public_embed_watch(value):
    """Resolve an explicit single-video embed to a watch identity.

    Never fetch player URLs or accept private hashes, session tokens,
    playlists, redirects or arbitrary iframe origins. Optional identity
    adapters supplement generic publisher-declared watch links and do not
    define which publishers the engine can crawl or serve.
    """
    if not isinstance(value, str) or not 1 <= len(value) <= 2048:
        return None
    if any(c.isspace() or ord(c) < 32 or c == chr(92) for c in value):
        return None
    try:
        p = urlsplit(value)
        if p.scheme != 'https' or p.fragment or '%' in p.path:
            return None
        pairs = parse_qsl(p.query, keep_blank_values=True,
                          strict_parsing=True, max_num_fields=12)
    except ValueError:
        return None
    # Strip only known numeric presentation settings, never identity,
    # access or session parameters (including Vimeo unlisted h hashes).
    flags = {'autoplay', 'mute', 'muted', 'controls', 'rel', 'playsinline',
             'modestbranding', 'fs', 'loop', 'title', 'byline', 'portrait', 'dnt'}
    times = {'start', 'end'}
    if len({k for k, _ in pairs}) != len(pairs) or any(
            not (k in flags and v in ('0', '1') or
                 k in times and re.fullmatch(r'[0-9]{1,6}', v) or
                 k == 'feature' and v == 'oembed' or
                 k == 'wmode' and v == 'opaque')
            for k, v in pairs):
        return None
    if p.netloc in {'youtube.com', 'www.youtube.com', 'm.youtube.com',
                    'youtube-nocookie.com', 'www.youtube-nocookie.com'}:
        match = re.fullmatch(r'/embed/([A-Za-z0-9_-]{11})/?', p.path)
        if match:
            return canonical_youtube_watch('https://www.youtube.com/watch?v='+match.group(1))
    if p.netloc == 'player.vimeo.com':
        match = re.fullmatch(r'/video/([0-9]{1,20})/?', p.path)
        if match:
            return 'https://vimeo.com/'+match.group(1)
    return None


def metadata_only_origin(value):
    """Existing integration policy: YouTube public metadata, never HTML crawl."""
    try:
        host=urlsplit(value).hostname or ''
    except ValueError:
        return False
    return host in ('youtube.com','youtu.be') or host.endswith('.youtube.com')


def html_origin_predicate(column='origin'):
    """Equivalent SQL gate for the two existing persistent schedulers.

    Column is a fixed internal identifier, never supplied by a request.
    """
    if column not in ('origin','s.origin'):
        raise ValueError('invalid origin column')
    return (f"{column} NOT IN ('https://youtube.com','https://youtu.be')"
            f" AND right({column},12)<>'.youtube.com'")
