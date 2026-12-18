import json
import unittest
from unittest.mock import MagicMock,patch
from backend.mobster.video_search import row,rank
from backend.mobster.video_search_personalization import rerank
from backend.mobster.search_gateway import SearchGateway
from backend.mobster.video_search_cursor import VideoSearchCursor

OWNER="11111111-1111-4111-8111-111111111111"


class SearchPersonalizationTests(unittest.TestCase):
    def test_model_never_overrides_query_relevance_or_drops_results(self):
        rows=[dict(video_id="a",title="exact",relevance_tier=100),
              dict(video_id="b",title="related",relevance_tier=60),
              dict(video_id="c",title="exact two",relevance_tier=100)]
        with patch("backend.mobster.video_search_personalization.engine.rank_candidates",
                   return_value=[{"url":"indexed-video:b"},{"url":"indexed-video:c"}]):
            result=rerank(rows,"exact",{}, {})
        self.assertEqual([r["video_id"] for r in result],["c","a","b"])

    def test_personalization_preserves_publisher_diversity_and_relevance(self):
        rows=rank("camera",[row("camera","https://example.org/watch/1",provider="Index"),
                            row("camera","https://www.example.org/watch/2",provider="Index"),
                            row("camera","https://other.org/watch/3",provider="Index"),
                            row("camera tutorials","https://third.org/watch/4",provider="Index")])
        expected=["https://example.org/watch/1","https://other.org/watch/3",
                  "https://www.example.org/watch/2","https://third.org/watch/4"]
        self.assertEqual([r["url"] for r in rows],expected)
        with patch("backend.mobster.video_search_personalization.engine.rank_candidates",
                   return_value=[{"url":"indexed-video:"+r["video_id"]}
                                 for r in [rows[0],rows[2],rows[1],rows[3]]]):
            self.assertEqual([r["url"] for r in rerank(rows,"camera",{}, {})],expected)

    def test_cursor_is_bound_to_account_and_mode(self):
        codec=VideoSearchCursor(b"x"*32)
        a=codec.scope("camera",10,["index"],owner=OWNER)
        self.assertNotEqual(a,codec.scope("camera",10,["index"]))
        self.assertNotEqual(a,codec.scope("camera",10,["index"],owner="other"))

    def test_anonymous_opt_in_rejected_before_retrieval(self):
        gateway=SearchGateway(MagicMock(),enabled=True,cursor_secret=b"x"*32,
            authenticate_bearer=MagicMock(),profile_loader=MagicMock())
        start=MagicMock()
        with patch("backend.mobster.search_gateway.gather") as gather:
            gateway({"PATH_INFO":"/search","REQUEST_METHOD":"GET",
                     "QUERY_STRING":"q=camera&personalized=1"},start)
        self.assertEqual(start.call_args.args[0],"401 Unauthorized")
        gather.assert_not_called()

    def test_verified_owner_only_and_base_fallback(self):
        loader=MagicMock(side_effect=RuntimeError("profile unavailable"))
        gateway=SearchGateway(MagicMock(),enabled=True,cursor_secret=b"x"*32,
            authenticate_bearer=lambda _:OWNER,profile_loader=loader)
        candidate=row("camera","https://example.org/watch/1",provider="Index")
        with patch("backend.mobster.search_gateway.gather",return_value=({"rust":([candidate],False)},[])):
            result=json.loads(gateway({"PATH_INFO":"/search","REQUEST_METHOD":"GET",
              "QUERY_STRING":"q=camera&personalized=1","HTTP_AUTHORIZATION":"Bearer token"},MagicMock())[0])
        loader.assert_called_once_with(OWNER)
        self.assertFalse(result["personalized"])
        self.assertEqual(len(result["results"]),1)


    def test_zero_strength_preserves_base_order_without_model(self):
        rows=[dict(video_id="a",title="exact",relevance_tier=100),
              dict(video_id="b",title="exact two",relevance_tier=100)]
        with patch("backend.mobster.video_search_personalization.engine.rank_candidates") as model:
            self.assertEqual(rerank(rows,"exact",{"personalization_strength":0},{}),rows)
            model.assert_not_called()

    def test_search_surface_uses_only_verified_video_feedback(self):
        rows=[dict(video_id="a",title="camera",relevance_tier=100,
                   thumbnail_url="https://example.org/preview.jpg",published_at="2026-12-01T00:00:00Z")]
        events=[{"surface":"shorts","media_type":"video","title":"camera","creator":"Native creator"},
                {"surface":"music","media_type":"audio","title":"song"},
                {"surface":"search","media_type":"video","title":"lenses"}]
        with patch("backend.mobster.video_search_personalization.adapt_profile",
                   return_value={"feedback_events":events,"personalization_strength":0.65}), \
             patch("backend.mobster.video_search_personalization.engine.rank_candidates",
                   return_value=[]) as model:
            self.assertEqual(rerank(rows,"camera",{},{}),rows)
        prepared,profile=model.call_args.args
        self.assertEqual(model.call_args.kwargs["surface"],"search")
        self.assertEqual([e["title"] for e in profile["feedback_events"]],["camera","lenses"])
        self.assertTrue(all(e["surface"]=="search" and not e["creator"] for e in profile["feedback_events"]))
        self.assertEqual(events[0]["surface"],"shorts")
        self.assertEqual(prepared[0]["upload_date"],"20261201")
        self.assertEqual(prepared[0]["thumbnail"],rows[0]["thumbnail_url"])


    def test_multilingual_history_reorders_ties_without_crossing_relevance(self):
        rows=[dict(video_id="a",title="Camera equipment",relevance_tier=100),
              dict(video_id="b",title="Camera कहानी",relevance_tier=100),
              dict(video_id="c",title="Camera کہانی",relevance_tier=60)]
        profile={"personalization_strength":1,
                 "searched_queries":["kahani","story","kahaani"]}
        with patch("backend.mobster.video_search_personalization.engine.rank_candidates",
                   return_value=[{"url":"indexed-video:"+r["video_id"]} for r in rows]):
            self.assertEqual([r["video_id"] for r in rerank(rows,"camera",profile,{})],["b","a","c"])
            self.assertEqual([r["video_id"] for r in rerank(rows,"camera",{}, {})],["a","b","c"])
            self.assertEqual([r["video_id"] for r in rerank(rows,"camera",
                dict(profile,disliked_titles=["کہانی"]),{})],["a","b","c"])

    def test_history_interest_excludes_active_query_and_bounds_counts(self):
        from backend.mobster.video_search_personalization import _history_interests
        self.assertEqual(_history_interests({"searched_queries":["kahani"]*30},"कहानी"),{})
        self.assertEqual(_history_interests({"searched_queries":["kahani"]*30},"camera"),
                         {"topic:story":3})
