import unittest
from unittest.mock import MagicMock
from backend.mobster.video_semantic_search import literal, recall
from backend.mobster.video_search import row, rank, identity

class SemanticTests(unittest.TestCase):
    def test_automatic_embedding_obeys_visibility_and_shared_reservation(self):
        from backend.mobster.video_semantic_search import refresh_public
        connect,encoder=MagicMock(),MagicMock()
        db=connect.return_value.__enter__.return_value
        reservation=db.execute.return_value.fetchone
        reservation.return_value=(False,)
        self.assertIsNone(refresh_public(connect,encoder))
        encoder.encode.assert_not_called()
        reservation.return_value=(True,)
        cur=db.cursor.return_value.__enter__.return_value
        cur.fetchall.return_value=[('id','Glacier erosion',None)]
        cur.rowcount=1
        encoder.encode.return_value=['[1]']
        self.assertEqual(refresh_public(connect,encoder)['written'],1)
        for call in cur.execute.call_args_list:
            self.assertIn('FROM mobster_public_video_search_document',call.args[0])

    def test_refresh_failure_does_not_discard_next_request_or_leak_queries(self):
        from backend.mobster.video_demand import Discovery
        from unittest.mock import patch
        service=Discovery(MagicMock(),b'x'*32,[],public_index=True,semantic=(MagicMock(),0.85))
        self.addCleanup(service.close)
        with patch('backend.mobster.video_semantic_search.refresh_public',
                   side_effect=[RuntimeError('private text'),{'written':8,'next_after_key':'abc'}]):
            with self.assertLogs(level='WARNING') as logs:
                service._refresh()
            self.assertNotIn('private text',str(logs.output))
            self.assertFalse(service.refresh_needed.is_set())
            service._refresh()
            self.assertTrue(service.refresh_needed.is_set())

    def test_vector_validation(self):
        self.assertTrue(literal([1]+[0]*383).startswith("[1,"))
        with self.assertRaises(ValueError): literal([0]*384)
        with self.assertRaises(ValueError): literal([float("nan")]*384)

    def test_cross_language_lower_tier_and_episode_guard(self):
        en=row("Butter chicken recipe","https://example.org/watch/1",provider="Index")
        jp=row("バターチキンカレー","https://example.org/watch/2",provider="Index")
        self.assertEqual(len(rank("butter chicken",[jp])),0)
        self.assertEqual([r["url"] for r in rank("butter chicken",[jp,en],semantic_keys={identity(jp["url"])})],
                         [en["url"],jp["url"]])
        self.assertEqual(rank("Suits S01E06",[jp],semantic_keys={identity(jp["url"])}),[])

    def test_recall_threshold_and_admission(self):
        db=MagicMock(); encoder=MagicMock()
        encoder.model_id="model"; encoder.encode.return_value=["[1]"]
        cur=db.cursor.return_value.__enter__.return_value
        cur.fetchall.return_value=[
            ("バターチキンカレー","https://example.org/watch/1","https://example.org/cover.jpg",None,None,0.91,None),
            ("Other","https://example.org/watch/2","https://example.org/cover.jpg",None,None,0.5,None)]
        results,_=recall(db,encoder,0.85,"butter chicken",0,2)
        self.assertEqual(len(results),1)
        self.assertIn("admission_kind='primary_watch'",cur.execute.call_args.args[0])
        self.assertEqual(recall(db,encoder,0.85,"Suits S01E06",0,2),([],False))

    def test_cross_script_concepts_beat_unrelated_model_hits(self):
        from backend.mobster.video_search import topic_query
        wrong=row('How Glaciers Move','https://example.org/watch/wrong',provider='Index')
        right=row('Ashes Cricket Highlights','https://example.org/watch/right',provider='Index')
        keys={identity(wrong['url'])}
        for query in ('کرکٹ کی جھلکیاں','क्रिकेट की हाइलाइट्स'):
            self.assertEqual([r['url'] for r in rank(query,[wrong,right],semantic_keys=keys)],[right['url']])
            self.assertEqual(rank(query,[wrong],semantic_keys=keys),[])
        for query in ('दिल की बात','गीत का नाम','کسی کی بات','cricket season 2'):
            self.assertEqual(topic_query(query),query)
        related=dict(right,title='Ashes at Lords',_publisher_description='Cricket highlights')
        result=rank('کرکٹ کی جھلکیاں',[related],semantic_keys={identity(right['url'])})
        self.assertEqual(result[0]['url'],right['url'])
        self.assertNotIn('_publisher_description',result[0])


    def test_passage_preserves_title_and_bounds_multilingual_description(self):
        from backend.mobster.video_semantic_search import passage
        self.assertEqual(passage("Ocean currents",None),"Ocean currents")
        self.assertEqual(passage("Ocean currents",""),"Ocean currents")
        self.assertEqual(passage("Ocean currents","समुद्र की धाराएँ"),"Ocean currents\nसमुद्र की धाराएँ")
        self.assertEqual(passage("Ocean currents","海"*300+"x"*100),"Ocean currents\n"+"海"*300+"x"*100)
        self.assertEqual(len(passage("x"*300,"y"*1024)),512)
        with self.assertRaises(ValueError):
            passage("Ocean currents","海"*400)

    def test_backfill_binds_description_provenance_and_current_observation(self):
        from backend.mobster.video_semantic_search import refresh_batch
        db=MagicMock(); encoder=MagicMock()
        encoder.model_id="model"
        encoder.encode.return_value=["[1]","[2]"]
        cur=db.cursor.return_value.__enter__.return_value
        cur.fetchall.return_value=[("a","Ocean currents","समुद्र की धाराएँ"),("b","Moon",None)]
        cur.rowcount=1
        result=refresh_batch(db,encoder,limit=2,after_key="0")
        encoder.encode.assert_called_once_with(["Ocean currents\nसमुद्र की धाराएँ","Moon"])
        self.assertEqual(result,{"scanned":2,"written":2,"next_after_key":"b"})
        select,first,second=cur.execute.call_args_list
        self.assertIn("v.source_description IS DISTINCT FROM d.video_description",select.args[0])
        self.assertIn("video_description IS NOT DISTINCT FROM %s",first.args[0])
        self.assertIn("source_description=excluded.source_description",first.args[0])
        self.assertEqual(first.args[1],("model","[1]","a","Ocean currents","समुद्र की धाराएँ"))
        self.assertEqual(second.args[1],("model","[2]","b","Moon",None))
        self.assertTrue(all(sql.count("%s")==len(params) for sql,params in (call.args for call in cur.execute.call_args_list)))

    def test_semantic_recall_joins_current_description_and_public_visibility(self):
        db=MagicMock(); encoder=MagicMock()
        encoder.model_id="model"; encoder.encode.return_value=["[1]"]
        cur=db.cursor.return_value.__enter__.return_value
        cur.fetchall.return_value=[]
        self.assertEqual(recall(db,encoder,0.85,"समुद्र की धाराएँ",0,10,public_index=True),([],False))
        sql,params=cur.execute.call_args.args
        self.assertIn("JOIN mobster_public_video_search_document d",sql)
        self.assertIn("v.source_description IS NOT DISTINCT FROM d.video_description",sql)
        self.assertIn("v.source_title=d.title",sql)
        self.assertEqual(sql.count("%s"),len(params))
        encoder.encode.assert_called_once_with(["समुद्र की धाराएँ"],query=True)
