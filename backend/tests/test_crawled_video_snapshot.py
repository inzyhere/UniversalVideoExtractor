import json
import unittest
import tempfile
from pathlib import Path
from datetime import datetime,timezone,timedelta
from backend.mobster.crawled_video_snapshot import parse_snapshot, directory_manifest, directory_batches

class CrawlProjectionTests(unittest.TestCase):
    def test_actual_observation_time_and_filter(self):
        now=datetime(2026,12,14,tzinfo=timezone.utc)
        base={"url":"https://example.org/watch/one","fetchedUrl":"https://example.org/watch/one",
              "title":"Video","thumbnail":"https://example.org/image.jpg","duration":"PT1M",
              "publishedAt":"","observedAt":int((now-timedelta(days=1)).timestamp())}
        records=[base,dict(base,url="https://other.org/watch/one"),
                 dict(base,url="https://example.org/articles/video/one"),
                 dict(base,url="https://example.org/watch/old",observedAt=1)]
        docs=parse_snapshot(json.dumps({"version":1,"kind":"crawler_video_snapshot","admission":"primary-video-v1","records":records}).encode(),now)
        self.assertEqual(len(docs),1)
        self.assertEqual(docs[0][-1],now-timedelta(days=1))
        self.assertEqual(docs[0][6],60)

    def test_legacy_snapshot_rejected(self):
        with self.assertRaises(ValueError):
            parse_snapshot(json.dumps({"version":1,"kind":"crawler_video_snapshot","records":[]}).encode())

    def test_shard_manifest_and_incomplete_directory(self):
        now=datetime(2026,12,14,tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)
            manifest={"version":1,"kind":"crawler_video_snapshot_manifest","admission":"primary-video-v1","shards":1,"records":1,"shardRows":500}
            (path/"manifest.json").write_text(json.dumps(manifest))
            with self.assertRaises(ValueError): directory_manifest(path)
            record={"url":"https://example.org/watch/one","fetchedUrl":"https://example.org/watch/one","title":"Video","thumbnail":"https://example.org/thumb.jpg","observedAt":int(now.timestamp())}
            shard={"version":1,"kind":"crawler_video_snapshot","admission":"primary-video-v1","records":[record]}
            (path/"part-000000.json").write_text(json.dumps(shard))
            counts=directory_manifest(path)
            self.assertEqual(counts,(1,1))
            self.assertEqual(len(list(directory_batches(path,counts,now))[0]),1)
            shard["records"]=[]
            (path/"part-000000.json").write_text(json.dumps(shard))
            with self.assertRaises(ValueError): list(directory_batches(path,counts,now))

    def test_empty_snapshot_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)
            (path/"manifest.json").write_text(json.dumps({"version":1,"kind":"crawler_video_snapshot_manifest","admission":"primary-video-v1","shards":0,"records":0,"shardRows":500}))
            self.assertEqual(directory_manifest(path),(0,0))
            self.assertEqual(list(directory_batches(path,(0,0),datetime.now(timezone.utc))),[])

    def test_branding_images_and_generic_site_title_rejected(self):
        now=datetime(2026,12,14,tzinfo=timezone.utc)
        base={"url":"https://example.org/watch/one","fetchedUrl":"https://example.org/watch/one",
              "title":"Butter chicken recipe","thumbnail":"https://example.org/covers/123.jpg",
              "observedAt":int(now.timestamp())}
        records=[base,
                 dict(base,url="https://example.org/watch/two",title="Example"),
                 dict(base,url="https://example.org/watch/three",thumbnail="https://example.org/brand/company-logo.png"),
                 dict(base,url="https://example.org/watch/four",thumbnail="https://example.org/images/banners/home/LargeDisplay.jpg")]
        docs=parse_snapshot(json.dumps({"version":1,"kind":"crawler_video_snapshot",
            "admission":"primary-video-v1","records":records}).encode(),now)
        self.assertEqual([doc[4] for doc in docs],["Butter chicken recipe"])


    def test_projection_preserves_newer_observations_and_skips_identical_updates(self):
        from unittest.mock import MagicMock
        from backend.mobster.crawled_video_snapshot import import_snapshot
        connection=MagicMock()
        doc=("key","https://example.org/watch/one","https://example.org/watch/one",
             "example.org","Video","https://example.org/thumb.jpg",60,None,None,None,
             datetime(2026,12,14,tzinfo=timezone.utc))
        self.assertEqual(import_snapshot(connection,[doc]),1)
        sql,rows=connection.cursor.return_value.__enter__.return_value.executemany.call_args.args
        self.assertEqual(rows,[(*doc[:-1],None,doc[-1])])
        self.assertIn("video_description=CASE",sql)
        self.assertIn("excluded.video_description IS NOT NULL",sql)
        self.assertIn("observed_at<=excluded.observed_at",sql)
        self.assertIn("observed_at<excluded.observed_at",sql)
        self.assertIn("IS DISTINCT FROM",sql)
        self.assertIn("excluded.admission_kind",sql)


    def test_diagnostics_reconcile_records_without_changing_admission(self):
        now=datetime(2026,12,14,tzinfo=timezone.utc)
        base={"url":"https://example.org/watch/one",
              "fetchedUrl":"https://example.org/watch/one",
              "title":"Butter chicken recipe",
              "thumbnail":"https://example.org/covers/123.jpg",
              "observedAt":int(now.timestamp())}
        records=[base, dict(base),
                 None,
                 dict(base,url="not-a-url"),
                 dict(base,url="https://other.org/watch/one"),
                 dict(base,url="https://example.org/articles/video/one"),
                 dict(base,thumbnail=""),
                 dict(base,observedAt="invalid"),
                 dict(base,observedAt=1),
                 dict(base,title="Example")]
        raw=json.dumps({"version":1,"kind":"crawler_video_snapshot",
                        "admission":"primary-video-v1","records":records}).encode()
        counts={}
        docs=parse_snapshot(raw,now,diagnostics=counts)
        self.assertEqual(docs,parse_snapshot(raw,now))
        self.assertEqual(len(docs),1)
        self.assertEqual(counts.pop("raw_records"),len(records))
        self.assertEqual(sum(counts.values()),len(records))
        for reason in ("eligible_within_shard","duplicate_within_shard",
                       "invalid_record","invalid_public_url","cross_origin",
                       "document_or_navigation","invalid_thumbnail",
                       "invalid_observation_time","outside_freshness_window"):
            self.assertEqual(counts[reason],1)
        self.assertEqual(counts.get("invalid_video_row",0)+
                         counts.get("nonspecific_video_metadata",0),1)


    def test_description_completeness_counts_only_selected_eligible_rows(self):
        now=datetime(2026,12,14,tzinfo=timezone.utc)
        base={"url":"https://example.org/watch/one","fetchedUrl":"https://example.org/watch/one",
              "title":"Ocean currents documentary","thumbnail":"https://example.org/covers/123.jpg",
              "observedAt":int((now-timedelta(days=1)).timestamp())}
        def record(name,**kw):
            url="https://example.org/watch/"+name
            return dict(base,url=url,fetchedUrl=url,**kw)
        records=[base,dict(base,description="समुद्र की धाराएँ",observedAt=int(now.timestamp())),
                 record("two",description="海"*400),
                 record("three",description=123),record("four"),
                 record("five",description="\x00"),
                 dict(base,url="invalid",description="not eligible")]
        raw=json.dumps({"version":1,"kind":"crawler_video_snapshot",
                        "admission":"primary-video-v1","records":records}).encode()
        counts={}
        docs=parse_snapshot(raw,now,metadata_diagnostics=counts)
        self.assertEqual(docs,parse_snapshot(raw,now))
        self.assertEqual(len(docs),5)
        self.assertEqual(counts,{"description_present":1,"description_invalid":3,"description_missing":1})


    def test_description_persistence_accepts_legacy_and_rejects_malformed_metadata(self):
        from unittest.mock import MagicMock
        from backend.mobster.crawled_video_snapshot import import_snapshot
        db=MagicMock()
        stamp=datetime(2026,12,14,tzinfo=timezone.utc)
        base=("key","https://example.org/watch/one","https://example.org/watch/one",
              "example.org","Ocean currents","https://example.org/cover.jpg",60,None,None,None)
        rows=[(*base,stamp),(*base," समुद्र की धाराएँ ",stamp),
              (*base,"",stamp),(*base,"海"*400,stamp)]
        self.assertEqual(import_snapshot(db,rows),4)
        sql,params=db.cursor.return_value.__enter__.return_value.executemany.call_args.args
        self.assertEqual([r[10] for r in params],[None,"समुद्र की धाराएँ","",None])
        self.assertTrue(all(len(r)==12 and r[-1]==stamp for r in params))
        self.assertEqual(sql.count("%s"),12)
        with self.assertRaises(ValueError):
            import_snapshot(db,[base])

    def test_identical_observation_enriches_legacy_snapshot_row(self):
        now=datetime(2026,12,14,tzinfo=timezone.utc)
        base={"url":"https://example.org/watch/one","fetchedUrl":"https://example.org/watch/one",
              "title":"Ocean currents documentary","thumbnail":"https://example.org/cover.jpg",
              "observedAt":int(now.timestamp())}
        for records in ([base,dict(base,description="Ocean circulation")],
                        [dict(base,description="Ocean circulation"),base]):
            raw=json.dumps({"version":1,"kind":"crawler_video_snapshot",
                            "admission":"primary-video-v1","records":records}).encode()
            docs=parse_snapshot(raw,now)
            self.assertEqual(len(docs),1)
            self.assertEqual(docs[0][10],"Ocean circulation")
            self.assertEqual(docs[0][-1],now)

    def test_native_description_update_and_view_preserve_freshness(self):
        from backend.tests.native_postgres import NativePostgres,native_available
        from backend.mobster.migrations import apply_migrations
        from backend.mobster.crawled_video_snapshot import import_snapshot
        if not native_available():
            self.skipTest("native PostgreSQL unavailable")
        try:
            import psycopg
        except ImportError:
            self.skipTest("psycopg unavailable")
        with tempfile.TemporaryDirectory() as tmp:
            pg=NativePostgres(tmp)
            try:
                with psycopg.connect(pg.get_uri()) as db:
                    apply_migrations(db)
                    stamp=datetime.now(timezone.utc)-timedelta(minutes=2)
                    base=("description-test","https://example.org/watch/one",
                          "https://example.org/watch/one","example.org","Ocean currents",
                          "https://example.org/cover.jpg",60,None,None,None)
                    def stored():
                        return db.execute("SELECT video_description,observed_at FROM mobster_public_video_search_document WHERE canonical_key=%s",(base[0],)).fetchone()
                    import_snapshot(db,[(*base,stamp)])
                    self.assertEqual(stored(),(None,stamp))
                    import_snapshot(db,[(*base,"Ocean circulation",stamp)])
                    self.assertEqual(stored(),("Ocean circulation",stamp))
                    import_snapshot(db,[(*base,stamp)])
                    import_snapshot(db,[(*base,"Older description",stamp-timedelta(seconds=1))])
                    self.assertEqual(stored(),("Ocean circulation",stamp))
                    import_snapshot(db,[(*base,"",stamp)])
                    self.assertEqual(stored(),("",stamp))
                    import_snapshot(db,[(*base,"New description",stamp)])
                    later=stamp+timedelta(seconds=1)
                    import_snapshot(db,[(*base,later)])
                    self.assertEqual(stored(),(None,later))
                    db.execute("UPDATE mobster_video_search_document SET admission_kind='legacy' WHERE canonical_key=%s",(base[0],))
                    self.assertIsNone(stored())
            finally:
                pg.cleanup()
