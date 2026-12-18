import unittest
from unittest.mock import MagicMock
from backend.mobster.video_query_expansion import variants,expanded_match
from backend.mobster.video_search import row,rank
from backend.mobster.video_index import search_index


class VideoQueryExpansionTests(unittest.TestCase):
    def test_complete_concept_and_name_preservation(self):
        self.assertTrue(expanded_match(["cricket","india"],["क्रिकेट","india"]))
        self.assertFalse(expanded_match(["cricket","india"],["क्रिकेट","pakistan"]))
        self.assertEqual(variants(["suits","6"]),[("suits","6")])
        self.assertLessEqual(len(variants(["music","science","cricket","football"])),8)

    def test_exact_matches_precede_translated_matches(self):
        exact=row("cricket india","https://example.org/watch/1",provider="Index")
        translated=row("क्रिकेट india","https://example.org/watch/2",provider="Index")
        unrelated=row("क्रिकेट pakistan","https://example.org/watch/3",provider="Index")
        self.assertEqual([r["url"] for r in rank("cricket india",[translated,unrelated,exact])],
                         [exact["url"],translated["url"]])

    def test_mixed_language_concepts_without_variant_truncation(self):
        from backend.mobster.video_query_expansion import concept_groups
        words = ["music", "science", "cricket", "india", "2026"]
        mixed = ["संगीत", "سائنس", "क्रिकेट", "india", "2026"]
        self.assertTrue(expanded_match(words, mixed))
        self.assertFalse(expanded_match(words, mixed[:-1]+["2025"]))
        self.assertFalse(expanded_match(words, mixed[:3]+["pakistan","2026"]))
        self.assertEqual(concept_groups(words)[-2:], (("india",), ("2026",)))
        self.assertEqual(concept_groups(["music"]*25), ())

    def test_numeric_intent_is_not_dropped_by_partial_match(self):
        wrong=row("music science cricket india 2025","https://example.org/watch/1",provider="Index")
        right=row("music science cricket india 2026","https://example.org/watch/2",provider="Index")
        self.assertEqual([r["url"] for r in rank("music science cricket india 2026",[wrong,right])],
                         [right["url"]])

    def test_episode_queries_do_not_expand(self):
        candidate=row("क्रिकेट S01E06","https://example.org/watch/2",provider="Index")
        self.assertEqual(rank("cricket S01E06",[candidate]),[])

    def test_index_expands_bound_query_before_pagination(self):
        db=MagicMock()
        cur=db.cursor.return_value.__enter__.return_value
        cur.fetchall.return_value=[]
        search_index(db,"cricket india",0,10)
        sql,params=cur.execute.call_args.args
        self.assertIn("admission_kind='primary_watch'",sql)
        self.assertIn("क्रिकेट",params)
        self.assertIn("india",params)
        self.assertIn(" && ",sql)
        self.assertIn(" || ",sql)
        self.assertNotIn("क्रिकेट",sql)
        self.assertEqual(params[-2:],(11,0))


    def test_romanized_topics_and_known_typos_preserve_unknown_names(self):
        self.assertTrue(expanded_match(["kahani","india"],["कहानी","india"]))
        self.assertFalse(expanded_match(["kahani","india"],["कहानी","pakistan"]))
        self.assertTrue(expanded_match(["recipie","paneer"],["recipe","paneer"]))
        self.assertIn(("kahani","gaana"),variants(["कहानी","गाना"]))
        self.assertEqual(variants(["unknownname","2026"]),[("unknownname","2026")])

    def test_single_edit_spelling_recall_preserves_other_words(self):
        from backend.mobster.video_query_expansion import spelling_match
        for query in ("pyhton", "pythn", "pythonn", "pythom"):
            self.assertTrue(spelling_match([query, "tutorial"], ["python", "tutorial"]))
        self.assertFalse(spelling_match(["pyhton", "tutoral"], ["python", "tutorial"]))
        self.assertFalse(spelling_match(["pyhton", "tutorial"], ["python", "cooking"]))
        self.assertFalse(spelling_match(["pyhton", "2026"], ["python", "2026"]))
        self.assertFalse(spelling_match(["car"], ["carp"]))
        self.assertFalse(spelling_match(["हिंदी"], ["हिन्दी"]))

    def test_spelling_rank_keeps_literal_first(self):
        exact=row("Pyhton tutorial","https://example.org/watch/1",provider="Index")
        corrected=row("Python tutorial","https://example.org/watch/2",provider="Index")
        wrong=row("Python cooking","https://example.org/watch/3",provider="Index")
        self.assertEqual([r["url"] for r in rank("pyhton tutorial",[corrected,wrong,exact])],
                         [exact["url"],corrected["url"]])

    def test_spelling_query_is_bound_and_disabled_for_numbered_intent(self):
        from backend.mobster.video_query_expansion import spelling_tsquery
        db=MagicMock()
        cur=db.cursor.return_value.__enter__.return_value
        cur.fetchall.return_value=[]
        search_index(db,"pyhton tutorial",1,10,public_index=True)
        sql,params=cur.execute.call_args.args
        self.assertIn("FROM mobster_public_video_search_document",sql)
        self.assertIn(spelling_tsquery(["pyhton","tutorial"]),params)
        self.assertNotIn("pyhton",sql)
        self.assertEqual(params[-2:],(11,10))
        search_index(db,"pyhton 2026",0,10,public_index=True)
        self.assertNotIn(" OR title_tokens @@ to_tsquery",cur.execute.call_args.args[0])

    def test_prefix_retrieval_only_for_autocomplete(self):
        db=MagicMock()
        cur=db.cursor.return_value.__enter__.return_value
        cur.fetchall.return_value=[]
        search_index(db,"camera tut",0,10,safe_only=True,suggestions=True)
        sql,params=cur.execute.call_args.args
        self.assertIn("FROM mobster_general_video_search_document",sql)
        self.assertIn("camera & tut:*",params)
        search_index(db,"camera tut",0,10)
        self.assertNotIn("tut:*",str(cur.execute.call_args.args))


    def test_spelling_in_mixed_script_and_longer_phrases(self):
        from backend.mobster.video_query_expansion import spelling_match,spelling_tsquery,spelling_groups
        query=["pyhton","की","list","reverse","कैसे","करें"]
        correct=["python","की","list","reverse","कैसे","करें"]
        self.assertTrue(spelling_match(query,correct))
        self.assertFalse(spelling_match(query,correct[:-1]))
        self.assertFalse(spelling_match(query,["python","की","list","sort","कैसे","करें"]))
        self.assertIn("'कैसे'",spelling_tsquery(query))
        self.assertEqual(spelling_groups(["pyhton","की","2026"]),())
        self.assertEqual(spelling_groups(["pyhton","की","x'|y"]),())
        self.assertEqual(spelling_groups(["alpha","bravo","charlie","delta","echoes"]),())
        self.assertEqual(spelling_groups(["pyhton"]*13),())
