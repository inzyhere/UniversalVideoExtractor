"""Live Web videos smoke gate. Normal API calls may schedule discovery.
Nonempty structural results are necessary, not proof of relevance or playback.
"""
import argparse
import json
import sys
import time
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

QUERIES = ("shah rukh khan", "python tutorials", "cricket", "ocean currents", "classical music")
MAX_BYTES = 2 * 1024 * 1024


def probe(base, query, opener=urlopen, *, timeout=20):
    url = base.rstrip("/") + "/v1/search?" + urlencode(
        {"q": query, "kind": "video", "page": 0, "limit": 10})
    request = Request(url, headers={"Accept": "application/json"})
    with opener(request, timeout=timeout) as response:
        raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("oversized search response")
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("query") != query:
        raise ValueError("invalid search response")
    rows = data.get("results")
    if not isinstance(rows, list) or len(rows) > 10:
        raise ValueError("invalid results")
    def valid(row):
        if not isinstance(row, dict) or row.get("content_type") != "video":
            return False
        if not isinstance(row.get("url"), str) or not isinstance(row.get("title"), str):
            return False
        url = urlsplit(row["url"])
        return (url.scheme == "https" and bool(url.hostname)
                and not url.username and not url.password
                and bool(row["title"].strip())
                and row.get("playback_policy") == "source_page_only")
    if not all(valid(row) for row in rows):
        raise ValueError("non-video or invalid result")
    identities = [row.get('video_id') for row in rows]
    if any(not isinstance(key, str) or not key for key in identities) or len(set(identities)) != len(identities):
        raise ValueError('missing or duplicate video identity')
    return {"query": query, "results": len(rows), "discovery": data.get("discovery"),
            "partial": data.get("partial"), "passed": bool(rows),
            "titles": [row['title'] for row in rows]}


def progressive_probe(base, query, *, wait_seconds=30, opener=urlopen,
                      clock=time.monotonic, sleeper=time.sleep):
    started = clock()
    attempts = 0
    while True:
        remaining = max(0, wait_seconds - (clock() - started))
        result = probe(base, query, opener, timeout=max(1, min(20, remaining)))
        attempts += 1
        remaining = wait_seconds - (clock() - started)
        if (result['passed'] or result['discovery'] not in ('discovering', 'partial')
                or remaining <= 2 or attempts >= 10):
            return dict(result, attempts=attempts, elapsed_ms=round((clock()-started)*1000))
        sleeper(min(3, remaining - 1))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", help="Deployed HTTPS API origin, without /v1")
    parser.add_argument('--wait-seconds', type=int, default=30,
                        help='Bounded per-query discovery polling budget (5–60 seconds)')
    parser.add_argument('--query', action='append', help='Override default probes; repeat for multiple queries')
    args = parser.parse_args()
    if not 5 <= args.wait_seconds <= 60:
        parser.error('wait-seconds must be between 5 and 60')
    if args.query and (len(args.query) > 10 or any(not q.strip() or len(q) > 100 for q in args.query)):
        parser.error('provide 1–10 nonempty queries, at most 100 characters each')
    base = urlsplit(args.base)
    if (base.scheme != "https" or not base.hostname or base.username or base.password
            or base.path not in ("", "/") or base.query or base.fragment):
        parser.error("expected an HTTPS origin")
    results = []
    for query in args.query or QUERIES:
        try:
            results.append(progressive_probe(args.base, query, wait_seconds=args.wait_seconds))
        except Exception as error:
            results.append({"query": query, "passed": False, "error": type(error).__name__})
    passed = all(result["passed"] for result in results)
    print(json.dumps({"passed": passed, "checks": results}, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
