"""No external calls. Use pgserver or a disposable native PostgreSQL cluster."""
import json
from concurrent.futures import ThreadPoolExecutor
import os
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from backend.mobster.migrations import apply_migrations, migration_status
from backend.mobster.search_gateway import SearchGateway
from backend.mobster.video_demand import Discovery, insufficient
from backend.mobster.video_crawl_runner import register
from backend.mobster.video_index import import_documents
from backend.mobster.video_discovery_providers import keyword, providers, Provider, public_words, lookup_phrase
from backend.mobster.video_frontier import enqueue, claim, finish, run_one
from backend.mobster.video_safety_review import apply_reviews, coverage
from backend.mobster.video_search import identity, rank, row
from backend.mobster.video_watch import WatchPage, target, observe

from backend.tests.native_postgres import NativePostgres, native_available

try:
    import psycopg
except ImportError:
    psycopg = None
try:
    import pgserver
except ImportError:
    pgserver = None


ORIGIN = 'https://media.example.org'
URL = ORIGIN + '/watch/1'


def page(**changes):
    data = {'@type': 'VideoObject', 'name': 'Ocean currents',
            'isAccessibleForFree': True, 'duration': 'PT3M',
            'embedUrl': ORIGIN+'/player/1', 'thumbnailUrl': ORIGIN+'/picture.jpg',
            'isFamilyFriendly': True, 'contentRating': 'TV-G'}
    data.update(changes)
    return (f'<link rel="canonical" href="{URL}"><meta property="og:type" content="video.other">'
            f'<script type="application/ld+json">{json.dumps(data)}</script>'
            '<a href="/watch/next"></a><a href="https://other.example.org/watch/2"></a>')


def parse(html):
    parser = WatchPage(URL)
    parser.feed(html)
    parser.close()
    return parser.observation()


class WatchTests(unittest.TestCase):
    def test_ready_web_lookup_is_available_before_the_slowest_provider(self):
        from concurrent.futures import Future
        from backend.mobster.video_demand import ready_lookups
        fast, slow, catalogue = Future(), Future(), Future()
        catalogue.set_result([])
        fast.set_result([])
        stream = ready_lookups({slow:Provider('slow',None,5,web_hints=True),
                                catalogue:Provider('catalogue',None,5),
                                fast:Provider('fast',None,5,web_hints=True)},timeout=1)
        self.assertIs(next(stream),fast)
        self.assertIs(next(stream),catalogue)
        self.assertFalse(slow.done())
        slow.set_result([])
        self.assertEqual(list(stream),[slow])
        blocked = Future()
        self.assertEqual(list(ready_lookups({blocked:Provider('blocked',None,5)},0)),[])
        self.assertTrue(blocked.cancelled())

    def test_scheduled_wake_only_after_reservation(self):
        from contextlib import nullcontext
        db = object()
        service = Discovery(lambda: nullcontext(db), b'x'*32, [])
        self.addCleanup(service.close)
        with patch('backend.mobster.video_demand.reserve', side_effect=[False, True]) as reserve, \
             patch.object(service, 'start') as start:
            self.assertFalse(service.schedule_maintenance())
            self.assertFalse(service.wake.is_set())
            start.assert_not_called()
            self.assertTrue(service.schedule_maintenance())
            self.assertTrue(service.wake.is_set())
            start.assert_called_once_with()
            for call in reserve.call_args_list:
                self.assertIs(call.args[0], db)
                self.assertEqual(call.args[1].name, 'scheduled-video-maintenance')
                self.assertEqual(call.args[1].interval, 3600)
        service.stopping.set()
        with self.assertRaises(RuntimeError):
            service.schedule_maintenance()

    def test_evidence_and_conservative_uncertainty(self):
        self.assertEqual(parse(page()).links, (ORIGIN+'/watch/next',))
        for change in ({'isFamilyFriendly': False}, {'contentRating': 'PG'}, {'contentRating': None}):
            self.assertIsNone(parse(page(**change)).rating)
        for change in ({'url': URL+'2'}, {'regionsAllowed': ['US']}, {'embedUrl': None},
                       {'isAccessibleForFree': False}, {'thumbnailUrl': ORIGIN+'/logo.png'}):
            self.assertIsNone(parse(page(**change)))
        for html in (page()+page(), page().replace('video.other', 'article'),
                     page()+'<meta name="robots" content="noindex">'):
            self.assertIsNone(parse(html))

    def test_structured_video_variants_and_cdn_metadata(self):
        for kind in (['Thing', 'VideoObject'], 'https://schema.org/VideoObject', 'schema:VideoObject'):
            for thumbnail in (['https://cdn.example.org/photo.jpg'],
                              {'@type': 'ImageObject', 'contentUrl': 'https://cdn.example.org/photo.jpg'}):
                result = parse(page(**{'@type': kind, 'thumbnailUrl': thumbnail,
                                      'embedUrl': 'https://player.example.org/embed/1'}))
                self.assertEqual(result.thumbnail, 'https://cdn.example.org/photo.jpg')
                self.assertEqual(result.title, 'Ocean currents')
        self.assertIsNotNone(parse(page().replace(URL, '/watch/1', 1)))
        self.assertIsNotNone(parse(page().replace('video.other', 'video')))
        self.assertIsNone(parse(page(**{'@type': ['VideoObject', 'NewsArticle']})))
        self.assertIsNone(parse(page(thumbnailUrl=['https://127.0.0.1/photo.jpg'])))
        self.assertIsNone(parse(page(embedUrl='https://127.0.0.1/embed/1')))

    def test_cross_origin_links_are_hints_and_honor_no_follow(self):
        html = page() + '<a href="https://new.example.org/watch/lecture">Ocean lesson</a>' \
                      + '<a rel="nofollow" href="https://new.example.org/watch/hidden">Hidden</a>'
        observation = parse(html)
        self.assertEqual(observation.links, (ORIGIN+'/watch/next',))
        self.assertIn(('https://new.example.org/watch/lecture', ' Ocean lesson'), observation.external_links)
        self.assertNotIn('https://new.example.org/watch/hidden', dict(observation.external_links))

    def test_metadata_evidence_routes_nonstandard_public_video_path(self):
        url = ORIGIN+'/programs/ocean-current'
        self.assertFalse(target(url))
        self.assertTrue(target(url, metadata_evidence=True))
        for candidate in (ORIGIN, ORIGIN+'/articles/ocean', url+'?session=x',
                          url+'#player', url+'.jpg', 'https://127.0.0.1/programs/ocean'):
            self.assertFalse(target(candidate, metadata_evidence=True))
        def fetcher(value, *_args, **_kwargs):
            if value.endswith('/robots.txt'):
                return b'User-agent: *'
            return page().replace(URL, url).encode()
        self.assertEqual(observe(url, ORIGIN, fetcher=fetcher, sleep=lambda _:None)[0].title,
                         'Ocean currents')

    def test_private_or_non_video_targets(self):
        for url in (URL+'?token=example', URL+'/../secret', URL+'#player', URL+'.mp4',
                    'https://127.0.0.1/watch/1', ORIGIN+'/articles/watch/2', ORIGIN):
            self.assertFalse(target(url))

    def test_landing_page_hint_policy_and_opt_out(self):
        from backend.mobster.video_watch import landing_target,DiscoveryLanding
        from backend.mobster.video_crawl_runner import open_web_target
        from backend.mobster.video_discovery_providers import _hints
        from backend.mobster.video_demand import discovery_candidates
        parent=ORIGIN+'/articles/ocean'
        child='https://new.example.org/programmes/one'
        self.assertFalse(target(parent,metadata_evidence=True))
        self.assertTrue(landing_target(parent))
        self.assertTrue(landing_target(ORIGIN))
        self.assertTrue(landing_target(ORIGIN+'/'))
        self.assertFalse(open_web_target('https://www.youtube.com/',discovery_landing=True))
        for invalid in (parent+'?token=x',parent+'#fragment',ORIGIN+'/articles/../secret',
                        ORIGIN+'/articles/movie.mp4','https://127.0.0.1/articles/ocean'):
            self.assertFalse(landing_target(invalid))
        hits=list(_hints([{'url':parent,'title':'Ocean currents'}],'url',public_web_pages=True))
        self.assertEqual(discovery_candidates('ocean currents',hits,expand=False),[])
        self.assertEqual(discovery_candidates('ocean currents',hits,expand=True),hits)
        source=page().replace(URL,parent)
        obj={'@type':'VideoObject','name':'Ocean currents','url':child,
             'embedUrl':'https://player.example.org/embed/123'}
        source += '<script type="application/ld+json">'+json.dumps(obj)+'</script>'
        def inspect(html):
            return observe(parent,ORIGIN,fetcher=lambda u,*args,**kwargs:
                b'User-agent: *' if u.endswith('/robots.txt') else html.encode(),
                sleep=lambda _:None,public_metadata=True)
        with self.assertRaises(DiscoveryLanding) as caught:
            inspect(source)
        self.assertIn(child,caught.exception.metadata_links)
        self.assertNotIn('https://player.example.org/embed/123',caught.exception.links)
        self.assertIsNone(inspect(source+'<meta name="robots" content="noindex">')[0])

    def test_archive_demand_recall_preserves_original_safe_query_contract(self):
        from urllib.parse import parse_qs, urlsplit
        from backend.mobster.video_search import archive_page
        phrase='independent animated short films'
        with patch('backend.mobster.video_search.read_json',
                   return_value={'response':{'docs':[],'numFound':0}}) as fetch:
            archive_page(None,phrase,0,20,discovery_recall=True)
            broad=parse_qs(urlsplit(fetch.call_args.args[1]).query)
            self.assertEqual(fetch.call_count,1)
            self.assertIn('mediatype:movies',broad['q'][0])
            self.assertIn('NOT access-restricted-item:true',broad['q'][0])
            self.assertIn('(title:"animated" AND title:"short" AND title:"films")',broad['q'][0])
            self.assertEqual(broad['q'][0].count(' OR '),3)
            self.assertNotIn('sort[]',broad)
            archive_page(None,phrase,0,20)
            strict=parse_qs(urlsplit(fetch.call_args.args[1]).query)
            self.assertNotIn(' OR ',strict['q'][0])
            self.assertIn('sort[]',strict)
            archive_page(None,'show name season 1 episode 6',0,20,discovery_recall=True)
            numbered=parse_qs(urlsplit(fetch.call_args.args[1]).query)
            self.assertNotIn(' OR ',numbered['q'][0])
            archive_page(None,'how do glaciers shape valleys',0,20,discovery_recall=True)
            question=parse_qs(urlsplit(fetch.call_args.args[1]).query)
            self.assertNotIn('title:"how"',question['q'][0])
            self.assertNotIn('title:"do"',question['q'][0])
            self.assertIn('title:"glaciers"',question['q'][0])
            self.assertIn('title:"valleys"',question['q'][0])
        candidate=row('Animated short films','https://archive.org/details/test',provider='candidate')
        self.assertTrue(rank(phrase,[candidate]))
        self.assertFalse(rank('independent animated short films',[row(
            'Football match','https://archive.org/details/other',provider='candidate')]))

    def test_public_embed_identity_hints_are_not_player_fetches(self):
        from backend.mobster.video_discovery_urls import canonical_public_embed_watch
        from backend.mobster.video_watch import DiscoveryLanding
        parent=ORIGIN+'/articles/ocean'
        youtube='https://www.youtube.com/watch?v=abcdefghijk'
        vimeo='https://vimeo.com/123456'
        for raw, expected in (
            ('https://www.youtube-nocookie.com/embed/abcdefghijk?rel=0&start=10',youtube),
            ('https://player.vimeo.com/video/123456?title=0&byline=0',vimeo)):
            self.assertEqual(canonical_public_embed_watch(raw),expected)
        for raw in (
            'https://player.vimeo.com/video/123456?h=private',
            'https://www.youtube.com/embed/abcdefghijk?token=private',
            'https://www.youtube.com/embed/abcdefghijk?list=playlist',
            'https://www.youtube.com/embed/abcdefghijk?rel=0&rel=1',
            'https://www.youtube.com.evil.example/embed/abcdefghijk',
            'https://unrelated.example.org/embed/123',
            'https://127.0.0.1/embed/abcdefghijk',
            'http://www.youtube.com/embed/abcdefghijk'):
            self.assertIsNone(canonical_public_embed_watch(raw))
        html='<iframe src="https://www.youtube-nocookie.com/embed/abcdefghijk?rel=0" title="Ocean currents"></iframe>'
        html+='<iframe rel="nofollow" src="https://www.youtube.com/embed/12345678901"></iframe>'
        html+='<iframe src="https://player.vimeo.com/video/222222?h=private"></iframe>'
        html+='<script type="application/ld+json">'+json.dumps({
            '@type':'VideoObject','name':'Ocean currents lecture',
            'embedUrl':'https://player.vimeo.com/video/123456?title=0'})+'</script>'
        calls=[]
        def inspect(source):
            def fetcher(u,*args,**kwargs):
                calls.append(u)
                return b'User-agent: *' if u.endswith('/robots.txt') else source.encode()
            return observe(parent,ORIGIN,fetcher=fetcher,sleep=lambda _:None,public_metadata=True)
        with self.assertRaises(DiscoveryLanding) as caught:
            inspect(html)
        self.assertEqual(set(caught.exception.links),{youtube,vimeo})
        self.assertEqual(caught.exception.metadata_links,{youtube,vimeo})
        self.assertEqual(calls,[ORIGIN+'/robots.txt',parent])
        self.assertIsNone(inspect(html+'<meta name="robots" content="noindex">')[0])
        private=html+'<script type="application/ld+json">'+json.dumps({
            '@type':'VideoObject','isAccessibleForFree':False})+'</script>'
        self.assertIsNone(inspect(private)[0])

    def test_web_provider_single_video_hints(self):
        from backend.mobster.video_discovery_providers import _hints
        canonical = 'https://www.youtube.com/watch?v=abcdefghijk'
        for url in (canonical, 'https://youtu.be/abcdefghijk?si=tracking',
                    'https://m.youtube.com/shorts/abcdefghijk'):
            rows = list(_hints([{'title': 'Example video', 'link': url}], 'link'))
            self.assertEqual([r['url'] for r in rows], [canonical])
        for url in (canonical+'&list=abc', canonical+'&token=private',
                    canonical+'&v=12345678901', 'https://youtube.com/results?search_query=test',
                    'https://www.youtube.com.evil.org/watch?v=abcdefghijk'):
            self.assertFalse(list(_hints([{'title': 'Example video', 'link': url}], 'link')))
        self.assertTrue(target(canonical))

    def test_google_structured_video_hint_routes_opaque_public_page_only(self):
        from backend.mobster.video_discovery_providers import google, _hints
        url = ORIGIN + '/programs/ocean-current'
        item = {'title':'Ocean currents','link':url,
                'pagemap':{'videoobject':[{'name':'Ocean currents','duration':'PT3M'}]}}
        self.assertEqual(list(_hints([item], 'link')), [])
        with patch.dict(os.environ, {'MOBSTER_GOOGLE_CX':'fixture','MOBSTER_GOOGLE_SEARCH_KEY':'fixture'}), \
             patch('backend.mobster.video_discovery_providers._request', return_value={'items':[item]}):
            rows = list(google('ocean currents'))
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]['_metadata_evidence'])
        self.assertEqual(rows[0]['url'], url)
        doc = list(_hints([dict(item,link=ORIGIN+'/articles/ocean')],'link',structured_video=True))
        self.assertEqual(len(doc),1)
        self.assertTrue(doc[0]['_landing_page_hint'])
        for invalid in (url+'?session=x', 'https://127.0.0.1/programs/ocean'):
            self.assertEqual(list(_hints([dict(item,link=invalid)], 'link', structured_video=True)), [])

    def test_public_listing_does_not_require_reuse_license(self):
        from backend.mobster.video_provider_admission import inspect_public_watch
        hit = {'url':URL, 'title':'Hint'}
        observed = lambda *_: (parse(page()),2)
        self.assertEqual(inspect_public_watch(hit, observer=observed), (None,None))
        record, rating = inspect_public_watch(hit, observer=observed, public_metadata=True)
        self.assertEqual(record[4], 'Ocean currents')
        self.assertEqual(rating, 'TV-G')
        self.assertEqual(inspect_public_watch(hit, observer=lambda *_:(None,2), public_metadata=True), (None,None))

    def test_automatic_watch_metadata_requires_explicit_video_license(self):
        from backend.mobster.video_provider_admission import verify_public_watch
        hit = {'url': URL, 'title': 'Untrusted provider title'}
        def verify(**changes):
            return verify_public_watch(hit, observer=lambda *_: (parse(page(**changes)), 2))
        self.assertIsNone(verify())
        self.assertIsNone(verify(license='https://creativecommons.org/licenses/by-nc/4.0/'))
        self.assertIsNone(verify(license='https://creativecommonsXorg/licenses/by/4X0/'))
        self.assertIsNone(verify(license='https://creativecommons.org.evil.example/licenses/by/4.0/'))
        self.assertIsNone(verify(license='https://creativecommons.org/licenses/by/4.0/',
                                 isAccessibleForFree=False))
        result = verify(license='https://creativecommons.org/licenses/by/4.0/')
        self.assertEqual(result[1], URL)
        self.assertEqual(result[4], 'Ocean currents')

    def test_watch_uncertainty_is_not_withdrawal(self):
        from backend.mobster.video_sitemap_crawler import PublisherHTTPError
        def check(html):
            def reader(url, *args, **kwargs):
                if url.endswith('/robots.txt'):
                    return b'User-agent: *'
                if isinstance(html, Exception):
                    raise html
                return html
            return observe(URL, ORIGIN, fetcher=reader, sleep=lambda _: None)
        for html in (b'<html>Temporary page</html>',
                     page().replace('video.other', 'website').encode(),
                     page(thumbnailUrl='https://cdn.example.org/logo.jpg').encode()):
            with self.assertRaisesRegex(ValueError, 'inconclusive'):
                check(html)
        for html in (page().encode()+b'<meta name="robots" content="noindex">',
                     page(isAccessibleForFree=False).encode(),
                     b'', PublisherHTTPError(410)):
            self.assertIsNone(check(html)[0])
        self.assertEqual(check(page().encode())[0].title, 'Ocean currents')

    def test_robots_denial_before_fetch(self):
        requests = []
        def deny(url, *args, **kwargs):
            requests.append(url)
            return b'User-agent: *\nDisallow: /watch/'
        self.assertIsNone(observe(URL, ORIGIN, fetcher=deny)[0])
        self.assertEqual(requests, [ORIGIN+'/robots.txt'])

    def test_same_origin_video_api_validates_type_and_robots(self):
        from backend.mobster.video_provider_admission import video_endpoint,verify_video_response
        endpoint = ORIGIN+'/oembed'
        registry = [{'endpoints':[{'schemes':[ORIGIN+'/watch/*'],'url':endpoint}]}]
        self.assertEqual(video_endpoint(URL,registry),endpoint)
        registry[0]['endpoints'][0]['url']='https://other.example.org/oembed'
        self.assertIsNone(video_endpoint(URL,registry))
        data = dict(type='video',version='1.0',title='Ocean currents',width=800,height=600,
                    thumbnail_url=ORIGIN+'/photo.jpg',html='<iframe></iframe>')
        def verify(robots=b'User-agent: *'):
            def fetcher(url,*args,**kwargs):
                if url.endswith('/robots.txt'):
                    return robots
                self.assertTrue(url.startswith(endpoint+'?'))
                return json.dumps(data).encode()
            return verify_video_response(URL,endpoint,fetcher=fetcher,sleeper=lambda _:None)
        self.assertEqual(verify()[4],'Ocean currents')
        self.assertIsNone(verify(b'User-agent: *\nDisallow: /oembed'))
        data['type']='rich'
        self.assertIsNone(verify())

    def test_explicit_schema_main_entity_without_og_or_duration(self):
        origin='https://unlisted-schema.example.org'
        url=origin+'/programme/ocean'
        video={'@type':'VideoObject','@id':url+'#video','name':'Ocean lecture',
               'thumbnailUrl':origin+'/cover.jpg','embedUrl':origin+'/player/one',
               'mainEntityOfPage':{'@id':url+'#webpage'}}
        def html(data,head=''):
            return head+'<script type="application/ld+json">'+json.dumps(data)+'</script>'
        def inspect(source,public=True):
            def get(u,*a,**kw):
                return b'User-agent: *' if u.endswith('/robots.txt') else source.encode()
            with patch('backend.mobster.video_provider_admission.publisher_video_registry',return_value=[]):
                return observe(url,origin,fetcher=get,sleep=lambda _:None,
                               public_metadata=public)[0]
        # Explicit mainEntityOfPage and exact publisher identity establish
        # primary video independently of a missing or generic OG type.
        result=inspect(html(video))
        self.assertEqual((result.title,result.duration,result.rating,result.metadata_endpoint),
                         ('Ocean lecture',None,None,url))
        generic='<meta property="og:type" content="website">'
        self.assertEqual(inspect(html(video,generic)).title,'Ocean lecture')
        with self.assertRaisesRegex(ValueError,'inconclusive'):
            inspect(html(video),public=False)
        detached={k:v for k,v in video.items() if k!='mainEntityOfPage'}
        graph={'@graph':[{'@type':'WebPage','@id':url+'#webpage','url':url,
                          'mainEntity':{'@id':video['@id']}},detached]}
        self.assertEqual(inspect(html(graph,generic)).title,'Ocean lecture')
        for invalid in (html(detached,generic),html(dict(video,mainEntityOfPage=origin+'/other')),
                        html(video,'<link rel="canonical" href="'+origin+'/other">'),
                        html(video,'<meta property="og:type" content="article">'),
                        html({'@graph':[video,dict(detached,name='Other video')]}),
                        html({'@graph':[video,{'@type':'Article','headline':'Article'}]})):
            with self.subTest(invalid=invalid),self.assertRaisesRegex(ValueError,'inconclusive'):
                inspect(invalid)
        for restricted in (html(dict(video,isAccessibleForFree=False)),
                           html({'@graph':[video,{'@type':'WebPage','url':url,'isAccessibleForFree':False}]}),
                           html(video,'<meta name="robots" content="noindex">')):
            self.assertIsNone(inspect(restricted))

    def test_permanent_move_is_only_a_public_crawl_nomination(self):
        from backend.mobster.video_sitemap_crawler import PublisherHTTPError
        from backend.mobster.video_watch import PermanentWatchMove
        destination='https://new.example.org/programmes/one'
        def check(status,location,public=True,robots=b'User-agent: *'):
            calls=[]
            def get(u,*args,**kwargs):
                calls.append(u)
                if u.endswith('/robots.txt'):
                    return robots
                raise PublisherHTTPError(status,location)
            try:
                result,_=observe(URL,ORIGIN,fetcher=get,sleep=lambda _:None,public_metadata=public)
            except PermanentWatchMove as error:
                result=tuple(error.links)
            self.assertEqual(calls,[ORIGIN+'/robots.txt',URL])
            return result
        self.assertEqual(check(308,destination),(destination,))
        self.assertEqual(check(301,'/programmes/one'),(ORIGIN+'/programmes/one',))
        for status,location,public in ((302,destination,True),(308,destination,False),
                (308,'https://127.0.0.1/programmes/one',True),
                (308,destination+'?token=secret',True),(308,URL,True)):
            self.assertIsNone(check(status,location,public))
        self.assertIsNone(check(308,'/programmes/one',robots=b'User-agent: *\nDisallow: /programmes/'))

    def test_independent_publisher_graph_and_registered_api_metadata(self):
        from backend.mobster.video_provider_admission import video_endpoint
        url = 'https://other.example.org/films/ocean-currents'
        origin = 'https://other.example.org'
        endpoint = origin+'/api/oembed.json'
        registry = [None, {'endpoints': [None, {'schemes': 7}]},
                    {'endpoints':[{'schemes':[origin+'/films/*'],'url':endpoint}]}]
        data = dict(type='video',version='1.0',title='Ocean currents',
                    width=800,height=600,thumbnail_url=origin+'/photo.jpg',
                    html='<iframe></iframe>')
        graph = (f'<link rel="canonical" href="{url}">'
                 '<meta property="og:type" content="video.other">'
                 '<meta property="og:title" content="Ocean currents">'
                 f'<meta property="og:image" content="{origin}/photo.jpg">'
                 f'<meta property="og:video" content="{origin}/player/1">')
        self.assertEqual(video_endpoint(url,registry), endpoint)
        self.assertIsNone(video_endpoint(origin+'/unmatched/1',registry))
        self.assertIsNone(video_endpoint(url+'?token=foo',registry))
        def check(html, robots=b'User-agent: *', public=True):
            calls = []
            def fetcher(u,*args,**kwargs):
                calls.append(u)
                if u.endswith('/robots.txt'):
                    return robots
                if u == url:
                    return html.encode()
                self.assertTrue(u.startswith(endpoint+'?'))
                return json.dumps(data).encode()
            with patch('backend.mobster.video_provider_admission.publisher_video_registry',
                       return_value=registry):
                result, _ = observe(url,origin,fetcher=fetcher,sleep=lambda _:None,
                                    public_metadata=public)
            return result,calls
        result,calls = check(graph)
        self.assertEqual((result.title,result.duration,result.rating,result.metadata_endpoint),
                         ('Ocean currents',None,None,url))
        self.assertEqual(calls,[origin+'/robots.txt',url])
        result,calls = check(f'<link rel="canonical" href="{url}">')
        self.assertEqual((result.title,result.metadata_endpoint),('Ocean currents',endpoint))
        self.assertEqual(len(calls),3)
        with self.assertRaisesRegex(ValueError,'inconclusive'):
            check(graph,public=False)
        for html in (graph.replace('video.other','article'),
                     graph+'<meta property="og:video" content="https://other.example.org/player/2">',
                     graph.replace(url,origin+'/films/different')):
            # Conflicting canonical or media evidence cannot become a graph result.
            parser = WatchPage(url)
            parser.feed(html)
            self.assertIsNone(parser.graph_observation())
        self.assertEqual(check(graph+'<meta name="robots" content="noindex">')[0],None)
        self.assertEqual(check(graph,robots=b'User-agent: *\nDisallow: /films/')[1],
                         [origin+'/robots.txt'])
        with self.assertRaisesRegex(ValueError,'inconclusive'):
            check(f'<link rel="canonical" href="{url}">',
                  robots=b'User-agent: *\nDisallow: /api/')
        data['type']='rich'
        with self.assertRaisesRegex(ValueError,'inconclusive'):
            check(f'<link rel="canonical" href="{url}">')

    def test_identifier_and_history_exclusion(self):
        for private in ('alice@example.org', 'phone 1234', 'my medical record',
                        'https://example.com', 'PASSWORD ocean', 'میرا پاسورڈ', 'ocean_567'):
            self.assertIsNone(keyword(private))
        for query in ('ocean currents', 'विज्ञान प्रयोग', 'کرکٹ', '料理'):
            self.assertEqual(len(keyword(query).split()), 1)
        with patch.dict(os.environ, {'MOBSTER_BRAVE_SEARCH_KEY':'unused'}, clear=True):
            self.assertEqual([p.name for p in providers()], ['sepia', 'archive'])

    def test_full_public_lookup_preserves_entity_and_episode(self):
        self.assertEqual(lookup_phrase('  Shah Rukh Khan '), 'shah rukh khan')
        self.assertEqual(lookup_phrase('Suits season 1 episode 6'), 'suits season 1 episode 6')
        self.assertIsNone(lookup_phrase('my patient record'))
        self.assertIsNone(lookup_phrase('alice@example.org'))
        self.assertIsNone(lookup_phrase('Suits season 1 5551234'))

    def test_season_only_discovery_preserves_privacy_boundary(self):
        self.assertEqual(public_words('Suits season 1'), ['suits'])
        self.assertEqual(public_words('Suits series 02'), ['suits'])
        self.assertEqual(public_words('Suits season 1 episode 6'), ['suits'])
        self.assertIsNone(public_words('my season 1'))
        self.assertIsNone(public_words('Suits season 1 5551234'))
        self.assertIsNone(public_words('alice@example.org season 1'))

    def test_keyless_general_web_discovery_uses_original_publisher_hints(self):
        from backend.mobster.video_discovery_providers import firecrawl
        response = {'success':True,'data':{'web':[
            {'url':'https://unseen.example.org/watch/lesson','title':'Ocean currents'},
            {'url':'https://second.example.org/videos/lecture','title':'Ocean lesson'},
            {'url':'https://third.example.org/programs/lecture','title':'Ocean lecture'},
            {'url':'https://unseen.example.org/articles/ocean','title':'Article'},
            {'url':'https://127.0.0.1/watch/private','title':'Private'}]}}
        with patch.dict(os.environ, {'MOBSTER_FREE_URL_DISCOVERY':'firecrawl'}, clear=True), \
             patch('backend.mobster.video_discovery_providers._request',return_value=response) as request:
            provider = next(p for p in providers() if p.name=='firecrawl')
            self.assertTrue(provider.web_hints)
            rows = list(provider.lookup('ocean currents'))
            self.assertEqual([r['url'] for r in rows],
                             ['https://unseen.example.org/watch/lesson','https://second.example.org/videos/lecture',
                              'https://third.example.org/programs/lecture',
                              'https://unseen.example.org/articles/ocean'])
            self.assertTrue(rows[3]['_landing_page_hint'])
            self.assertEqual(rows[3]['content_type'],'discovery_only')
            self.assertTrue(rows[2]['_web_page_hint'])
            self.assertNotIn('_metadata_evidence', rows[2])
            endpoint, headers, body = request.call_args.args
            self.assertEqual(endpoint,'https://api.firecrawl.dev/v2/search')
            self.assertEqual(headers,{'Content-Type':'application/json'})
            query=json.loads(body)
            self.assertEqual(query['query'],'ocean currents video')
            self.assertNotIn('scrapeOptions',query)
            self.assertNotIn('includeDomains',query)
            self.assertNotIn('excludeDomains',query)
        with patch.dict(os.environ,{},clear=True):
            self.assertNotIn('firecrawl',[p.name for p in providers()])

    def test_adaptive_general_web_diversity_uses_one_ordinary_filter_then_resets(self):
        def response(hosts):
            return {'success':True,'data':{'web':[
                {'url':'https://'+host+'/watch/item-'+str(i),'title':'Video lesson '+str(i)}
                for i,host in enumerate(hosts)]}}
        dominant = response(['www.unseen.example.org']*5)
        mixed = response(['newpublisher.example.net']*4)
        with patch.dict(os.environ, {'MOBSTER_FREE_URL_DISCOVERY':'firecrawl'}, clear=True), \
             patch('backend.mobster.video_discovery_providers._request',
                   side_effect=[dominant,mixed,dominant,dominant,mixed]) as request:
            provider = next(p for p in providers() if p.name=='firecrawl')
            self.assertEqual(provider.interval,60)
            queries=('ocean currents','ocean currents','art history','unseen tutorials','unseen tutorials')
            for q,size in zip(queries,(5,4,5,5,4)):
                self.assertEqual(len(list(provider.lookup(q))),size)
            self.assertEqual(request.call_count,5)
            bodies=[json.loads(c.args[2]) for c in request.call_args_list]
            self.assertNotIn('excludeDomains',bodies[0])
            self.assertEqual(bodies[1]['excludeDomains'],['unseen.example.org'])
            self.assertNotIn('excludeDomains',bodies[2])
            self.assertNotIn('excludeDomains',bodies[3])
            self.assertNotIn('excludeDomains',bodies[4]) # explicit publisher name
            self.assertEqual([b['query'] for b in bodies],[q+' video' for q in queries])
            self.assertTrue(all(c.args[1]=={'Content-Type':'application/json'} for c in request.call_args_list))
            self.assertTrue(all('includeDomains' not in b and 'scrapeOptions' not in b for b in bodies))

    def test_dominant_publisher_never_filters_an_unrelated_search(self):
        from backend.mobster.video_discovery_providers import AdaptiveFirecrawl
        lookup=AdaptiveFirecrawl()
        hits=[{'url':ORIGIN+'/watch/'+str(i)} for i in range(6)]
        with patch('backend.mobster.video_discovery_providers.firecrawl',return_value=hits) as source:
            lookup('ceramic pottery')
            self.assertNotIn('ceramic pottery',str(lookup.pending))
            lookup('weather forecasting')
            self.assertEqual(source.call_args.kwargs['exclude_domains'],())
            lookup('weather forecasting')
            self.assertEqual(source.call_args.kwargs['exclude_domains'],('media.example.org',))

    def test_adaptive_diversity_requires_distinct_dominant_hints_and_does_not_retry(self):
        from backend.mobster.video_discovery_providers import AdaptiveFirecrawl
        shared_url='https://publisher.example.org/watch/video'
        duplicate={'success':True,'data':{'web':[{'url':shared_url,'title':'Lesson'}]*5}}
        mixed={'success':True,'data':{'web':[
            {'url':'https://publisher'+str(i)+'.example.org/watch/video','title':'Lesson'}
            for i in range(5)]}}
        dominant={'success':True,'data':{'web':[
            {'url':'https://publisher.example.org/watch/video-'+str(i),'title':'Lesson'}
            for i in range(5)]}}
        lookup=AdaptiveFirecrawl()
        with patch('backend.mobster.video_discovery_providers._request',
                   side_effect=[duplicate,mixed,dominant,TimeoutError(),mixed]) as request:
            for q in ('ocean','guitar','forest'):
                lookup(q)
            with self.assertRaises(TimeoutError):
                lookup('forest')
            self.assertEqual(request.call_count,4)
            lookup('art history')
            bodies=[json.loads(c.args[2]) for c in request.call_args_list]
            self.assertTrue(all('excludeDomains' not in b for b in bodies[:3]))
            self.assertEqual(bodies[3]['excludeDomains'],['publisher.example.org'])
            self.assertNotIn('excludeDomains',bodies[4])

    def test_keyless_independent_index_grant_and_untrusted_hint_boundary(self):
        from urllib.parse import urlsplit, parse_qs
        from backend.mobster.video_discovery_providers import freeserp
        response={'ok':True,'index':'web','results':[
            {'url':'https://publisher.example.org/watch/film','title':'Ocean film',
             'snippet':'untrusted text','thumbnail_url':'https://publisher.example.org/preview.jpg'},
            {'url':'https://another.example.org/programs/film','title':'Ocean film'},
            {'url':'https://third.example.org/articles/film','title':'Ocean documentary article'},
            {'url':'https://127.0.0.1/watch/private','title':'Private'},
            {'url':'https://publisher.example.org/watch/film?token=private','title':'Tokenized'},
        ]}
        with patch.dict(os.environ, {}, clear=True):
            self.assertNotIn('freeserp',[p.name for p in providers()])
        with patch.dict(os.environ, {'MOBSTER_FREE_URL_DISCOVERY':'freeserp'}, clear=True), \
             patch('backend.mobster.video_discovery_providers._request',return_value=response) as request:
            provider=next(p for p in providers() if p.name=='freeserp')
            self.assertEqual(provider.interval,5)
            self.assertTrue(provider.web_hints)
            hits=list(provider.lookup('ocean currents'))
            self.assertEqual([h['url'] for h in hits],
                ['https://publisher.example.org/watch/film',
                 'https://another.example.org/programs/film',
                 'https://third.example.org/articles/film'])
            self.assertTrue(hits[1]['_web_page_hint'])
            self.assertTrue(hits[2]['_landing_page_hint'])
            self.assertEqual(hits[2]['content_type'],'discovery_only')
            self.assertIsNone(hits[0]['thumbnail_url'])
            self.assertNotIn('description',hits[0])
            self.assertEqual(request.call_count,1)
            url,headers=request.call_args.args
            self.assertEqual(urlsplit(url).hostname,'freeserp.ai')
            self.assertEqual(urlsplit(url).path,'/api.php')
            self.assertEqual(parse_qs(urlsplit(url).query),
                             {'index':['web'],'q':['ocean currents video'],'size':['12']})
            self.assertEqual(headers['X-Agent'],'MobsterVideoBot/1.0')
            self.assertNotIn('Authorization',headers)
        for invalid in ({'ok':False,'index':'web','results':[]},
                        {'ok':True,'index':'sites','results':[]},
                        {'ok':True,'index':'web','engine_fallback':True,'results':[]},
                        {'ok':True,'index':'web'},
                        {'ok':True,'index':'web','results':[{}]*21}):
            with patch('backend.mobster.video_discovery_providers._request',return_value=invalid):
                with self.assertRaises(ValueError):
                    list(freeserp('ocean'))

    def test_tavily_deployed_key_requires_grant_and_keeps_basic_search(self):
        from backend.mobster.video_discovery_providers import tavily
        from backend.mobster import video_discovery_providers as adapters
        with patch.dict(os.environ, {'MOBSTER_TAVILY_API_KEY':'fixture'}, clear=True):
            self.assertEqual([p.name for p in providers()], ['sepia', 'archive'])
        with patch.dict(os.environ, {'MOBSTER_TAVILY_API_KEY':'fixture',
                                    'MOBSTER_FREE_URL_DISCOVERY':'tavily'}, clear=True):
            self.assertIn('tavily', [p.name for p in providers()])
            usage = {'account': {'current_plan':'Researcher', 'plan_usage':10,
                                 'plan_limit':1000, 'paygo_usage':0, 'paygo_limit':0},
                     'key': {'usage':10, 'limit':100}}
            with patch.object(adapters, '_request', side_effect=[usage, {'results':[]}]) as request:
                self.assertEqual(list(tavily('ocean')), [])
                self.assertEqual(request.call_args_list[0].args[0], 'https://api.tavily.com/usage')
                self.assertEqual(request.call_args.args[1]['Authorization'], 'Bearer fixture')
                body=json.loads(request.call_args.args[2])
                self.assertEqual(body['search_depth'], 'basic')
                self.assertFalse(body['auto_parameters'])
            for changes in ({'paygo_limit':None}, {'paygo_limit':100},
                            {'plan_usage':999}, {'current_plan':'Bootstrap'}):
                denied = {**usage, 'account': {**usage['account'], **changes}}
                with patch.object(adapters, '_request', return_value=denied) as request:
                    with self.assertRaises(ValueError):
                        tavily('ocean')
                    self.assertEqual(request.call_count, 1)
            with patch.object(adapters, '_request', return_value={**usage, 'key':{'usage':10,'limit':10}}) as request:
                with self.assertRaises(ValueError):
                    tavily('ocean')
                self.assertEqual(request.call_count, 1)
        with patch.dict(os.environ, {'MOBSTER_TAVILY_API_KEY':'fixture',
                                    'MOBSTER_TAVILY_KEY':'different',
                                    'MOBSTER_FREE_URL_DISCOVERY':'tavily'}, clear=True):
            self.assertNotIn('tavily', [p.name for p in providers()])

    def test_format_and_language_variants(self):
        cases = [('ocean interviews', 'Ocean interview'),
                 ('camera tutorials in hindi', 'Camera ट्यूटोरियल हिंदी')]
        for query, title in cases:
            self.assertTrue(rank(query, [row(title, URL, provider='fixture')]))

    def test_intent_not_overridden_by_semantics(self):
        candidate = row('Ocean trailer', URL, provider='fixture')
        self.assertFalse(rank('Ocean full movie', [candidate], semantic_keys=[identity(URL)]))
        self.assertTrue(insufficient('Ocean', [candidate]*10))


@unittest.skipUnless(psycopg is not None and (native_available() or pgserver is not None),
                     'requires psycopg and native PostgreSQL or pgserver')
class DurableTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.pg = (NativePostgres(cls.temp.name) if native_available()
                  else pgserver.get_server(cls.temp.name))
        cls.addClassCleanup(cls.pg.cleanup)
        with cls.connect() as db:
            apply_migrations(db)
            assert not apply_migrations(db)
            assert migration_status(db)['ready']

    @classmethod
    def connect(cls):
        return psycopg.connect(cls.pg.get_uri())

    def setUp(self):
        with self.connect() as db:
            db.execute("""TRUNCATE mobster_video_crawl_source, mobster_video_demand,
                mobster_video_provider_budget, mobster_video_search_document CASCADE""")
            db.execute("""INSERT INTO mobster_video_crawl_source
                (origin,enabled,watch_allowed,editorial_ratings) VALUES (%s,true,true,true)""", (ORIGIN,))
        self.calls = []
        def lookup(term):
            self.calls.append(term)
            return [row('Ocean currents', URL, provider='fixture')]*2
        def fail(term):
            raise TimeoutError()
        self.service = Discovery(self.connect, b'x'*32,
            [Provider('ok', lookup, 10), Provider('fail', fail, 10)])
        self.addCleanup(self.service.workers.shutdown)
        self.addCleanup(self.service.network.shutdown)
        self.addCleanup(self.service.watch_pool.shutdown)

    def search(self, query='ocean currents', *, live_wait=False, **params):
        api = SearchGateway(None, enabled=True, safe_only=True, public_index=self.service.public_index, index_connection_factory=self.connect,
                            cursor_secret=b'x'*32, discovery=self.service,live_wait=live_wait)
        status = []
        body = api(dict(PATH_INFO='/search', REQUEST_METHOD='GET', QUERY_STRING=urlencode(dict(q=query, **params))),
                   lambda code, headers: status.append(code))
        self.assertEqual(status, ['200 OK'])
        return json.loads(body[0])

    def test_fast_provider_completion_keeps_android_polling_for_pending_publisher(self):
        with patch.object(self.service,'start'):
            first=self.search(live_wait=True)
            self.assertEqual((first['discovery'],first['results']),('discovering',[]))
            self.assertTrue(run_one(self.connect,lambda *_:(parse(page()),2)))
            polled=self.search(live_wait=True)
            self.assertEqual(polled['discovery'],'partial')
            self.assertEqual([r['url'] for r in polled['results']],[URL])
            self.assertEqual(len(self.calls),1)

    def test_external_schedule_shares_global_hourly_budget(self):
        other = Discovery(self.connect, b'x'*32, [])
        self.addCleanup(other.close)
        with patch.object(self.service, 'start') as first, patch.object(other, 'start') as second:
            self.assertTrue(self.service.schedule_maintenance())
            self.assertTrue(self.service.wake.is_set())
            self.assertFalse(other.schedule_maintenance())
            self.assertFalse(other.wake.is_set())
            first.assert_called_once_with()
            second.assert_not_called()
            with self.connect() as db:
                self.assertTrue(db.execute("""SELECT next_at > now() FROM mobster_video_provider_budget
                    WHERE provider='scheduled-video-maintenance'""").fetchone()[0])
                db.execute("""UPDATE mobster_video_provider_budget SET next_at=now()-interval '1 second'
                    WHERE provider='scheduled-video-maintenance'""")
            self.assertTrue(other.schedule_maintenance())
            second.assert_called_once_with()

    def test_uncommitted_lookup_coalesces_and_rollback_releases_reservation(self):
        with self.connect() as first:
            ticket=self.service.consider(first,'ocean currents',[])[1]
            self.assertIsNotNone(ticket)
            with self.connect() as second:
                self.assertEqual(self.service.consider(second,'  OCEAN  currents ',[]),('discovering',None))
                self.assertIsNotNone(self.service.consider(second,'forest wildlife',[])[1])
            first.rollback()
        with self.connect() as retry:
            self.assertIsNotNone(self.service.consider(retry,'ocean currents',[])[1])

    def test_concurrent_demand_and_safety_lifecycle(self):
        def consider(q):
            with self.connect() as db:
                return self.service.consider(db, q, [])[1]
        with ThreadPoolExecutor(6) as pool:
            tickets = list(filter(None, pool.map(consider, ['ocean currents','  OCEAN   currents ']*3)))
        self.assertEqual(len(tickets), 1)
        self.service.discover(*tickets[0])
        self.assertEqual(len(self.calls), 1)
        with patch.object(self.service, 'start'):
            self.assertEqual(self.search()['discovery'], 'discovering')
            self.assertFalse(self.search()['results'])
            self.assertTrue(run_one(self.connect, lambda *_: (parse(page()), 2)))
            first = self.search()
            self.assertEqual(len(first['results']), 1)
            self.assertEqual(first['discovery'], 'partial')
            self.assertTrue(first['partial'])
            self.assertEqual(first['results'][0]['playback_policy'], 'source_page_only')
            self.assertEqual(self.search(kind='suggest')['results'][0]['url'], URL)
            with self.connect() as db:
                self.assertEqual(coverage(db)['general'], 1)
                db.execute('UPDATE mobster_video_crawl_source SET editorial_ratings=false')
                self.assertEqual(coverage(db)['general'], 0)
            self.assertFalse(self.search()['results'])
            with self.connect() as db:
                db.execute('UPDATE mobster_video_crawl_source SET editorial_ratings=true')
                db.execute("UPDATE mobster_video_search_document SET title='Changed'")
                self.assertEqual(coverage(db)['general'], 0)

    def test_peer_renewal_preserves_expiry_on_failure_and_respects_cooldown(self):
        from backend.mobster.video_provider_admission import persist_peer, refresh_peer_once
        uid = '7a7a7a7a-1234-4123-8123-123456789abc'
        origin = 'https://renewal.example.org'
        url = origin+'/videos/watch/'+uid
        record = (identity(url), url, origin+'/api/v1/videos/'+uid, 'renewal.example.org',
                  'Ocean currents', origin+'/thumbnail.jpg', 180, None, None, None)
        with self.connect() as db:
            self.assertTrue(persist_peer(db, record))
            expiry, = db.execute("""UPDATE mobster_video_search_safety_review
                SET expires_at=now()+interval '1 hour' WHERE canonical_key=%s
                RETURNING expires_at""", (record[0],)).fetchone()
        calls = []
        self.assertFalse(refresh_peer_once(self.connect, verifier=lambda h: calls.append(h)))
        with self.connect() as db:
            self.assertEqual(db.execute("""SELECT expires_at FROM mobster_video_search_safety_review
                WHERE canonical_key=%s""", (record[0],)).fetchone(), (expiry,))
        self.assertFalse(refresh_peer_once(self.connect, verifier=lambda h: calls.append(h)))
        self.assertEqual(len(calls), 1)
        with self.connect() as db:
            db.execute("UPDATE mobster_video_provider_budget SET next_at=now()-interval '1 minute'")
        self.assertTrue(refresh_peer_once(self.connect, verifier=lambda _: record))
        with self.connect() as db:
            self.assertTrue(db.execute("""SELECT expires_at>%s FROM mobster_video_search_safety_review
                WHERE canonical_key=%s""", (expiry, record[0])).fetchone()[0])
            self.assertEqual(coverage(db)['general'], 1)

    def test_strict_web_admission_requires_two_signals_and_preserves_blocks(self):
        from backend.mobster.video_provider_admission import (inspect_public_watch,
            persist_screened_watch, eligible_web_screening)
        url = 'https://strict.example.org/watch/1'
        html = page(license='https://creativecommons.org/licenses/by/4.0/').replace(ORIGIN, 'https://strict.example.org')
        parser = WatchPage(url)
        parser.feed(html)
        record, rating = inspect_public_watch({'url': url}, observer=lambda *_: (parser.observation(), 2))
        self.assertEqual(rating, 'TV-G')
        self.assertIsNotNone(record)
        for provider, value in [('tavily', 'G'), ('unknown', 'TV-G'), ('google', None), ('brave', 'PG')]:
            self.assertFalse(eligible_web_screening(provider, value))
        with self.connect() as db:
            self.assertFalse(persist_screened_watch(db, record, provider='tavily', rating=rating))
            self.assertTrue(persist_screened_watch(db, record, provider='google', rating=rating))
            self.assertEqual(coverage(db)['general'], 1)
            stamp = db.execute('SELECT observed_at FROM mobster_video_search_document WHERE canonical_key=%s',
                               (record[0],)).fetchone()[0]
            apply_reviews(db, [dict(canonical_key=record[0], observed_at=stamp.isoformat(),
                                    classification='blocked')], source='test')
            self.assertFalse(persist_screened_watch(db, record, provider='brave', rating=rating))
            self.assertEqual(coverage(db)['general'], 0)

    def test_automatic_public_index_does_not_grant_general_visibility(self):
        from backend.mobster.video_provider_admission import verify_public_watch, persist_public_watch
        url = 'https://new.example.org/watch/1'
        html = page(license='https://creativecommons.org/licenses/by/4.0/').replace(ORIGIN, 'https://new.example.org')
        parser = WatchPage(url)
        parser.feed(html)
        record = verify_public_watch({'url': url}, observer=lambda *_: (parser.observation(), 2))
        self.assertIsNotNone(record)
        with self.connect() as db:
            self.assertTrue(persist_public_watch(db, record))
            self.assertEqual(db.execute('SELECT count(*) FROM mobster_video_crawl_source WHERE origin=%s',
                                        ('https://new.example.org',)).fetchone(), (0,))
            self.assertEqual(coverage(db)['general'], 0)
            self.assertEqual(coverage(db)['unknown'], 1)
            stamp = db.execute('SELECT observed_at FROM mobster_video_search_document WHERE canonical_key=%s',
                               (record[0],)).fetchone()[0]
            apply_reviews(db, [dict(canonical_key=record[0], observed_at=stamp.isoformat(),
                                    classification='blocked')], source='test')
            self.assertFalse(persist_public_watch(db, record))

    def test_web_discovery_nominates_new_public_origins(self):
        url = 'https://new.example.org/watch/1'
        hit = row('Ocean currents', url, provider='candidate')
        self.service.sources = (Provider('arbitrary-web-index', lambda _: [hit], 10, web_hints=True),)
        with self.connect() as db:
            ticket = self.service.consider(db, 'ocean currents', [])[1]
        with patch('backend.mobster.video_provider_admission.inspect_public_watch',
                   return_value=(None, None)):
            self.assertEqual(self.service.discover(*ticket), 'partial')
        with self.connect() as db:
            self.assertEqual(db.execute(
                "SELECT enabled,watch_allowed,editorial_ratings,discovery_source "
                "FROM mobster_video_crawl_source WHERE origin=%s", ('https://new.example.org',)
            ).fetchone(), (True,True,False,'open-web'))
            self.assertEqual(db.execute(
                "SELECT watch_url FROM mobster_video_watch_job WHERE origin=%s", ('https://new.example.org',)
            ).fetchone(), (url,))

    def test_structured_google_demand_public_path_and_no_editorial_trust(self):
        from backend.mobster.video_discovery_providers import _hints
        url = 'https://new.example.org/programs/ocean-current'
        item = {'title':'Ocean currents','link':url,'pagemap':{'videoobject':[
            {'name':'Ocean currents','duration':'PT3M'}]}}
        self.service.public_index = True
        self.service.sources = (Provider('google', lambda _:list(_hints(
            [item], 'link', structured_video=True)),10, web_hints=True),)
        html = page().replace(URL,url).replace(ORIGIN,'https://new.example.org')
        parser = WatchPage(url)
        parser.feed(html)
        observation = parser.observation()
        self.assertIsNotNone(observation)
        self.assertIsNone(observation.open_license)
        with self.connect() as db:
            ticket = self.service.consider(db,'ocean currents',[])[1]
        with patch.dict(os.environ, {'MOBSTER_WEB_STRICT_ADMISSION':'false'}), \
             patch('backend.mobster.video_provider_admission.inspect_public_watch') as direct:
            self.assertEqual(self.service.discover(*ticket), 'partial')
            direct.assert_not_called()
        with self.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM mobster_video_search_document").fetchone(),(0,))
        from unittest.mock import Mock
        observer = Mock(return_value=(observation,2))
        self.assertTrue(run_one(self.connect, observer))
        observer.assert_called_once_with(url,'https://new.example.org')
        with self.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM mobster_public_video_search_document WHERE watch_url=%s",(url,)).fetchone(),(1,))
            self.assertEqual(db.execute("SELECT count(*) FROM mobster_general_video_search_document WHERE watch_url=%s",(url,)).fetchone(),(0,))
            self.assertEqual(db.execute("SELECT enabled,watch_allowed,editorial_ratings FROM mobster_video_crawl_source WHERE origin=%s",('https://new.example.org',)).fetchone(),(True,True,False))
            self.assertEqual(db.execute("SELECT watch_url FROM mobster_video_watch_job WHERE watch_url=%s",(url,)).fetchone(),(url,))

    def test_publisher_check_starts_while_web_lookup_is_pending(self):
        checking = threading.Event()
        def api_check(hit):
            checking.set()
            return None
        observed = []
        def web_lookup(_):
            observed.append(checking.wait(2))
            return []
        hit = row('Ocean currents','https://archive.org/details/ocean-currents',provider='archive')
        self.service.sources = (Provider('archive',lambda _:[hit],10),
                                Provider('web',web_lookup,10,web_hints=True))
        with self.connect() as db:
            ticket = self.service.consider(db,'ocean currents',[])[1]
        with patch('backend.mobster.video_provider_admission.verify_archive',side_effect=api_check):
            self.service.discover(*ticket)
        self.assertEqual(observed,[True])
        with self.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM mobster_video_search_document').fetchone(), (0,))

    def test_public_metadata_indexing_counts_as_discovery_progress(self):
        url = 'https://archive.org/details/ocean-currents'
        hit = row('Ocean currents', url, provider='archive')
        record = (identity(url), url, url, 'archive.org', 'Ocean currents',
                  'https://archive.org/services/img/ocean-currents',
                  180, None, None, None)
        self.service.sources = (Provider('archive', lambda _: [hit], 10),)
        with self.connect() as db:
            ticket = self.service.consider(db, 'ocean currents', [])[1]
        with patch('backend.mobster.video_provider_admission.verify_archive', return_value=record):
            self.assertEqual(self.service.discover(*ticket), 'partial')
        with self.connect() as db:
            self.assertEqual(db.execute('SELECT state FROM mobster_video_demand').fetchone(), ('partial',))
            self.assertEqual(db.execute('SELECT count(*) FROM mobster_public_video_search_document').fetchone(), (1,))
            self.assertEqual(db.execute('SELECT count(*) FROM mobster_general_video_search_document').fetchone(), (0,))
            self.assertEqual(db.execute('SELECT count(*) FROM mobster_video_watch_job').fetchone(), (0,))

    def test_demand_renewal_is_fenced_and_expiry_returns_explicit_state(self):
        with self.connect() as db:
            ticket = self.service.consider(db, 'ocean currents', [])[1]
            key, generation, query = ticket
            db.execute("UPDATE mobster_video_demand SET expires_at=now()+interval '1 second'")
        self.assertTrue(self.service.renew(key, generation))
        with self.connect() as db:
            self.assertTrue(db.execute(
                "SELECT expires_at>now()+interval '60 seconds' FROM mobster_video_demand"
            ).fetchone()[0])
            db.execute("UPDATE mobster_video_demand SET expires_at=now()-interval '1 second'")
        self.assertFalse(self.service.renew(key, generation))
        with self.connect() as db:
            replacement = self.service.consider(db, query, [])[1]
        self.assertNotEqual(replacement[1], generation)
        self.assertFalse(self.service.renew(key, generation))
        self.assertTrue(self.service.renew(key, replacement[1]))

    def test_successful_provider_without_candidates_is_limited(self):
        self.service.sources = (Provider('empty', lambda _: [], 10),)
        with self.connect() as db:
            ticket = self.service.consider(db, 'ocean currents', [])[1]
        self.service.discover(*ticket)
        with self.connect() as db:
            self.assertEqual(db.execute('SELECT state FROM mobster_video_demand').fetchone(), ('limited',))
            self.assertEqual(coverage(db)['general'], 0)

    def test_existing_index_discovers_new_origins_automatically(self):
        from backend.mobster.video_crawl_runner import nominate_indexed_origins
        from backend.mobster.crawled_video_snapshot import import_snapshot
        from datetime import datetime, timezone
        fresh = 'https://fresh.example.org'
        disabled = 'https://disabled.example.org'
        stamp = datetime.now(timezone.utc)
        with self.connect() as db:
            register(db, disabled, watch=True)
            db.execute("UPDATE mobster_video_crawl_source SET enabled=false WHERE origin=%s",
                       (disabled,))
            docs = []
            for origin in (fresh, disabled, ORIGIN):
                url = origin + '/watch/2'
                docs.append((identity(url), url, url, origin[8:], 'Ocean currents',
                             origin+'/picture.jpg', 180, None, None, None, stamp))
            import_snapshot(db, docs)
            self.assertEqual(nominate_indexed_origins(db), 1)
            self.assertEqual(nominate_indexed_origins(db), 0)
            self.assertEqual(db.execute(
                "SELECT enabled,watch_allowed,editorial_ratings,discovery_source "
                "FROM mobster_video_crawl_source WHERE origin=%s",(fresh,)
            ).fetchone(),(True,True,False,'open-web'))
            self.assertFalse(db.execute(
                "SELECT enabled FROM mobster_video_crawl_source WHERE origin=%s",(disabled,)
            ).fetchone()[0])

    def test_open_web_origin_nomination_preserves_operator_decisions(self):
        from backend.mobster.video_crawl_runner import nominate_open_web
        fresh = 'https://fresh.example.org'
        disabled = 'https://disabled.example.org'
        with self.connect() as db:
            register(db, disabled, watch=True)
            db.execute("UPDATE mobster_video_crawl_source SET enabled=false WHERE origin=%s",
                       (disabled,))
            urls = [fresh+'/watch/1', fresh+'/watch/2', disabled+'/watch/1', URL,
                    'https://www.youtube.com/watch?v=abcdefghijk',
                    'https://127.0.0.1/watch/1']
            self.assertEqual(nominate_open_web(db, urls), 1)
            self.assertEqual(nominate_open_web(db, urls), 0)
            actual = {origin: (enabled, watch, editorial, source)
                      for origin, enabled, watch, editorial, source in db.execute(
                "SELECT origin,enabled,watch_allowed,editorial_ratings,discovery_source FROM mobster_video_crawl_source")}
            self.assertEqual(actual, {
                ORIGIN: (True, True, True, 'operator'),
                disabled: (False, True, False, 'operator'),
                fresh: (True, True, False, 'open-web')})
            self.assertEqual(enqueue(db, [fresh+'/watch/1', disabled+'/watch/1'], 0), 1)
            self.assertEqual(coverage(db)['general'], 0)

    def test_natural_question_topic_matches_retrieval_and_ranking(self):
        from backend.mobster.video_search import topic_query
        from backend.mobster.video_index import search_index
        from backend.mobster.video_provider_admission import persist_public_watch
        query='how do glaciers shape valleys'
        self.service.public_index=True
        self.assertEqual(topic_query(query),'glaciers shape valleys')
        self.assertEqual(topic_query('How do you do'),'How do you do')
        self.assertEqual(topic_query('how do glaciers shape valleys 2025'),'how do glaciers shape valleys 2025')
        origin='https://public.example.org'
        names=('How do resident opinions shape community programs',
               'Glaciers shape valleys','How do glaciers shape valleys','Glacier processes')
        with self.connect() as db:
            for i,title in enumerate(names):
                url=origin+'/watch/'+str(i)
                description='How glaciers shape valleys over time' if i==3 else None
                record=(identity(url),url,url,'public.example.org',title,
                        origin+'/cover.jpg',180,None,None,None,description)
                persist_public_watch(db,record)
            rows,_=search_index(db,query,0,10,public_index=True)
            ranked=rank(query,rows)
            self.assertEqual(ranked[0]['title'],names[2])
            self.assertEqual({r['title'] for r in ranked},set(names[1:]))
        self.assertFalse(rank(query,[row(names[0],origin+'/watch/0',provider='candidate')]))
        with patch.object(self.service,'start'):
            result=self.search(query)
            self.assertEqual({r['title'] for r in result['results']},set(names[1:]))

    def test_public_metadata_search_without_positive_review(self):
        from backend.mobster.video_index import search_index
        from backend.mobster.crawled_video_snapshot import import_snapshot
        from datetime import datetime, timezone
        origin = 'https://public.example.org'
        url = origin + '/watch/1'
        stamp = datetime.now(timezone.utc)
        with self.connect() as db:
            import_snapshot(db, [(identity(url), url, url, 'public.example.org',
                                  'Ocean currents', origin+'/picture.jpg', 180,
                                  None, None, None, stamp)])
            rows, _ = search_index(db, 'ocean currents', 0, 10, public_index=True)
            self.assertEqual([r['url'] for r in rows], [url])
            self.assertEqual(search_index(db, 'ocean currents', 0, 10, safe_only=True)[0], [])
            self.assertEqual(coverage(db)['general'], 0)
            register(db, origin, watch=True)
            db.execute("UPDATE mobster_video_crawl_source SET enabled=false WHERE origin=%s", (origin,))
            self.assertEqual(search_index(db, 'ocean currents', 0, 10, public_index=True)[0], [])
            db.execute("UPDATE mobster_video_crawl_source SET enabled=true WHERE origin=%s", (origin,))
            apply_reviews(db, [dict(canonical_key=identity(url), observed_at=stamp.isoformat(),
                                    classification='blocked')], source='test')
            self.assertEqual(search_index(db, 'ocean currents', 0, 10, public_index=True)[0], [])

    def test_readiness_tracks_existing_validation_without_exposing_urls(self):
        from backend.mobster.video_safety_review import admission_readiness
        from backend.mobster.crawled_video_snapshot import import_snapshot
        from datetime import datetime, timezone
        with self.connect() as db:
            import_snapshot(db, [(identity(URL), URL, URL, 'media.example.org',
                                  'Ocean currents', ORIGIN+'/picture.jpg', 180,
                                  None, None, None, datetime.now(timezone.utc))])
            self.assertEqual(admission_readiness(db)['validation_not_queued'], 1)
            enqueue(db, [URL], 2)
            self.assertEqual(admission_readiness(db)['awaiting_valid_evidence'], 1)
            finish(db, claim(db), parse(page()), 2)
            report = admission_readiness(db)
            self.assertEqual(report['visible'], 1)
            self.assertEqual(sum(report.values()), 1)
            db.execute("UPDATE mobster_video_crawl_source SET editorial_ratings=false")
            self.assertEqual(admission_readiness(db)['editorial_grant_missing'], 1)

    def test_verified_api_backfill_waits_for_revisit_and_never_defers_existing_work(self):
        from backend.mobster.video_frontier import enqueue_indexed
        from backend.mobster.video_provider_admission import persist_public_watch
        with self.connect() as db:
            record=(identity(URL),URL,ORIGIN+'/api/1',ORIGIN[8:],'Ocean currents',
                    ORIGIN+'/cover.jpg',180,None,None,None)
            self.assertTrue(persist_public_watch(db,record))
            self.assertEqual(enqueue_indexed(db),0)
            self.assertIsNone(claim(db,public_metadata=True))
            self.assertEqual(db.execute("""SELECT due=observed_at+interval '1 day',outcome
                FROM mobster_video_watch_job JOIN mobster_video_search_document USING(watch_url)""").fetchone(),
                (True,'review'))
            db.execute('UPDATE mobster_video_watch_job SET due=now()')
            self.assertTrue(persist_public_watch(db,record))
            self.assertEqual(enqueue(db,[URL],2),1)
            self.assertEqual(claim(db,public_metadata=True)[0],URL)

    def test_snapshot_backfill_fair_and_requires_origin_grants(self):
        from backend.mobster.video_frontier import enqueue_indexed
        from backend.mobster.crawled_video_snapshot import import_snapshot
        from datetime import datetime, timezone
        second = 'https://second.example.org'
        disabled = 'https://disabled.example.org'
        unknown = 'https://unknown.example.org'
        stamp = datetime.now(timezone.utc)
        def record(origin, suffix):
            url = origin + '/watch/' + str(suffix)
            return (identity(url), url, url, origin[8:], 'Ocean currents',
                    origin+'/picture.jpg', 180, None, None, None, stamp)
        with self.connect() as db:
            register(db, second, watch=True, ratings=True)
            register(db, disabled, watch=True)
            db.execute("UPDATE mobster_video_crawl_source SET enabled=false WHERE origin=%s",
                       (disabled,))
            docs = [record(ORIGIN, i) for i in range(40)]
            docs += [record(origin, 1) for origin in (second, disabled, unknown)]
            import_snapshot(db, docs)
            self.assertEqual(enqueue_indexed(db), 24)
            origins = dict(db.execute("SELECT origin,count(*) FROM mobster_video_watch_job GROUP BY origin"))
            self.assertEqual(origins, {ORIGIN:23, second:1})
            self.assertEqual(coverage(db)['general'], 0)
            self.assertEqual(enqueue_indexed(db), 17)
            self.assertEqual(enqueue_indexed(db), 0)
            self.assertEqual(coverage(db)['general'], 0)

    def test_indexed_metadata_backfills_nonstandard_video_url(self):
        from backend.mobster.video_frontier import enqueue_indexed
        from backend.mobster.crawled_video_snapshot import import_snapshot
        from datetime import datetime, timezone
        url = ORIGIN+'/programs/ocean-current'
        with self.connect() as db:
            self.assertEqual(enqueue(db, [url], 2), 0)
            import_snapshot(db, [(identity(url), url, url, ORIGIN[8:], 'Ocean currents',
                                  ORIGIN+'/picture.jpg', 180, None, None, None,
                                  datetime.now(timezone.utc))])
            self.assertEqual(enqueue_indexed(db), 1)
            self.assertEqual(db.execute("SELECT watch_url FROM mobster_video_watch_job").fetchone(), (url,))

    def test_existing_origins_do_not_starve_new_discovery(self):
        from backend.mobster.video_crawl_runner import nominate_open_web
        origins = ['https://fixture'+str(i)+'.example.org' for i in range(18)]
        urls = [origin+'/watch/one' for origin in origins]
        with self.connect() as db:
            for origin in origins[:9]:
                register(db, origin, watch=True)
            db.execute("UPDATE mobster_video_crawl_source SET enabled=false WHERE origin=%s",
                       (origins[0],))
            self.assertEqual(nominate_open_web(db, urls), 8)
            self.assertEqual(nominate_open_web(db, urls), 1)
            self.assertEqual(nominate_open_web(db, urls), 0)
            self.assertFalse(db.execute("SELECT enabled FROM mobster_video_crawl_source WHERE origin=%s",
                                        (origins[0],)).fetchone()[0])

    def test_unregistered_hints_do_not_starve_watch_queue(self):
        urls = ['https://unregistered.example.org/watch/'+str(i) for i in range(30)]
        with self.connect() as db:
            self.assertEqual(enqueue(db, [*urls, URL], 2), 1)
            self.assertEqual(db.execute("SELECT watch_url FROM mobster_video_watch_job").fetchone(), (URL,))

    def test_watch_queue_preserves_ranked_candidate_limit(self):
        urls = [ORIGIN+'/watch/'+str(i) for i in range(100, 130)]
        urls.reverse()
        with self.connect() as db:
            self.assertEqual(enqueue(db, [URL+'?token=x', urls[0], *urls], 2), 24)
            actual = {url for url, in db.execute("SELECT watch_url FROM mobster_video_watch_job")}
            self.assertEqual(actual, set(urls[:24]))

    def test_crash_recovery_fencing_backoff_and_withdrawal(self):
        with self.connect() as db:
            self.assertEqual(enqueue(db, [URL,URL,'https://other.example.org/watch/1'], 2), 1)
            old = claim(db)
        with self.connect() as db:
            self.assertIsNone(claim(db))
            db.execute("UPDATE mobster_video_watch_job SET lease_until=now()-interval '1 minute'")
            db.execute("UPDATE mobster_video_crawl_source SET watch_after=now()")
            new = claim(db)
            self.assertFalse(finish(db, old, parse(page()), 2))
            self.assertTrue(finish(db, new, parse(page()), 2))
            self.assertEqual(coverage(db)['general'], 1)
        with self.connect() as db:
            db.execute('UPDATE mobster_video_watch_job SET priority=2,due=now() WHERE watch_url=%s',(URL,))
            db.execute('UPDATE mobster_video_crawl_source SET watch_after=now()')
            self.assertTrue(finish(db, claim(db), None, 2))
            self.assertEqual(coverage(db)['general'], 0)
            db.execute('UPDATE mobster_video_crawl_source SET watch_after=now()')
            self.assertTrue(finish(db, claim(db), None, 2, failed=True))
            self.assertEqual(db.execute("""SELECT failures,due>=now()+interval '120 seconds'
                FROM mobster_video_watch_job WHERE outcome='retry'""").fetchone(),(1,True))

    def test_private_input_does_not_create_a_demand_or_provider_call(self):
        with patch.object(self.service, 'start'):
            self.assertEqual(self.search('my patient record')['discovery'], 'limited')
        with self.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM mobster_video_demand').fetchone(), (0,))
        self.assertFalse(self.calls)

    def test_inconclusive_recrawl_preserves_existing_public_metadata(self):
        from backend.mobster.video_index import search_index
        with self.connect() as db:
            enqueue(db, [URL], 2)
            finish(db, claim(db), parse(page()), 2)
            stamp = db.execute("SELECT observed_at FROM mobster_video_search_document").fetchone()[0]
            db.execute("UPDATE mobster_video_watch_job SET due=now()")
            db.execute("UPDATE mobster_video_crawl_source SET watch_after=now()")
        def inconclusive(*_):
            raise ValueError('watch evidence inconclusive')
        self.assertTrue(run_one(self.connect, inconclusive))
        with self.connect() as db:
            self.assertEqual(db.execute(
                "SELECT admission_kind,observed_at FROM mobster_video_search_document"
            ).fetchone(), ('primary_watch', stamp))
            self.assertEqual(len(search_index(db,'ocean currents',0,10,public_index=True)[0]), 1)
            self.assertEqual(db.execute("SELECT outcome FROM mobster_video_watch_job WHERE watch_url=%s",(URL,)).fetchone(), ('retry',))

    def test_rating_required_and_stale_review_revoked(self):
        with self.connect() as db:
            enqueue(db, [URL], 2)
            finish(db, claim(db), parse(page()), 2)
            self.assertEqual(coverage(db)['general'], 1)
            db.execute('UPDATE mobster_video_watch_job SET priority=2,due=now() WHERE watch_url=%s',(URL,))
            db.execute('UPDATE mobster_video_crawl_source SET watch_after=now()')
            finish(db, claim(db), parse(page(contentRating=None)), 2)
            self.assertEqual(coverage(db)['unknown'], 1)
            self.assertEqual(coverage(db)['general'], 0)

    def test_query_promotes_independent_archive_hints_without_catalogues(self):
        import gzip
        from backend.mobster.video_open_web import CATALOGUE, discover_once
        from backend.tests.test_video_open_web import record
        new = 'https://unseen.example.org/programs/episode'
        unrelated = 'https://second.example.org/watch/other'
        doc = json.loads(record(new))
        html = doc['Envelope']['Payload-Metadata']['HTTP-Response-Metadata']['HTML-Metadata']
        html['Head'] = {'Title':'Ocean currents', 'Metas':[
            {'property':'og:type','content':'video.other'},
            {'property':'og:video','content':'https://unseen.example.org/player/1'},
            {'property':'og:image','content':'https://unseen.example.org/thumb.jpg'}]}
        path = 'crawl-data/CC-MAIN-2026-47/segments/1234.0/wat/CC-MAIN-test.wat.gz'
        def reader(url, limit):
            if url == CATALOGUE:
                return json.dumps([{'id':'CC-MAIN-2026-47'}]).encode()
            if url.endswith('/wat.paths.gz'):
                return gzip.compress((path+'\n').encode())
            return gzip.compress(json.dumps(doc).encode()+b'\n'+record(unrelated))
        self.assertEqual(discover_once(self.connect, reader=reader),2)
        self.service.sources = ()
        self.service.public_index = True
        with patch.object(self.service, 'start'):
            first = self.search()
            self.assertEqual(first['results'],[])
            self.service.workers.shutdown(wait=True)
            with self.connect() as db:
                rows = dict(db.execute('SELECT watch_url,priority FROM mobster_video_watch_job').fetchall())
                self.assertEqual(rows, {new:2,unrelated:0})
                self.assertEqual(db.execute('SELECT count(*) FROM mobster_video_search_document').fetchone(),(0,))
            parser = WatchPage(new)
            parser.feed(page().replace(URL,new).replace(ORIGIN,'https://unseen.example.org'))
            parser.close()
            observation = parser.observation()
            self.assertIsNotNone(observation)
            self.assertTrue(run_one(self.connect,lambda *_:(observation,2)))
            self.assertEqual([r['url'] for r in self.search()['results']], [new])

    def test_demand_landing_page_hops_once_without_serving_parent(self):
        child = 'https://another.example.org/watch/lesson'
        def inspect(url, origin):
            link = child if url == URL else 'https://third.example.org/watch/other'
            html = f'<a href="{link}">Ocean currents</a><a rel="nofollow" href="{link}2">Hidden</a>'
            return observe(url, origin, fetcher=lambda u,*a,**kw:
                b'User-agent: *' if u.endswith('robots.txt') else html.encode(), sleep=lambda _:None)
        with self.connect() as db:
            key,_,_ = self.service.consider(db,'ocean currents',[])[1]
            enqueue(db,[URL],2,key)
        self.assertTrue(run_one(self.connect,inspect))
        with self.connect() as db:
            self.assertEqual(db.execute('SELECT watch_url FROM mobster_video_validation').fetchall(),[(child,)])
        self.assertTrue(run_one(self.connect,inspect))
        with self.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM mobster_video_watch_job').fetchone(),(2,))
            self.assertEqual(db.execute('SELECT count(*) FROM mobster_video_search_document').fetchone(),(0,))

    def test_document_discovery_expands_to_verified_children_not_document(self):
        from backend.mobster.video_discovery_providers import _hints
        parent='https://news.example.org/articles/ocean-currents'
        first='https://independent-one.example.org/programmes/ocean'
        second='https://independent-two.example.org/watch/ocean'
        hidden='https://hidden.example.org/watch/one'
        self.service.public_index=True
        self.service.sources=(Provider('general-web',lambda _:list(_hints(
            [{'title':'Ocean currents article','url':parent}],'url',public_web_pages=True)),
            10,web_hints=True),)
        with self.connect() as db:
            ticket=self.service.consider(db,'ocean currents',[])[1]
        self.assertEqual(self.service.discover(*ticket),'partial')
        with self.connect() as db:
            self.assertEqual(db.execute('SELECT watch_url FROM mobster_video_watch_job').fetchall(),[(parent,)])
            self.assertEqual(db.execute('SELECT count(*) FROM mobster_video_search_document').fetchone(),(0,))
        calls=[]
        def inspect(url,origin,*,public_metadata=False):
            if url==parent:
                metadata={'@type':'Article','headline':'Ocean currents','video':{
                    '@type':'VideoObject','name':'Ocean currents','url':first,
                    'embedUrl':'https://player.example.org/embed/one'}}
                html='<script type="application/ld+json">'+json.dumps(metadata)+'</script>'
                html+=f'<a href="{second}">Ocean currents</a><a rel="nofollow" href="{hidden}">Hidden</a>'
            else:
                html=page().replace(URL,url).replace(ORIGIN,origin)
            def get(u,*args,**kwargs):
                calls.append(u)
                return b'User-agent: *' if u.endswith('/robots.txt') else html.encode()
            return observe(url,origin,fetcher=get,sleep=lambda _:None,public_metadata=public_metadata)
        self.assertTrue(run_one(self.connect,inspect,public_metadata=True))
        self.assertEqual(calls,['https://news.example.org/robots.txt',parent])
        with self.connect() as db:
            self.assertEqual({u for u, in db.execute('SELECT watch_url FROM mobster_video_validation')},{first,second})
            self.assertEqual(db.execute('SELECT count(*) FROM mobster_video_search_document').fetchone(),(0,))
            self.assertEqual(db.execute('SELECT outcome FROM mobster_video_watch_job WHERE watch_url=%s',(parent,)).fetchone(),('withdrawn',))
        for _ in (first,second):
            self.assertTrue(run_one(self.connect,inspect,public_metadata=True))
        with self.connect() as db:
            self.assertEqual({u for u, in db.execute('SELECT watch_url FROM mobster_public_video_search_document')},{first,second})
            self.assertIsNone(db.execute('SELECT 1 FROM mobster_video_search_document WHERE watch_url=%s',(parent,)).fetchone())
            self.assertIsNone(db.execute('SELECT 1 FROM mobster_video_watch_job WHERE watch_url=%s',(hidden,)).fetchone())
        with patch.object(self.service,'start'):
            self.assertEqual({r['url'] for r in self.search()['results']},{first,second})

    def test_discovered_document_routes_metadata_only_child_without_html_scraping(self):
        from backend.mobster.video_discovery_providers import _hints
        parent='https://education.example.org/articles/ocean-currents'
        origin='https://www.youtube.com'
        child=origin+'/watch?v=abcdefghijk'
        endpoint=origin+'/oembed'
        nofollow=origin+'/watch?v=12345678901'
        self.service.public_index=True
        self.service.sources=(Provider('general-web',lambda _:list(_hints(
            [{'title':'Ocean currents resource','url':parent}],'url',public_web_pages=True)),
            10,web_hints=True),)
        with self.connect() as db:
            ticket=self.service.consider(db,'ocean currents',[])[1]
        self.assertEqual(self.service.discover(*ticket),'partial')
        html=f'<a href="{child}&amp;utm_source=example">Ocean currents video</a>'
        html+=f'<a rel="nofollow" href="{nofollow}">Ocean currents</a>'
        calls=[]
        def inspect(url,source,*,public_metadata=False):
            def get(u,*args,**kwargs):
                calls.append(u)
                return b'User-agent: *' if u.endswith('/robots.txt') else html.encode()
            return observe(url,source,fetcher=get,sleep=lambda _:None,public_metadata=public_metadata)
        record=(identity(child),child,endpoint,'www.youtube.com','Ocean currents',
                origin+'/cover.jpg',180,None,None,None,None)
        registry=[{'endpoints':[{'schemes':[origin+'/watch*'],'url':endpoint}]}]
        with patch('backend.mobster.video_provider_admission.publisher_video_registry',return_value=registry), \
             patch('backend.mobster.video_provider_admission.verify_video_response',return_value=record) as verify:
            self.assertTrue(run_one(self.connect,inspect,public_metadata=True))
            verify.assert_not_called()
            with self.connect() as db:
                self.assertIsNotNone(db.execute('SELECT 1 FROM mobster_video_watch_job WHERE watch_url=%s',(child,)).fetchone())
                self.assertEqual(db.execute('SELECT count(*) FROM mobster_public_video_search_document').fetchone(),(0,))
            self.assertTrue(run_one(self.connect,inspect,public_metadata=True))
            verify.assert_called_once_with(child,endpoint,withdrawal_errors=True)
        self.assertEqual(calls,['https://education.example.org/robots.txt',parent])
        with self.connect() as db:
            self.assertEqual(db.execute('SELECT watch_url FROM mobster_public_video_search_document').fetchall(),[(child,)])
            self.assertEqual({u for u, in db.execute('SELECT watch_url FROM mobster_video_watch_job')},{parent,child})
            self.assertIsNone(db.execute('SELECT 1 FROM mobster_video_search_document WHERE watch_url=%s',(parent,)).fetchone())
        with patch.object(self.service,'start'):
            self.assertEqual([r['url'] for r in self.search('ocean currents')['results']],[child])

    def test_discovered_embed_routes_metadata_only_watch_without_player_fetch(self):
        from backend.mobster.video_discovery_providers import _hints
        parent='https://education.example.org/articles/ocean-currents'
        origin='https://www.youtube.com'
        child=origin+'/watch?v=abcdefghijk'
        endpoint=origin+'/oembed'
        self.service.public_index=True
        self.service.sources=(Provider('general-web',lambda _:list(_hints(
            [{'title':'Ocean currents resource','url':parent}],'url',public_web_pages=True)),
            10,web_hints=True),)
        with self.connect() as db:
            ticket=self.service.consider(db,'ocean currents',[])[1]
        self.assertEqual(self.service.discover(*ticket),'partial')
        html='<iframe src="https://www.youtube-nocookie.com/embed/abcdefghijk?rel=0" title="Ocean currents"></iframe>'
        html+='<iframe rel="nofollow" src="https://www.youtube.com/embed/12345678901"></iframe>'
        html+='<iframe src="https://www.youtube.com/embed/12345678901?token=private"></iframe>'
        calls=[]
        def inspect(url,source,*,public_metadata=False):
            def get(u,*args,**kwargs):
                calls.append(u)
                return b'User-agent: *' if u.endswith('/robots.txt') else html.encode()
            return observe(url,source,fetcher=get,sleep=lambda _:None,public_metadata=public_metadata)
        record=(identity(child),child,endpoint,'www.youtube.com','Ocean currents',
                origin+'/cover.jpg',180,None,None,None,None)
        registry=[{'endpoints':[{'schemes':[origin+'/watch*'],'url':endpoint}]}]
        with patch('backend.mobster.video_provider_admission.publisher_video_registry',return_value=registry), \
             patch('backend.mobster.video_provider_admission.verify_video_response',return_value=record) as verify:
            self.assertTrue(run_one(self.connect,inspect,public_metadata=True))
            verify.assert_not_called()
            with self.connect() as db:
                self.assertIsNotNone(db.execute('SELECT 1 FROM mobster_video_watch_job WHERE watch_url=%s',(child,)).fetchone())
                self.assertEqual(db.execute('SELECT count(*) FROM mobster_public_video_search_document').fetchone(),(0,))
            self.assertTrue(run_one(self.connect,inspect,public_metadata=True))
            verify.assert_called_once_with(child,endpoint,withdrawal_errors=True)
        self.assertEqual(calls,['https://education.example.org/robots.txt',parent])
        with self.connect() as db:
            self.assertEqual(db.execute('SELECT watch_url FROM mobster_public_video_search_document').fetchall(),[(child,)])
            self.assertEqual({u for u, in db.execute('SELECT watch_url FROM mobster_video_watch_job')},{parent,child})
            self.assertIsNone(db.execute('SELECT 1 FROM mobster_video_search_document WHERE watch_url=%s',(parent,)).fetchone())
        with patch.object(self.service,'start'):
            self.assertEqual([r['url'] for r in self.search('ocean currents')['results']],[child])

    def test_weak_web_titles_discover_publishers_without_becoming_results(self):
        from backend.mobster.video_discovery_providers import _hints
        from backend.mobster.video_demand import discovery_candidates
        query = 'independent animated short films'
        hosts = ['https://festival.example.org','https://studio.example.org']
        urls = [host+'/programs/one' for host in hosts]
        # Neither external title is sufficient to serve for this query.
        items = [{'title':'Festival programme','url':urls[0]},
                 {'title':'More from the festival','url':hosts[0]+'/programs/two'},
                 {'title':'Studio catalogue','url':urls[1]}]
        hints = list(_hints(items,'url',public_web_pages=True))
        self.assertEqual(rank(query,hints),[])
        self.assertEqual({hit['url'] for hit in discovery_candidates(query,hints,expand=True)},
                         set(urls))
        self.assertEqual(discovery_candidates(query,hints,expand=False),[])
        self.service.public_index = True
        self.service.sources = (Provider('general-web',lambda _:hints,10,web_hints=True),)
        with self.connect() as db:
            ticket = self.service.consider(db,query,[])[1]
        self.assertEqual(self.service.discover(*ticket),'partial')
        with self.connect() as db:
            self.assertEqual({u for u, in db.execute("SELECT watch_url FROM mobster_video_watch_job")},set(urls))
            self.assertEqual(db.execute("SELECT count(*) FROM mobster_public_video_search_document").fetchone(),(0,))
        def inspect(url,origin):
            html = page(name='Independent animated short films: Festival screening').replace(URL,url).replace(ORIGIN,origin)
            parser = WatchPage(url)
            parser.feed(html)
            return parser.observation(),2
        for _ in urls:
            self.assertTrue(run_one(self.connect,inspect))
        with patch.object(self.service,'start'):
            result = self.search(query)
            self.assertEqual({r['url'] for r in result['results']},set(urls))
            self.assertTrue(all('Festival screening' in r['title'] for r in result['results']))

    def test_publisher_metadata_fallback_uses_existing_durable_queue(self):
        from backend.mobster.video_discovery_providers import _hints
        hosts = ['https://unlisted-one.example.org','https://unlisted-two.example.org']
        urls = [host+'/programs/ocean' for host in hosts]
        items = [{'title':'Ocean currents','url':url} for url in urls]
        self.service.public_index = True
        self.service.sources = (Provider('independent-web',lambda _:list(
            _hints(items,'url',public_web_pages=True)),10,web_hints=True),)
        with self.connect() as db:
            ticket = self.service.consider(db,'ocean currents',[])[1]
        self.assertEqual(self.service.discover(*ticket),'partial')
        def inspect(url,origin,*,public_metadata=False):
            endpoint = origin+'/oembed'
            if origin == hosts[0]:
                html = (f'<link rel="canonical" href="{url}">'
                        '<meta property="og:type" content="video.other">'
                        '<meta property="og:title" content="Ocean currents">'
                        f'<meta property="og:image" content="{origin}/photo.jpg">'
                        f'<meta property="og:video" content="{origin}/player/one">')
            else:
                html = f'<link rel="canonical" href="{url}">'
            def fetcher(u,*args,**kwargs):
                if u.endswith('/robots.txt'):
                    return b'User-agent: *'
                if u == url:
                    return html.encode()
                self.assertTrue(u.startswith(endpoint+'?'))
                return json.dumps(dict(type='video',version='1.0',title='Ocean currents',
                    width=800,height=600,thumbnail_url=origin+'/photo.jpg',
                    html='<iframe></iframe>')).encode()
            with patch('backend.mobster.video_provider_admission.publisher_video_registry',
                       return_value=[{'endpoints':[{'schemes':[origin+'/programs/*'],'url':endpoint}]}]):
                return observe(url,origin,fetcher=fetcher,sleep=lambda _:None,
                               public_metadata=public_metadata)
        for _ in urls:
            self.assertTrue(run_one(self.connect,inspect,public_metadata=True))
        with self.connect() as db:
            self.assertEqual(db.execute("""SELECT watch_url,publisher_sitemap,duration_seconds
                FROM mobster_video_search_document WHERE watch_url IN
                (SELECT watch_url FROM mobster_public_video_search_document) ORDER BY watch_url""").fetchall(),
                [(urls[0],urls[0],None),(urls[1],hosts[1]+'/oembed',None)])
            self.assertEqual(db.execute("SELECT count(*) FROM mobster_general_video_search_document").fetchone(),(0,))
            self.assertEqual(db.execute("SELECT count(*) FROM mobster_video_watch_job WHERE outcome='review'").fetchone(),(2,))
        with patch.object(self.service,'start'):
            self.assertEqual({r['url'] for r in self.search()['results']},set(urls))

    def test_verified_publisher_description_reaches_existing_context_search(self):
        from backend.mobster.video_discovery_providers import _hints
        from backend.mobster.video_index import search_index
        origin='https://documentary-publisher.example.org'
        url=origin+'/programme/one'
        query='marine biology lectures'
        supplied='Marine biology lectures unrelated hintword'
        self.service.public_index=True
        self.service.sources=(Provider('general-web',lambda _:list(_hints(
            [{'title':supplied,'url':url}],'url',public_web_pages=True)),10,web_hints=True),)
        with self.connect() as db:
            ticket=self.service.consider(db,query,[])[1]
        self.assertEqual(self.service.discover(*ticket),'partial')
        description='Marine biology lectures about ocean ecosystems.'
        def inspect(u,o,*,public_metadata=False):
            self.assertEqual((u,o),(url,origin))
            obj={'@type':'VideoObject','mainEntityOfPage':url,'name':'Life beneath the waves',
                 'thumbnailUrl':origin+'/cover.jpg','embedUrl':origin+'/player/one',
                 'description':description}
            html=('<script type="application/ld+json">'+json.dumps(obj)+'</script>').encode()
            return observe(u,o,fetcher=lambda target,*a,**kw:
                b'User-agent: *' if target.endswith('/robots.txt') else html,
                sleep=lambda _:None,public_metadata=public_metadata)
        self.assertTrue(run_one(self.connect,inspect,public_metadata=True))
        with self.connect() as db:
            self.assertEqual(db.execute('SELECT video_description FROM mobster_video_search_document WHERE watch_url=%s',(url,)).fetchone(),(description,))
            rows,_=search_index(db,query,0,10,public_index=True)
            self.assertEqual([x['title'] for x in rank(query,rows)],['Life beneath the waves'])
            rows,_=search_index(db,'unrelated hintword',0,10,public_index=True)
            self.assertEqual(rank('unrelated hintword',rows),[])
        with patch.object(self.service,'start'):
            result=self.search(query)
            self.assertEqual([x['url'] for x in result['results']],[url])
            self.assertNotIn('_publisher_description',result['results'][0])

    def test_direct_public_api_retains_verified_video_not_weak_search_title(self):
        from backend.mobster.video_index import search_index
        url='https://www.youtube.com/watch?v=abcdefghijk'
        origin='https://www.youtube.com'
        endpoint=origin+'/oembed'
        description='Marine biology lectures about ocean ecosystems.'
        query='independent animated short films'
        record=(identity(url),url,endpoint,'www.youtube.com','Life beneath the waves',
                origin+'/cover.jpg',180,None,None,None,description)
        self.service.public_index=True
        self.service.sources=(Provider('general-web',lambda _:[
            row('Independent animated short films',url,provider='untrusted')],10,web_hints=True),)
        with self.connect() as db:
            key,generation,phrase=self.service.consider(db,query,[])[1]
        with patch('backend.mobster.video_provider_admission.publisher_video_registry',
                   return_value=[{'endpoints':[{'schemes':[origin+'/watch*'],'url':endpoint}]}]), \
             patch('backend.mobster.video_provider_admission.verify_video_response',return_value=record) as verify:
            self.assertEqual(self.service.discover(key,generation,phrase),'partial')
            verify.assert_not_called()
            self.assertTrue(run_one(self.connect,public_metadata=True))
            verify.assert_called_once_with(url,endpoint,withdrawal_errors=True)
        with self.connect() as db:
            self.assertEqual(db.execute('SELECT video_description FROM mobster_video_search_document WHERE watch_url=%s',(url,)).fetchone(),(description,))
            wrong,_=search_index(db,query,0,10,public_index=True)
            self.assertEqual(rank(query,wrong),[])
            correct='marine biology lectures'
            rows,_=search_index(db,correct,0,10,public_index=True)
            self.assertEqual([r['url'] for r in rank(correct,rows)],[url])

    def test_primary_nomination_for_next_topic_precedes_prior_topic_backlog(self):
        from backend.mobster.video_frontier import enqueue_metadata_only
        host='https://www.youtube.com'
        one,two,three,four=[host+'/watch?v='+c*11 for c in 'abcf']
        with self.connect() as db:
            old=self.service.consider(db,'ocean currents',[])[1][0]
            new=self.service.consider(db,'planet formation',[])[1][0]
            enqueue_metadata_only(db,[one,two],2,old)
            enqueue_metadata_only(db,[three],2,old)
            enqueue_metadata_only(db,[four],2,new)
            self.assertEqual(dict(db.execute('SELECT watch_url,priority FROM mobster_video_watch_job')),
                             {one:2, two:1, three:1, four:2})
            db.execute('DELETE FROM mobster_video_demand')
            db.execute("UPDATE mobster_video_watch_job SET due=now()+interval '1 day' WHERE watch_url=%s",(one,))
            self.assertEqual(claim(db,public_metadata=True)[0],four)
            self.assertIsNone(claim(db,public_metadata=True))
            self.assertEqual(db.execute('SELECT count(*) FROM mobster_video_watch_job').fetchone(),(4,))

    def test_active_demand_precedes_old_metadata_and_respects_the_origin_wait(self):
        from backend.mobster.video_frontier import enqueue_metadata_only
        host='https://www.youtube.com'
        old, fresh=[host+'/watch?v='+c*11 for c in 'az']
        with self.connect() as db:
            enqueue_metadata_only(db,[old],2)
            db.execute("UPDATE mobster_video_watch_job SET due=now()-interval '3 minutes'")
            key,_,_=self.service.consider(db,'weather forecasting',[])[1]
            enqueue_metadata_only(db,[fresh],1,key)
            db.execute("UPDATE mobster_video_crawl_source SET watch_after=now()+interval '45 seconds'")
            self.assertIsNone(claim(db,public_metadata=True))
            db.execute("UPDATE mobster_video_crawl_source SET watch_after=now()")
            self.assertEqual(claim(db,public_metadata=True)[0],fresh)

    def test_worker_wakes_at_latest_lease_or_cooldown_only_for_live_demand(self):
        from backend.mobster.video_frontier import validation_delay
        with self.connect() as db:
            key,_,_=self.service.consider(db,'ocean currents',[])[1]
            enqueue(db,[URL],2,key)
            db.execute("UPDATE mobster_video_watch_job SET due=now()+interval '2 seconds'")
            db.execute("UPDATE mobster_video_crawl_source SET watch_after=now()+interval '4 seconds'")
            self.assertEqual(validation_delay(db,60),4)
            self.assertEqual(validation_delay(db,3),3)
            self.assertIsNone(claim(db))
            db.execute("UPDATE mobster_video_demand SET expires_at=now()-interval '1 second'")
            self.assertEqual(validation_delay(db,60),60)

    def test_revisit_adapts_to_changes_and_distinct_demand_without_bypassing_host(self):
        with self.connect() as db:
            def revisit(record, hours):
                db.execute("UPDATE mobster_video_crawl_source SET watch_after=now()")
                db.execute("UPDATE mobster_video_watch_job SET due=now() WHERE watch_url=%s",(URL,))
                self.assertTrue(finish(db,claim(db),record,90))
                self.assertEqual(db.execute("""SELECT due=now()+%s*interval '1 hour',
                    watch_after=now()+interval '90 seconds' FROM mobster_video_watch_job
                    JOIN mobster_video_crawl_source USING(origin) WHERE watch_url=%s""",
                    (hours,URL)).fetchone(),(True,True))
            record=parse(page())
            enqueue(db,[URL],2)
            revisit(record,24)
            db.execute("UPDATE mobster_video_watch_job SET due=now() WHERE watch_url=%s",(URL,))
            for query in ('ocean currents','currents of the ocean'):
                key,_,_=self.service.consider(db,query,[])[1]
                enqueue(db,[URL],2,key)
            revisit(record,12)
            changed=parse(page(name='Changing ocean currents'))
            revisit(changed,6)
            revisit(changed,24)
            revisit(None,168)
            self.assertEqual(db.execute("SELECT count(*) FROM mobster_public_video_search_document").fetchone()[0],0)

    def test_topic_rank_precedes_opaque_url_order_in_a_single_nomination_batch(self):
        from backend.mobster.video_frontier import enqueue_metadata_only
        from backend.mobster.video_demand import discovery_candidates
        first='https://www.youtube.com/watch?v=zzzzzzzzzzz'
        second='https://www.youtube.com/watch?v=aaaaaaaaaaa'
        hits=[row('Marine life documentary',second,provider='web'),
              row('Ocean currents',first,provider='web')]
        ordered=discovery_candidates('ocean currents',hits,expand=True)
        self.assertEqual([h['url'] for h in ordered],[first,second])
        with self.connect() as db:
            self.assertEqual(enqueue_metadata_only(db,[h['url'] for h in ordered],2),2)
            job=claim(db,public_metadata=True)
            self.assertEqual(job[0],first)
            self.assertIsNone(claim(db,public_metadata=True))

    def test_metadata_jobs_survive_shared_budget_and_demand_expiry_without_html(self):
        from hashlib import sha256
        from backend.mobster.video_frontier import enqueue_metadata_only
        from backend.mobster.video_crawl_runner import claim as claim_sitemap
        from backend.mobster.video_provider_admission import MetadataWithdrawn
        origin='https://www.youtube.com'
        urls=[origin+'/watch?v=abcdefghijk',origin+'/watch?v=12345678901']
        endpoint=origin+'/oembed'
        registry=[{'endpoints':[{'schemes':[origin+'/watch*'],'url':endpoint}]}]
        budget='oembed:'+sha256(b'www.youtube.com').hexdigest()
        def record(url, api, **kwargs):
            self.assertEqual((api,kwargs),(endpoint,{'withdrawal_errors':True}))
            return (identity(url),url,endpoint,'www.youtube.com','Ocean currents',
                    origin+'/cover.jpg',180,None,None,None,None)
        self.service.public_index=True
        self.service.sources=(Provider('general-web',lambda _:[
            row('Ocean currents',u,provider='untrusted') for u in urls],10,web_hints=True),)
        with self.connect() as db:
            key,generation,phrase=self.service.consider(db,'ocean currents',[])[1]
            db.execute("UPDATE mobster_video_crawl_source SET enabled=false WHERE origin=%s",(ORIGIN,))
            db.execute("""INSERT INTO mobster_video_provider_budget(provider,next_at)
                VALUES (%s,now()+interval '90 seconds')""",(budget,))
        self.assertEqual(self.service.discover(key,generation,phrase),'partial')
        with patch('backend.mobster.video_provider_admission.publisher_video_registry',return_value=registry), \
             patch('backend.mobster.video_provider_admission.verify_video_response',side_effect=record) as verify, \
             patch('backend.mobster.video_watch.fetch',side_effect=AssertionError('HTML request')) as html:
            with self.connect() as db:
                self.assertEqual(db.execute('SELECT count(*) FROM mobster_video_watch_job').fetchone(),(2,))
                self.assertIsNone(claim(db))  # strict worker cannot acquire metadata-only origin
                self.assertIsNone(claim_sitemap(db))  # never crawl its sitemap
            self.assertTrue(run_one(self.connect,public_metadata=True))
            verify.assert_not_called()
            with self.connect() as db:
                self.assertEqual(db.execute('SELECT count(*) FROM mobster_video_validation').fetchone(),(2,))
                self.assertEqual(db.execute("""SELECT count(*) FROM mobster_video_watch_job
                    WHERE due>now() AND failures=0 AND lease_id IS NULL""").fetchone(),(1,))
                self.assertEqual(db.execute('SELECT count(*) FROM mobster_video_search_document').fetchone(),(0,))
                # Coalesce a later live demand onto the deferred job without
                # advancing its due timestamp or sharing user query text.
                second_key,_,_=self.service.consider(db,'ocean currents lecture',[])[1]
                self.assertEqual(enqueue_metadata_only(db,urls,2,second_key),2)
                self.assertEqual(db.execute('SELECT count(*) FROM mobster_video_validation').fetchone(),(4,))
                self.assertEqual(db.execute("""SELECT count(*) FROM mobster_video_watch_job
                    WHERE due>now() AND failures=0""").fetchone(),(1,))
                db.execute('DELETE FROM mobster_video_demand')
                # Simulate clock passage in the disposable database ONLY.
                # The new process has no query ticket or in-memory provider list.
                db.execute("UPDATE mobster_video_provider_budget SET next_at=now()-interval '1 second' WHERE provider=%s",(budget,))
                db.execute("UPDATE mobster_video_watch_job SET due=now()")
                db.execute("UPDATE mobster_video_crawl_source SET watch_after=now() WHERE origin=%s",(origin,))
            restarted=Discovery(self.connect,b'y'*32,[],public_index=True)
            self.addCleanup(restarted.close)
            self.assertTrue(run_one(restarted.connect,public_metadata=True))
            self.assertEqual(verify.call_count,1)
            self.assertFalse(run_one(restarted.connect,public_metadata=True))
            with self.connect() as db:
                self.assertEqual(db.execute('SELECT count(*) FROM mobster_public_video_search_document').fetchone(),(1,))
                self.assertEqual(db.execute("""SELECT count(*) FROM mobster_video_watch_job
                    WHERE outcome IS NULL""").fetchone(),(1,))
                db.execute("UPDATE mobster_video_provider_budget SET next_at=now()-interval '1 second' WHERE provider=%s",(budget,))
                db.execute("UPDATE mobster_video_crawl_source SET watch_after=now() WHERE origin=%s",(origin,))
            self.assertTrue(run_one(restarted.connect,public_metadata=True))
            self.assertEqual(verify.call_count,2)
            with self.connect() as db:
                self.assertEqual(db.execute('SELECT count(*) FROM mobster_public_video_search_document').fetchone(),(2,))
                self.assertEqual(db.execute("SELECT count(*) FROM mobster_video_watch_job WHERE outcome='review'").fetchone(),(2,))
                self.assertTrue(db.execute("SELECT next_at>now()+interval '80 seconds' FROM mobster_video_provider_budget WHERE provider=%s",(budget,)).fetchone()[0])
                # Revisit can withdraw an explicitly denied existing video.
                db.execute("UPDATE mobster_video_provider_budget SET next_at=now()-interval '1 second' WHERE provider=%s",(budget,))
                db.execute("UPDATE mobster_video_crawl_source SET watch_after=now() WHERE origin=%s",(origin,))
                db.execute("UPDATE mobster_video_watch_job SET due=now() WHERE watch_url=%s",(urls[0],))
            verify.side_effect=MetadataWithdrawn('publisher denied retention')
            self.assertTrue(run_one(restarted.connect,public_metadata=True))
            with self.connect() as db:
                self.assertEqual(db.execute('SELECT watch_url FROM mobster_public_video_search_document').fetchall(),[(urls[1],)])
                db.execute("UPDATE mobster_video_crawl_source SET enabled=false,watch_allowed=false WHERE origin=%s",(origin,))
                self.assertEqual(enqueue_metadata_only(db,urls,2),0)
            self.assertFalse(run_one(restarted.connect,public_metadata=True))
            html.assert_not_called()
        with self.assertRaises(ValueError):
            observe(urls[0],origin,fetcher=lambda *_a,**_k:self.fail('metadata-only HTML fetch'))

    def test_permanent_public_move_keeps_demand_in_original_frontier(self):
        from backend.mobster.video_sitemap_crawler import PublisherHTTPError
        child='https://fresh-publisher.example.org/programmes/one'
        with self.connect() as db:
            key,_,_=self.service.consider(db,'ocean currents',[])[1]
            enqueue(db,[URL],2,key)
        calls=[]
        def inspect(url,origin,*,public_metadata=False):
            def get(u,*a,**kw):
                calls.append(u)
                if u.endswith('/robots.txt'):
                    return b'User-agent: *'
                if url == URL:
                    raise PublisherHTTPError(308,child)
                return page().replace(URL,child).replace(ORIGIN,'https://fresh-publisher.example.org').encode()
            return observe(url,origin,fetcher=get,sleep=lambda _:None,public_metadata=public_metadata)
        self.assertTrue(run_one(self.connect,inspect,public_metadata=True))
        with self.connect() as db:
            self.assertEqual(db.execute('SELECT watch_url FROM mobster_video_validation').fetchall(),[(child,)])
            self.assertEqual(db.execute('SELECT count(*) FROM mobster_public_video_search_document').fetchone(),(0,))
            self.assertEqual(db.execute('SELECT outcome FROM mobster_video_watch_job WHERE watch_url=%s',(URL,)).fetchone(),('withdrawn',))
        self.assertEqual(calls,[ORIGIN+'/robots.txt',URL])
        self.assertTrue(run_one(self.connect,inspect,public_metadata=True))
        self.assertEqual(calls[-2:],['https://fresh-publisher.example.org/robots.txt',child])
        with self.connect() as db:
            self.assertEqual(db.execute('SELECT watch_url FROM mobster_public_video_search_document').fetchall(),[(child,)])

    def test_sitemap_opaque_hint_survives_checkpoint_and_waits_for_page_evidence(self):
        from backend.mobster import video_crawl_runner as crawler
        from backend.mobster.video_sitemap_crawler import harvest
        from backend.tests.test_video_sitemap_crawler import VIDEO
        url=ORIGIN+'/programme/173'
        xml=VIDEO.replace(b'https://example.org',ORIGIN.encode()).replace(b'/watch/one',b'/programme/173')
        def read(u,*args):
            if u.endswith('robots.txt'):
                return b'User-agent: *\nDisallow: /private/\n'
            return xml
        def harvest_local(*args,**kw):
            return harvest(*args,fetcher=read,sleeper=lambda _:None,**kw)
        report=crawler.run_round(self.connect,max_sources=1,harvester=harvest_local)
        self.assertEqual(report[0]['declared_hints_observed'],1)
        with self.connect() as db:
            self.assertEqual(db.execute("SELECT watch_url,hint_terms FROM mobster_video_watch_job").fetchall(),
                             [(url,'moon')])
            self.assertEqual(db.execute("SELECT count(*) FROM mobster_video_search_document").fetchone()[0],0)
            db.execute("UPDATE mobster_video_crawl_source SET next_due_at=now(),watch_after=now()")
            key,_,_=self.service.consider(db,'moon',[])[1]
            enqueue(db,[url],2,key,metadata_evidence=True)
            self.assertIsNone(crawler.claim(db))
            self.assertEqual(claim(db)[0],url)

    def test_public_wat_hints_respect_metadata_only_and_no_html(self):
        from backend.mobster.video_open_web import discover_once
        from backend.mobster.video_crawl_runner import claim as claim_map
        url='https://www.youtube.com/watch?v=abcdefghijk'
        with patch('backend.mobster.video_open_web.snapshot_candidates',return_value=(url,)):
            self.assertEqual(discover_once(self.connect,public_metadata=True),1)
        with self.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM mobster_video_search_document').fetchone()[0],0)
            self.assertIsNone(claim(db))
            self.assertEqual(claim_map(db)[0],ORIGIN)
            self.assertIsNone(claim_map(db))
            self.assertEqual(claim(db,public_metadata=True)[0],url)

    def test_parallel_maintenance_claims_distinct_origins(self):
        from backend.mobster.video_crawl_runner import nominate_open_web
        origins = ['https://p'+str(i)+'.example.org' for i in range(3)]
        urls = [origin+'/watch/one' for origin in origins]
        with self.connect() as db:
            nominate_open_web(db, urls)
            enqueue(db,urls,2)
        barrier = threading.Barrier(3)
        seen = []
        lock = threading.Lock()
        def observer(url, origin):
            with lock:
                seen.append(origin)
            barrier.wait(timeout=5)
            return None,2
        with patch.object(self.service,'scan'), \
            patch('backend.mobster.video_demand.run_one',side_effect=lambda conn:run_one(conn,observer)):
            self.service.start()
            deadline = time.monotonic()+10
            while time.monotonic()<deadline:
                with self.connect() as db:
                    if db.execute("SELECT count(*) FROM mobster_video_watch_job WHERE outcome='withdrawn'").fetchone()[0]==3:
                        break
                time.sleep(.05)
            self.service.close()
        self.assertEqual(set(seen),set(origins))
        self.assertEqual(len(seen),3)

    def test_cross_origin_discovery_after_verified_watch(self):
        new = 'https://new.example.org/watch/lecture'
        disabled = 'https://disabled.example.org/watch/lesson'
        with self.connect() as db:
            db.execute("INSERT INTO mobster_video_crawl_source(origin,enabled,watch_allowed) VALUES (%s,false,false)",
                       ('https://disabled.example.org',))
            enqueue(db,[URL],2)
        observation = parse(page() + f'<a href="{new}">Ocean lesson</a><a href="{disabled}">Ocean lesson</a>')
        self.assertTrue(run_one(self.connect,lambda *_:(observation,2)))
        with self.connect() as db:
            self.assertEqual(db.execute('SELECT hint_terms FROM mobster_video_watch_job WHERE watch_url=%s',(new,)).fetchone(),
                             ('ocean lesson',))
            self.assertIsNone(db.execute('SELECT 1 FROM mobster_video_watch_job WHERE watch_url=%s',(disabled,)).fetchone())
            self.assertEqual(db.execute('SELECT count(*) FROM mobster_video_search_document WHERE watch_url=%s',(new,)).fetchone(),(0,))

    def test_existing_unreviewed_document_is_prioritized_even_during_outage(self):
        with self.connect() as db:
            register(db, ORIGIN, watch=True, ratings=True)
            import_documents(db, [(identity(URL), URL, ORIGIN, 'media.example.org',
                                   'Ocean currents', ORIGIN+'/picture.jpg', 180, None, None, None)])
        self.service.sources = ()
        with patch.object(self.service, 'start'):
            self.assertEqual(self.search()['discovery'], 'discovering')
            self.service.workers.shutdown(wait=True)
            with self.connect() as db:
                self.assertEqual(db.execute('SELECT priority FROM mobster_video_watch_job').fetchone(), (2,))
            self.assertTrue(run_one(self.connect, lambda *_: (parse(page()), 2)))
            self.assertEqual([r['url'] for r in self.search()['results']], [URL])

    def test_operator_block_wins_and_suggestions_do_not_launch(self):
        with patch.object(self.service, 'dispatch') as dispatch:
            self.search(kind='suggest')
            dispatch.assert_not_called()
        with self.connect() as db:
            enqueue(db, [URL], 2)
            finish(db, claim(db), parse(page()), 2)
            key, stamp = db.execute("SELECT canonical_key,observed_at FROM mobster_video_search_document").fetchone()
            apply_reviews(db, [dict(canonical_key=key,observed_at=stamp.isoformat(),classification='blocked')],
                          source='test')
            db.execute('UPDATE mobster_video_watch_job SET priority=2,due=now() WHERE watch_url=%s',(URL,))
            db.execute('UPDATE mobster_video_crawl_source SET watch_after=now()')
            finish(db, claim(db), parse(page(name='Ocean currents edited')), 2)
            self.assertEqual(coverage(db)['general'], 0)
            self.assertEqual(db.execute("SELECT classification FROM mobster_video_search_safety_review").fetchone(),('blocked',))


    def test_public_demand_skips_visible_metadata_and_reports_local_progress(self):
        from backend.mobster.crawled_video_snapshot import import_snapshot
        from datetime import datetime, timezone
        self.service.public_index=True
        self.service.sources=()
        stamp=datetime.now(timezone.utc)
        with self.connect() as db:
            import_snapshot(db,[(identity(URL),URL,URL,'media.example.org','Ocean currents',
                                ORIGIN+'/picture.jpg',180,None,None,None,stamp)])
            ticket=self.service.consider(db,'ocean currents',[])[1]
        self.assertEqual(self.service.discover(*ticket),'unavailable')
        with self.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM mobster_video_watch_job').fetchone(),(0,))
            db.execute("UPDATE mobster_video_search_document SET admission_kind='legacy'")
            db.execute("UPDATE mobster_video_demand SET expires_at=now()-interval '1 second'")
            ticket=self.service.consider(db,'ocean currents',[])[1]
        self.assertEqual(self.service.discover(*ticket),'partial')
        with self.connect() as db:
            self.assertEqual(db.execute('SELECT priority FROM mobster_video_watch_job').fetchone(),(2,))
            self.assertEqual(db.execute('SELECT state FROM mobster_video_demand').fetchone(),('partial',))


    def test_demand_does_not_reschedule_explicitly_blocked_metadata(self):
        from backend.mobster.crawled_video_snapshot import import_snapshot
        from datetime import datetime, timezone
        stamp=datetime.now(timezone.utc)
        self.service.public_index=True
        self.service.sources=()
        with self.connect() as db:
            import_snapshot(db,[(identity(URL),URL,URL,'media.example.org','Ocean currents',
                                ORIGIN+'/picture.jpg',180,None,None,None,stamp)])
            apply_reviews(db,[dict(canonical_key=identity(URL),observed_at=stamp.isoformat(),
                                   classification='blocked')],source='test')
            ticket=self.service.consider(db,'ocean currents',[])[1]
        self.assertEqual(self.service.discover(*ticket),'unavailable')
        with self.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM mobster_video_watch_job').fetchone(),(0,))
