"""Revocable public media references and scoped social playback grants."""
import base64
import hashlib
import re
import time
from contextlib import closing

from .terabox import require
from .terabox_transfer import BLOCK

PREFIX = "/media/terabox/"
CONTEXT = "mobster:terabox:playback:v1"


GRANT_SECONDS = 300
PUBLIC_REFERENCE = "public-catalogue-reference-v2"


def _url(cloud, claims):
    sealed = cloud.vault.seal(claims, context=CONTEXT)
    return cloud.origin + "/v1" + PREFIX + base64.urlsafe_b64encode(sealed).decode()


def _public(asset, item):
    return item["sourceType"] == "catalogue_asset" and item["contentId"] == asset


def grant(cloud, asset, viewer, feed_item, target, ttl):
    require(type(ttl) is int and ttl > 0)
    item = {key: feed_item[key] for key in ("contentId", "sourceType", "mediaType")}
    # A public catalogue locator is not an account session or a provider grant.
    # Every request resolves the exact currently eligible public publication.
    if _public(asset, item):
        return _url(cloud, [asset, viewer, item, target.upload_id, None, PUBLIC_REFERENCE])
    expiry = int(time.time()) + min(ttl, GRANT_SECONDS)
    return _url(cloud, [asset, viewer, item, target.upload_id, expiry])


def _claims(cloud, sealed, now):
    claims = cloud.vault.open(sealed, context=CONTEXT)
    require(isinstance(claims, list) and len(claims) in (5, 6))
    asset, viewer, item, upload, expiry = claims[:5]
    if len(claims) == 6 and claims[5] == PUBLIC_REFERENCE:
        require(expiry is None and _public(asset, item))
    else:
        require(type(expiry) is int)
        if len(claims) == 6:
            # Compatibility with previously issued bounded public grants.
            # Upgrade only while their original hard deadline remains valid.
            require(type(claims[5]) is int and expiry <= claims[5] and
                    now < claims[5] and _public(asset, item))
        else:
            require(now < expiry)
    return asset, viewer, item, upload, expiry


def byte_range(header, size):
    if header is None:
        return 0, size - 1
    match = re.fullmatch(r"bytes=([0-9]{0,20})-([0-9]{0,20})", header)
    require(match)
    left, right = match.groups()
    if not left:
        require(right and int(right))
        return max(0, size - int(right)), size - 1
    first = int(left)
    last = min(size - 1, int(right)) if right else size - 1
    require(first <= last)
    return first, last


def checked_blocks(transfer, target, version, first, last, hashes):
    start = first // BLOCK * BLOCK
    end = min(target.size_bytes, (last // BLOCK + 1) * BLOCK) - 1
    # An open-ended player range is not evidence that the viewer will watch
    # the entire file. Request one block for startup, then bounded windows.
    # Each window is charged before provider I/O, including abandoned requests.
    window = BLOCK
    while start <= end:
        stop = min(end, start + window - 1)
        with closing(transfer.read(target, version, start, stop)) as chunks:
            for chunk in chunks:
                if hashlib.sha256(chunk).hexdigest() != hashes[start // BLOCK]:
                    transfer.hide(target)
                    return
                offset = start
                start += len(chunk)
                yield chunk[max(0, first-offset):last-offset+1]
        require(start == stop + 1)
        window = 4 * BLOCK


def stream(head, rest):
    with closing(rest):
        yield head
        try:
            yield from rest
        except Exception:
            # Terminate short on network/integrity failure; never log a signed provider URL.
            return


def serve(api, environ, start_response):
    def error(status, headers=()):
        start_response(status, [("Cache-Control", "no-store"), ("Content-Length", "0"), *headers])
        return [b""]

    method = environ.get("REQUEST_METHOD")
    if method not in ("GET", "HEAD"):
        return error("405 Method Not Allowed")
    try:
        raw = environ["PATH_INFO"][len(PREFIX):]
        require(len(raw) <= 2048 and not environ.get("QUERY_STRING"))
        sealed = base64.b64decode(raw, altchars=b"-_", validate=True)
        now = int(time.time())
        asset, viewer, item, upload, expiry = _claims(api.terabox, sealed, now)
        with api.connection_factory() as db:
            target, subject, namespace, version, mime = api.media_delivery.resolve_published_asset(
                db, asset, purpose="media", expires_in_seconds=1, feed_item=item,
                account_id=viewer, _terabox_upload=upload)
    except Exception:
        return error("404 Not Found")
    size = target.size_bytes
    header = environ.get("HTTP_RANGE")
    try:
        first, last = byte_range(header, size)
    except ValueError:
        return error("416 Range Not Satisfiable", [("Content-Range", f"bytes */{size}")])
    if expiry is not None and expiry <= now:
        # Only an eligible legacy public grant can reach this branch.
        # Upgrade it to the stable public locator without changing the range.
        location = _url(api.terabox, [asset, viewer, item, upload, None, PUBLIC_REFERENCE])
        return error("307 Temporary Redirect", [("Location", location)])
    headers = [("Content-Type", mime), ("Content-Length", str(last-first+1)),
               ("Accept-Ranges", "bytes"), ("Cache-Control", "private, no-store"),
               ("X-Content-Type-Options", "nosniff")]
    if header:
        headers.append(("Content-Range", f"bytes {first}-{last}/{size}"))
    body = [b""]
    if method == "GET":
        try:
            transfer = api.creator_multipart_service._transfer(target.owner, target.connection_id,
                target.provider, subject, target.bucket, namespace)
            hashes = transfer.manifest(target)[3]
            require(len(hashes) == (size + BLOCK - 1) // BLOCK)
            chunks = checked_blocks(transfer, target, version, first, last, hashes)
            body = stream(next(chunks), chunks)
        except Exception:
            return error("503 Service Unavailable")
    start_response("206 Partial Content" if header else "200 OK", headers)
    return body
