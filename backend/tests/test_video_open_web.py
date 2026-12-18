"""Fixture-only tests for bounded open-web snapshot discovery."""
from datetime import datetime, timezone
import gzip
import json
import unittest

from backend.mobster.video_open_web import CATALOGUE, DATA, choose_wat, extract_urls, snapshot_candidates


def record(page, links=(), kind='response'):
    return json.dumps({'Envelope': {'WARC-Header-Metadata': {
        'WARC-Type': kind, 'WARC-Target-URI': page}, 'Payload-Metadata': {
        'HTTP-Response-Metadata': {'HTML-Metadata': {'Links': list(links)}}}}}).encode() + b'\n'


class OpenWebTests(unittest.TestCase):
    def test_backend_wat_delegates_to_authorized_frontier(self):
        from unittest.mock import MagicMock, patch
        from backend.mobster.video_open_web import discover_once
        connect=MagicMock()
        urls=("https://example.org/watch/one","https://unknown.org/programs/ocean",
              "https://www.youtube.com/watch?v=abcdefghijk")
        with patch("backend.mobster.video_demand.reserve",return_value=True), \
             patch("backend.mobster.video_open_web.snapshot_candidates",return_value=urls), \
             patch("backend.mobster.video_crawl_runner.nominate_open_web",return_value=2) as nominate, \
             patch("backend.mobster.video_frontier.enqueue",return_value=1) as enqueue:
            self.assertEqual(discover_once(connect),1)
            nominate.assert_called_once_with(connect.return_value.__enter__.return_value,urls,metadata_evidence=True)
            enqueue.assert_called_once_with(connect.return_value.__enter__.return_value,urls[:2],0,metadata_evidence=True,hint_titles={})
        with patch("backend.mobster.video_demand.reserve",return_value=False), \
             patch("backend.mobster.video_open_web.snapshot_candidates") as acquire:
            self.assertEqual(discover_once(connect),0)
            acquire.assert_not_called()

    def test_snapshot_public_titles_and_anchor_text_are_discovery_only(self):
        from backend.mobster.video_open_web import extract_hints
        watch = 'https://publisher.example.org/watch/one'
        other = 'https://new.example.org/watch/two'
        doc = json.loads(record(watch,[{'path':'A@/href','url':other,'text':'Mountain rescue'}]))
        html = doc['Envelope']['Payload-Metadata']['HTTP-Response-Metadata']['HTML-Metadata']
        html['Head'] = {'Title':'Ocean currents'}
        titles = {}
        hints = extract_hints(gzip.compress(json.dumps(doc).encode()+b'\n'),titles=titles)
        self.assertEqual(hints,[(watch,False),(other,False)])
        self.assertEqual(titles,{watch:'Ocean currents',other:'Mountain rescue'})

    def test_latest_manifest_and_fixed_archive_host(self):
        path = 'crawl-data/CC-MAIN-2026-47/segments/1234.0/wat/CC-MAIN-test.wat.gz'
        calls = []
        def reader(url, limit):
            calls.append(url)
            if url == CATALOGUE:
                return json.dumps([{'id': 'CC-MAIN-2025-43'}, {'id': 'CC-MAIN-2026-47'},
                                   {'id': '../../other'}]).encode()
            return gzip.compress((path + '\nhttps://elsewhere.example/evil.wat.gz\n').encode())
        self.assertEqual(choose_wat(reader=reader, now=datetime(2026,12,16,tzinfo=timezone.utc)), path)
        self.assertEqual(calls, [CATALOGUE, DATA+'crawl-data/CC-MAIN-2026-47/wat.paths.gz'])

    def test_cross_domain_links_and_dedup(self):
        a = 'https://publisher.example.org/watch/one'
        b = 'https://another.example.org/watch/two'
        raw = gzip.compress(record(a, [
            {'path': 'A@/href', 'url': b},
            {'path': 'A@/href', 'url': b},
            {'path': 'A@/href', 'url': 'https://another.example.org/watch/hidden', 'rel': 'nofollow'},
            {'path': 'IMG@/src', 'url': 'https://another.example.org/watch/image'},
            {'path': 'A@/href', 'url': 'https://127.0.0.1/watch/private'}]))
        self.assertEqual(extract_urls(raw), (a, b))
        self.assertEqual(extract_urls(raw, limit=1), (a,))

    def test_snapshot_candidates_reuses_fixed_archive_seed_source(self):
        path = 'crawl-data/CC-MAIN-2026-47/segments/1234.0/wat/CC-MAIN-test.wat.gz'
        url = 'https://publisher.example.org/watch/one'
        calls = []
        def reader(source, limit):
            calls.append(source)
            if source == CATALOGUE:
                return json.dumps([{'id': 'CC-MAIN-2026-47'}]).encode()
            if source.endswith('/wat.paths.gz'):
                return gzip.compress((path + '\n').encode())
            return gzip.compress(record(url))
        self.assertEqual(snapshot_candidates(reader=reader), (url,))
        self.assertEqual(calls, [CATALOGUE, DATA+'crawl-data/CC-MAIN-2026-47/wat.paths.gz',
                                 DATA+path])

    def test_multiple_distinct_archives_and_partial_failure(self):
        paths = ['crawl-data/CC-MAIN-2026-47/segments/1234.0/wat/CC-MAIN-'+str(i)+'.wat.gz'
                 for i in range(3)]
        calls = []
        def reader(url, limit):
            calls.append(url)
            if url == CATALOGUE:
                return json.dumps([{'id': 'CC-MAIN-2026-47'}]).encode()
            if url.endswith('/wat.paths.gz'):
                return gzip.compress(('\n'.join(paths)+'\n').encode())
            n = paths.index(url.removeprefix(DATA))
            if n == 1:
                raise TimeoutError()
            return gzip.compress(record('https://host'+str(n)+'.example.org/watch/one'))
        urls = snapshot_candidates(reader=reader, samples=3)
        self.assertEqual(set(urls), {'https://host0.example.org/watch/one',
                                     'https://host2.example.org/watch/one'})
        self.assertEqual(len(calls), 5)
        self.assertEqual(set(calls[2:]), {DATA+p for p in paths})
        for invalid in (0,9,True):
            with self.assertRaises(ValueError):
                snapshot_candidates(reader=reader,samples=invalid)

    def test_host_fairness_and_candidate_budget(self):
        host = 'https://publisher.example.org/watch/'
        others = ['https://second.example.org/watch/one',
                  'https://third.example.org/watch/one']
        raw = gzip.compress(b''.join(record(host+str(n)) for n in range(20))
                            + b''.join(record(url) for url in others))
        self.assertEqual(extract_urls(raw, limit=3), (host+'0', *others))
        self.assertEqual(extract_urls(raw), (host+'0', *others, host+'1', host+'2', host+'3'))
        for limit in (0, 129, True):
            with self.assertRaises(ValueError):
                extract_urls(raw, limit=limit)

    def test_metadata_led_seed_without_watch_path(self):
        page = 'https://publisher.example.org/programs/ocean-current'
        envelope = json.loads(record(page))
        html = envelope['Envelope']['Payload-Metadata']['HTTP-Response-Metadata']['HTML-Metadata']
        metas = [
            {'property': 'og:type', 'content': 'video.other'},
            {'property': 'og:video', 'content': 'https://publisher.example.org/player/1'},
            {'property': 'og:image', 'content': 'https://publisher.example.org/cover.jpg'},
        ]
        def sample(tags):
            html['Head'] = {'Metas': tags}
            return gzip.compress(json.dumps(envelope).encode() + b'\n')
        self.assertEqual(extract_urls(sample(metas)), (page,))
        self.assertEqual(extract_urls(sample(metas[:1])), ())
        self.assertEqual(extract_urls(sample(metas + [{'name': 'robots', 'content': 'noindex'}])), ())
        self.assertEqual(extract_urls(sample(metas + [{'property': 'og:type', 'content': 'article'}])), ())
        self.assertEqual(extract_urls(sample([dict(metas[0], content='article'), *metas[1:]])), ())

    def test_archived_nonvideo_pages_are_not_self_seeds(self):
        page = 'https://publisher.example.org/videos/product-show/'
        link = 'https://another.example.org/watch/individual'
        envelope = json.loads(record(page, [{'path':'A@/href','url':link}]))
        html = envelope['Envelope']['Payload-Metadata']['HTTP-Response-Metadata']['HTML-Metadata']
        html['Head'] = {'Metas':[{'property':'og:type','content':'website'}]}
        raw = gzip.compress(json.dumps(envelope).encode()+b'\n')
        self.assertEqual(extract_urls(raw), (link,))
        html['Head']['Metas'].append({'name':'robots','content':'nofollow'})
        self.assertEqual(extract_urls(gzip.compress(json.dumps(envelope).encode()+b'\n')), ())

    def test_strong_video_evidence_replaces_full_weak_bucket(self):
        from backend.mobster.video_open_web import extract_hints
        host = 'https://publisher.example.org'
        page = host+'/programs/ocean'
        envelope = json.loads(record(page))
        html = envelope['Envelope']['Payload-Metadata']['HTTP-Response-Metadata']['HTML-Metadata']
        html['Head'] = {'Metas':[
            {'property':'og:type','content':'video.other'},
            {'property':'og:video','content':host+'/player/1'},
            {'property':'og:image','content':host+'/cover.jpg'}]}
        weak = b''.join(record(host+'/videos/category'+str(i)) for i in range(4))
        raw = gzip.compress(weak+json.dumps(envelope).encode()+b'\n')
        self.assertEqual(extract_hints(raw, limit=1), [(page,True)])
        self.assertEqual(len(extract_hints(raw)),4)

    def test_nonresponse_and_nonvideo_ignored(self):
        raw = gzip.compress(record('https://example.org/watch/one', kind='request') +
                            record('https://example.org/news/article'))
        self.assertEqual(extract_urls(raw), ())


    def test_shared_archive_failure_stops_remaining_wat_reads(self):
        from unittest.mock import patch
        from urllib.error import HTTPError, URLError
        from socket import gaierror
        for error in (HTTPError(DATA,429,"busy",{"Retry-After":"7200"},None),
                      URLError(gaierror(-3,"DNS unavailable"))):
            with self.subTest(error=type(error).__name__), \
                 patch("backend.mobster.video_open_web.choose_wat_paths",
                       return_value=("one.wat.gz","two.wat.gz")):
                calls=[]
                def reader(url,limit):
                    calls.append(url)
                    raise error
                with self.assertRaises(type(error)):
                    snapshot_candidates(reader=reader,samples=2)
                self.assertEqual(calls,[DATA+"one.wat.gz"])


if __name__ == '__main__':
    unittest.main()
