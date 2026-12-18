import json
import unittest
from unittest.mock import MagicMock,patch
from backend.mobster.video_search import row,rank,indexed_rows,episode,duration_seconds,identity,tokens,watch_page
from backend.mobster.search_gateway import SearchGateway

class VideoSearchTests(unittest.TestCase):
    def test_compact_hashtags_require_complete_concepts_and_boundaries(self):
        from backend.mobster.video_query_expansion import hashtag_groups
        def video(key,title):
            return row(title,"https://example.org/watch/"+key,provider="Index")
        tag=video("tag","Rust for beginners #RustTutorial #RustinHindi")
        distractors=[video("unrelated","PHP Tutorial in Hindi"),
                     video("substring","Rust #RustTutorialsExtra #RustinHindi"),
                     video("prefix","Rust x#RustTutorial #RustinHindi"),
                     video("nohash","Rust RustTutorial RustInHindi")]
        for query in ("rust tutorial in hindi","rust ट्यूटोरियल हिंदी"):
            with self.subTest(query=query):
                self.assertEqual(rank(query,[tag])[0]["relevance_tier"],35)
                keys={identity(item["url"]) for item in [tag,*distractors]}
                self.assertEqual([r["url"] for r in rank(query,[tag,*distractors],semantic_keys=keys)],
                                 [tag["url"]])
        self.assertFalse(hashtag_groups(["rust","2026"]))
        self.assertFalse(hashtag_groups(["rust"]*6+["tutorial"]))
        self.assertFalse(rank("rust tutorial 2026",[tag]))
        self.assertEqual(rank("php tutorial in hindi",distractors)[0]["url"],distractors[0]["url"])

    def test_watch_shape_rejects_profile_and_collection_hints(self):
        for url in (
            "https://africa.espn.com/college-sports/basketball/recruiting/player/_/id/266015/aj-williams",
            "https://africa.espn.com/college-sports/basketball/recruiting/player/evaluation/_/id/266055/demarcus-henry",
            "https://child.monlib.ru/video/",
            "https://example.org/videos",
            "https://example.org/player/123",
            "https://www.ilga.gov/Senate/Members/Details/3268",
            "https://example.org/details/item",
            "https://www.youtube.com/watch",
        ):
            with self.subTest(url=url):
                self.assertFalse(watch_page(url))
        for url in (
            "https://www.youtube.com/watch?v=2C1u2dXP8_E",
            "https://example.org/videos/watch/abc",
            "https://example.org/video/one",
            "https://example.org/episodes/2",
            "https://example.org/watch/one",
            "https://archive.org/details/item",
            "https://vimeo.com/123456",
            "https://youtu.be/abcdefghijk",
        ):
            with self.subTest(url=url):
                self.assertTrue(watch_page(url))

    def test_complete_concept_or_spelling_matches_outrank_partial_literals(self):
        for query, matched in (("music science cricket","संगीत science cricket"),
                               ("pyhton science cricket","python science cricket")):
            exact=row(query,"https://example.org/watch/exact",provider="Index")
            complete=row(matched,"https://example.org/watch/complete",provider="Index")
            partial=row("science cricket","https://example.org/watch/partial",provider="Index")
            self.assertEqual([r["url"] for r in rank(query,[partial,complete,exact])],
                             [exact["url"],complete["url"],partial["url"]])

    def test_numbered_request_requires_complete_entity(self):
        wrong=row("Star Trek season 1","https://example.org/watch/1",provider="Index")
        right=row("Star Trek Discovery season 1","https://example.org/watch/2",provider="Index")
        self.assertEqual([r["url"] for r in rank("star trek discovery season 1",[wrong,right])],
                         [right["url"]])

    def test_episode_exactness_and_clips(self):
        def item(title,n,d=0): return row(title,"https://example.org/watch/"+str(n),duration=d,provider="Index")
        rows=[item("Suits - Season 6 Episode 2",1,2400),
              item("Suits Season 1 Episode 6 review",2,120),
              item("Suits S01E06 Tricks of the Trade",3,2400),
              item("Unrelated series",4,2400),
              item("Suits LA Season 1 Episode 6",5,2400)]
        self.assertEqual([x["url"].split("/")[-1] for x in rank("suits season 1 episode 6",rows)],["3","5"])
        self.assertEqual(episode("Suits Series 01: Episode 06"),(1,6))
        self.assertEqual(duration_seconds("PT40M18S"),2418)

    def test_index_rejects_documents_and_unknown_video_evidence(self):
        payload={"results":[
          {"title":"Suits","url":"https://en.wikipedia.org/wiki/Suits","content_type":"web"},
          {"title":"Suits","url":"https://foo.blogspot.com/watch/1","content_type":"video","duration":"PT1M"},
          {"title":"Suits","url":"https://example.org/articles/suits","content_type":"video","duration":"PT1M"},
          {"title":"Suits","url":"https://example.org/watch/2","content_type":"video"},
          {"title":"Suits","url":"https://example.org/watch/3","content_type":"video","duration":"PT1M"}]}
        self.assertEqual([r["url"] for r in indexed_rows(payload)],["https://example.org/watch/3"])
        self.assertIsNone(row("x","https://127.0.0.1/watch/1",provider="Index"))

    def test_legacy_web_kind_is_video_only(self):
        gateway=SearchGateway(MagicMock(),enabled=True)
        gateway.opener=MagicMock()
        response=gateway.opener.open.return_value.__enter__.return_value
        response.read.return_value=b'{"query":"suits","page":0,"has_more":false,"results":[{"title":"Suits","url":"https://example.org/wiki/Suits","content_type":"web"}]}'
        start=MagicMock()
        output=gateway({"PATH_INFO":"/search","REQUEST_METHOD":"GET","QUERY_STRING":"q=suits&kind=web&limit=1"},start)
        self.assertEqual(json.loads(output[0])["results"],[])
        self.assertIn("kind=primary_video",gateway.opener.open.call_args.args[0].full_url)

    def test_partial_failure_never_falls_back_to_documents(self):
        gateway=SearchGateway(MagicMock(),enabled=True,index_connection_factory=MagicMock())
        start=MagicMock()
        candidate=row("Suits","https://example.org/watch/1",provider="Index")
        with patch("backend.mobster.search_gateway.gather",return_value=({"rust":([candidate],False)},["index"])):
            result=json.loads(gateway({"PATH_INFO":"/search","REQUEST_METHOD":"GET","QUERY_STRING":"q=suits"},start)[0])
        self.assertTrue(result["partial"])
        self.assertEqual(result["results"][0]["content_type"],"video")

    def test_dedup_keeps_video_identifier(self):
        self.assertEqual(identity("https://youtu.be/abcdefghijk"),identity("https://www.youtube.com/watch?v=abcdefghijk&utm_source=x"))
        self.assertNotEqual(identity("https://example.org/watch?id=1"),identity("https://example.org/watch?id=2"))

    def test_multilingual_query_tokens_keep_combining_marks(self):
        self.assertEqual(tokens("हिंदी कहानी"),["हिंदी","कहानी"])
        self.assertEqual(tokens("موسیقی"),["موسیقی"])
        item=row("हिंदी कहानी","https://example.org/watch/1",provider="Index")
        self.assertEqual(len(rank("हिंदी कहानी",[item])),1)

    def test_canonical_youtube_video_formats(self):
        watch="https://www.youtube.com/watch?v=abcdefghijk"
        self.assertEqual(identity(watch),identity("https://m.youtube.com/shorts/abcdefghijk"))
        self.assertEqual(identity(watch),identity("https://www.youtube.com/live/abcdefghijk"))
        self.assertTrue(watch_page("https://vimeo.com/123456"))
        self.assertFalse(watch_page("https://example.org/articles/video/one"))

    def test_interactive_search_never_queries_external_providers(self):
        gateway=SearchGateway(MagicMock(),enabled=True,rust_enabled=False,index_connection_factory=MagicMock())
        start=MagicMock()
        with patch("backend.mobster.search_gateway.gather",return_value=({"index":([],False)},[])) as gather:
            result=json.loads(gateway({"PATH_INFO":"/search","REQUEST_METHOD":"GET","QUERY_STRING":"q=unknown"},start)[0])
        self.assertEqual([name for name,_ in gather.call_args.args[0]],["index"])
        self.assertEqual(result["results"],[])
        self.assertFalse(result["has_more"])

    def test_tied_query_relevance_preserves_index_order(self):
        a=row("Moon phases","https://example.org/watch/z",provider="Index")
        b=row("Moon phases","https://example.org/watch/a",provider="Index")
        self.assertEqual([v["url"] for v in rank("moon phases",[a,b])],[a["url"],b["url"]])

    def test_phrase_bonus_requires_whole_consecutive_tokens(self):
        from backend.mobster.video_search import relevance
        exact=row("Red car driving", "https://example.org/watch/one", provider="Index")
        misleading=row("Red carpet car", "https://example.org/watch/two", provider="Index")
        separated=row("Red blue car", "https://example.org/watch/three", provider="Index")
        self.assertEqual(relevance("red car", misleading), relevance("red car", separated))
        self.assertGreater(relevance("red car", exact), relevance("red car", misleading))

    def test_concurrent_retrieval_preserves_declared_lane_order(self):
        from concurrent.futures import Future
        from backend.mobster.video_search import gather
        first, second = Future(), Future()
        first.set_result((["index"], False))
        second.set_result((["rust"], False))
        with patch("backend.mobster.video_search._POOL.submit", side_effect=[first, second]), \
             patch("backend.mobster.video_search.wait", return_value=([second, first], [])):
            completed, failed = gather([("index", lambda: None), ("rust", lambda: None)])
        self.assertEqual(list(completed), ["index", "rust"])
        self.assertEqual(failed, [])

    def test_concurrent_retrieval_preserves_success_with_failed_lane(self):
        from concurrent.futures import Future
        from backend.mobster.video_search import gather
        first, second = Future(), Future()
        first.set_exception(RuntimeError("unavailable"))
        second.set_result((["rust"], False))
        with patch("backend.mobster.video_search._POOL.submit", side_effect=[first, second]), \
             patch("backend.mobster.video_search.wait", return_value=([second, first], [])):
            completed, failed = gather([("index", lambda: None), ("rust", lambda: None)])
        self.assertEqual(list(completed), ["rust"])
        self.assertEqual(failed, ["index"])

    def test_cjk_query_matches_inside_title_without_latin_substring_relaxation(self):
        from backend.mobster.video_search import relevance
        candidate=row("絶対！バターチキンカレー", "https://example.org/watch/1", provider="Index")
        self.assertIsNotNone(relevance("カレー",candidate))
        self.assertIsNone(relevance("料理",candidate))
        english=row("Carpet", "https://example.org/watch/2",provider="Index")
        self.assertIsNone(relevance("car",english))


    def test_exact_title_outranks_prefix_with_extra_words(self):
        exact=row("Moon phases","https://example.org/watch/exact",provider="Index")
        longer=row("Moon phases for beginners","https://example.org/watch/long",provider="Index")
        self.assertEqual([v["url"] for v in rank("moon phases",[longer,exact])],
                         [exact["url"],longer["url"]])

    def test_explicit_episode_format_is_not_penalized_for_short_duration(self):
        from backend.mobster.video_search import relevance
        short=row("Suits S01E06 review","https://example.org/watch/short",duration=120,provider="Index")
        long=row("Suits S01E06 review","https://example.org/watch/long",duration=1200,provider="Index")
        full=row("Suits S01E06","https://example.org/watch/full",duration=2400,provider="Index")
        self.assertEqual(relevance("suits s1e6 review",short),relevance("suits s1e6 review",long))
        self.assertIsNone(relevance("suits s1e6 review",full))
        self.assertGreater(relevance("suits s1e6",full),relevance("suits s1e6",short))

    def test_cjk_exact_title_above_substring(self):
        exact=row("カレー","https://example.org/watch/exact",provider="Index")
        longer=row("バターチキンカレー","https://example.org/watch/long",provider="Index")
        self.assertEqual(rank("カレー",[longer,exact])[0]["url"],exact["url"])


    def test_mixed_cjk_terms_preserve_names_and_numeric_intent(self):
        from backend.mobster.video_search import relevance
        good=row("バターチキンカレー recipe 2026","https://example.org/watch/good",provider="Index")
        wrong_year=row("バターチキンカレー recipe 2025","https://example.org/watch/year",provider="Index")
        wrong_word=row("バターチキンカレー recipes 2026","https://example.org/watch/word",provider="Index")
        self.assertIsNotNone(relevance("カレー recipe 2026",good))
        self.assertIsNone(relevance("カレー recipe 2026",wrong_year))
        self.assertIsNone(relevance("カレー recipe 2026",wrong_word))


    def test_autocomplete_prefix_does_not_relax_submitted_search(self):
        good=row("Camera tutorial","https://example.org/watch/good",provider="Index")
        wrong=row("Cooking tutorial","https://example.org/watch/wrong",provider="Index")
        exact=row("Camera tut","https://example.org/watch/exact",provider="Index")
        self.assertEqual(rank("camera tut",[good,wrong]),[])
        self.assertEqual([x["url"] for x in rank("camera tut",[good,wrong,exact],suggestions=True)],
                         [exact["url"],good["url"]])
        self.assertEqual(rank("camera tu",[good],suggestions=True),[])
