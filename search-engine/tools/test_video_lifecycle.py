from contextlib import closing
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from video_lifecycle import lifecycle, checked_database_url, expand_scope, update_discovery_schedule


class LifecycleTests(unittest.TestCase):

    def test_wat_operator_sampling_and_persisted_server_backoff(self):
        import json
        from urllib.error import HTTPError
        from video_lifecycle import pending_wat
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            error=HTTPError("https://data.commoncrawl.org/",429,"busy",
                            {"Retry-After":"7200"},None)
            with patch("mobster.video_open_web.snapshot_candidates",side_effect=error) as acquire:
                path,urls=pending_wat(root,now=100)
                self.assertEqual(urls,[])
                acquire.assert_called_once_with(samples=8)
                self.assertEqual(json.loads(path.read_text())["next_due"],7300)
                self.assertEqual(pending_wat(root,now=4000)[1],[])
                acquire.assert_called_once()

    def test_wat_batch_persists_until_acknowledged_and_respects_due(self):
        import json
        from video_lifecycle import pending_wat
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            url="https://new.org/programs/ocean"
            calls=[]
            def acquire():
                calls.append(1)
                return [url,url,"https://example.org/search/videos"]
            path,urls=pending_wat(root,acquire=acquire,now=100)
            self.assertEqual(urls,[url])
            self.assertEqual(pending_wat(root,acquire=acquire,now=101)[1],[url])
            state=json.loads(path.read_text())
            state["urls"]=[]
            path.write_text(json.dumps(state))
            self.assertEqual(pending_wat(root,acquire=acquire,now=102)[1],[])
            self.assertEqual(len(calls),1)
            self.assertEqual(pending_wat(root,acquire=acquire,now=21700)[1],[url])
            self.assertEqual(len(calls),2)

    def test_stale_unacknowledged_wat_hints_do_not_block_new_batches(self):
        import json
        from video_lifecycle import pending_wat
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            old="https://old.org/programs/clip"
            new="https://new.org/programs/clip"
            path,urls=pending_wat(root,acquire=lambda:[old],now=100)
            self.assertEqual(urls,[old])
            self.assertEqual(pending_wat(root,acquire=lambda:[new],now=86499)[1],[old])
            self.assertEqual(pending_wat(root,acquire=lambda:[new],now=86500)[1],[new])
            self.assertEqual(json.loads(path.read_text())["expires_at"],172900)
            # Old version-one checkpoints remain readable.
            path.write_text(json.dumps({"version":1,"next_due":21700,"urls":[old]}))
            self.assertEqual(pending_wat(root,acquire=lambda:[new],now=86500)[1],[new])

    def test_wat_failure_does_not_interrupt_existing_cycle(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            hosts=root/"hosts"
            hosts.write_text("example.org\n")
            def unavailable():
                raise TimeoutError()
            def crawl(*args,**kwargs):
                self.assertEqual(kwargs["wat_candidates"],[])
                self.assertIn("example.org",args[3])
                return {"latest_snapshot":None,"database_applied":False}
            result=lifecycle(root/"binary",root/"data",root/"work",hosts,[],
                             auto_discover=True,wat=True,run_wat=unavailable,run_cycle=crawl)
            self.assertEqual(result["status"],"ok")
            self.assertFalse(result["database_applied"])

    def test_wat_nonstandard_seed_expands_existing_crawl_scope(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            hosts=root/"hosts"
            hosts.write_text("example.org\n")
            allowed="https://example.org/programs/ocean"
            unknown="https://new.org/programs/ocean"
            def crawl(*args,**kwargs):
                self.assertIn("example.org",args[3])
                self.assertIn("new.org",args[3])
                self.assertNotIn(unknown,args[4])
                self.assertEqual(kwargs["wat_candidates"],[allowed,unknown])
                return {"latest_snapshot":None,"database_applied":False}
            result=lifecycle(root/"binary",root/"data",root/"work",hosts,[],
                             auto_discover=True,wat=True,run_wat=lambda:[allowed,unknown],run_cycle=crawl)
            self.assertFalse(result["database_applied"])

    def test_autonomous_wat_start_without_host_file(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            url="https://new.org/programs/ocean"
            def crawl(*args,**kwargs):
                self.assertEqual(args[3],["new.org"])
                self.assertEqual(kwargs["wat_candidates"],[url])
                return {"latest_snapshot":None,"database_applied":False}
            lifecycle(root/"binary",root/"data",root/"work",None,[],
                      auto_discover=True,wat=True,run_wat=lambda:[url],
                      run_cycle=crawl)

    def test_default_local_repeated_cycle(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            hosts=root/"hosts"
            hosts.write_text("example.org\n")
            calls=[]
            def crawl(*args,**kw):
                calls.append(args[3])
                return {"latest_snapshot":None,"database_applied":False}
            out=lifecycle(root/"binary",root/"data",root/"work",hosts,[],cycles=2,
                          run_cycle=crawl,sleep=lambda _:None,
                          run_publish=lambda *a,**k:self.fail("unexpected write"))
            self.assertEqual(len(calls),2)
            self.assertEqual(out["cycle"],2)
            self.assertFalse(out["database_applied"])

    def test_automatic_scope_is_persisted_and_bounded(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            extra=[f"https://p{i}.org/watch/{j}" for i in range(40) for j in range(2)]
            first,batch,added=expand_scope(root,root,["base.org"],extra)
            self.assertEqual(len(added),12)
            self.assertEqual(len(first),13)
            second,batch,added=expand_scope(root,root,["base.org"],extra)
            self.assertTrue(set(first)<=set(second))
            self.assertEqual(len(second),25)
            self.assertLessEqual(len(batch),32)

    def test_archive_bootstrap_feeds_live_discovery_not_database(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            host=root/"hosts"
            host.write_text("base.org\n")
            source=root/"local.parquet"
            source.touch()
            url="https://new.org/watch/single"
            def archive(paths,work,binary,**kw):
                self.assertEqual(paths,[source])
                return [url]
            def crawl(binary,data,work,hosts,extra,**kw):
                self.assertIn("new.org",hosts)
                self.assertIn(url,extra)
                self.assertEqual(kw["archive_candidates"],[url])
                return {"latest_snapshot":None,"database_applied":False}
            out=lifecycle(root/"binary",root/"data",root/"work",host,[],
                          auto_discover=True,archive_parquet=[source],
                          run_archive=archive,run_cycle=crawl)
            self.assertFalse(out["database_applied"])

    def test_historical_snapshot_hints_use_existing_live_frontier(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            url="https://new.org/programs/ocean"
            def crawl(binary,data,work,hosts,extra,**kw):
                self.assertIn("new.org",hosts)
                self.assertEqual(kw["archive_candidates"],[url])
                self.assertIn(url,extra)
                return {"latest_snapshot":None,"database_applied":False}
            result=lifecycle(root/"binary",root/"data",root/"work",None,[],
                             auto_discover=True,snapshot_hints=[url,url,
                                 "https://www.youtube.com/watch?v=abcdefghijk"],
                             run_cycle=crawl)
            self.assertFalse(result["database_applied"])

    def test_endpoint_mismatch_and_default_environment(self):
        with patch.dict("os.environ",{"DATABASE_URL":"postgresql://a:b@production.neon.tech/db"},clear=True):
            with self.assertRaises(ValueError): checked_database_url("production.neon.tech")
        with patch.dict("os.environ",{"MOBSTER_REHEARSAL_DATABASE_URL":"postgresql://a:b@rehearsal.neon.tech/db"},clear=True):
            with self.assertRaises(ValueError): checked_database_url("production.neon.tech")
            self.assertTrue(checked_database_url("rehearsal.neon.tech").endswith("/db"))

    def test_registry_grows_past_legacy_cap_and_rotates_old_hosts(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            legacy=[f"p{i}.org" for i in range(256)]
            (root/"automatic-crawl-hosts.txt").write_text("\n".join(legacy)+"\n")
            new="https://new.org/watch/a"
            hosts,batch,added=expand_scope(root,root,[legacy[0]],[],[new])
            self.assertEqual(len(hosts),257)
            self.assertIn("new.org",added)
            self.assertIn("new.org",batch)
            visited=set(batch)
            for _ in range(10):
                hosts,batch,_=expand_scope(root,root,[legacy[0]],[],[new])
                self.assertLessEqual(len(batch),32)
                visited.update(batch)
            self.assertEqual(set(hosts),visited)
            self.assertEqual(len(hosts),257)

    def test_due_cooldowns_and_fair_discovery_lane(self):
        import sqlite3
        import json
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            hosts=[f"p{i}.org" for i in range(60)]
            (root/"automatic-crawl-hosts.txt").write_text("\n".join(hosts)+"\n")
            expand_scope(root,root,[hosts[0]],[],now=100)
            state_dir=root/"publisher-state"
            state_dir.mkdir()
            (state_dir/(hosts[0]+".json")).write_text(json.dumps({
                "origin":"https://"+hosts[0],"urls":[],"next_run":1000,"yield_score":100}))
            update_discovery_schedule(root,[hosts[0]])
            with closing(sqlite3.connect(root/"publisher-registry.sqlite")) as db, db:
                db.execute("UPDATE publisher SET yield_score=100 WHERE id>40")
            _,batch,_=expand_scope(root,root,[hosts[0]],[],now=200)
            self.assertNotIn(hosts[0],batch)
            self.assertTrue(set(hosts[40:])&set(batch))
            self.assertTrue(set(hosts[1:40])&set(batch))
            self.assertEqual(len(batch),32)


    def test_optional_cdx_directory_failure_keeps_federated_crawl_running(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            hosts=root/"hosts"
            hosts.write_text("base.org\n")
            url="https://peer.tube/videos/watch/abc"
            def catalogue(path):
                return [url]
            def crawl(binary,data,work,approved,extra,**options):
                self.assertIn(url,extra)
                self.assertIn("peer.tube",approved)
                self.assertEqual(options["catalogue_candidates"],[url])
                self.assertNotIn("cdx_work",options)
                return {"latest_snapshot":None,"database_applied":False}
            with patch("video_lifecycle.latest_collection",side_effect=TimeoutError()):
                out=lifecycle(root/"binary",root/"data",root/"work",hosts,[],
                              auto_discover=True,federated=True,lightweight_cdx="latest",
                              run_catalogue=catalogue,run_topics=lambda *a,**k:[],run_cycle=crawl)
            self.assertEqual(out["cdx_collection_status"],"unavailable")
            self.assertFalse(out["database_applied"])


    def test_failed_publication_recovers_existing_export_without_crawl(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            hosts=root/"hosts"
            hosts.write_text("example.org\n")
            work=root/"work"
            snapshot=work/"exports"/"snapshot-1"
            snapshot.mkdir(parents=True)
            dsn="postgresql://user:secret@rehearsal.neon.tech/db"
            args=(root/"binary",root/"data",work,hosts,[])
            def crawl(*args,**kwargs):
                return {"latest_snapshot":str(snapshot)}
            def failed_publish(*args,**kwargs):
                raise OSError("temporarily unavailable")
            with self.assertRaises(RuntimeError):
                lifecycle(*args,dsn=dsn,run_cycle=crawl,run_publish=failed_publish)
            checkpoint=work/"pending-publication.json"
            self.assertTrue(checkpoint.exists())
            self.assertNotIn("secret",checkpoint.read_text())
            def publish(path,scope,connection,**kwargs):
                self.assertEqual(path,snapshot)
                self.assertEqual(scope,{"example.org"})
                self.assertEqual(connection,dsn)
                return {"eligible":3,"database_applied":True,"embeddings_written":0}
            result=lifecycle(*args,dsn=dsn,
                             run_cycle=lambda *a,**k:self.fail("unexpected recrawl"),
                             run_publish=publish)
            self.assertTrue(result["publication_recovered"])
            self.assertEqual(result["eligible"],3)
            self.assertFalse(checkpoint.exists())

    def test_pending_export_cannot_be_retargeted_or_published_in_local_mode(self):
        from video_lifecycle import save_pending_publication
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            hosts=root/"hosts"
            hosts.write_text("example.org\n")
            work=root/"work"
            snapshot=work/"exports"/"snapshot-1"
            snapshot.mkdir(parents=True)
            save_pending_publication(work,"postgresql://u:p@rehearsal.neon.tech/db",snapshot)
            args=(root/"binary",root/"data",work,hosts,[])
            def no_publish(*a,**k):
                self.fail("unexpected publication")
            with self.assertRaises(RuntimeError):
                lifecycle(*args,dsn="postgresql://u:p@other.neon.tech/db",
                          run_cycle=lambda *a,**k:self.fail("unexpected crawl"),
                          run_publish=no_publish)
            result=lifecycle(*args,run_cycle=lambda *a,**k:{"latest_snapshot":None},
                             run_publish=no_publish)
            self.assertFalse(result["database_applied"])
            self.assertTrue((work/"pending-publication.json").exists())


    def test_idle_cycle_preserves_last_export_from_same_invocation(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            hosts=root/"hosts"
            hosts.write_text("example.org\n")
            results=iter([
                {"latest_snapshot":"first","exported_records":3},
                {"latest_snapshot":"second","exported_records":5},
                {"latest_snapshot":None,"exported_records":0},
            ])
            intervals=[]
            result=lifecycle(root/"binary",root/"data",root/"work",hosts,[],
                             cycles=3,interval=300,sleep=intervals.append,
                             run_cycle=lambda *a,**kw:next(results))
            self.assertIsNone(result["latest_snapshot"])
            self.assertEqual(result["last_exported_snapshot"],"second")
            self.assertEqual(result["last_exported_records"],5)
            self.assertEqual(intervals,[300,300])
            idle=lifecycle(root/"binary",root/"data",root/"work",hosts,[],
                           run_cycle=lambda *a,**kw:{"latest_snapshot":None})
            self.assertIsNone(idle["last_exported_snapshot"])
            self.assertEqual(idle["last_exported_records"],0)


    def test_singleton_exploration_survives_inventory_truncation(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            primary=[f"https://multi{i}.org/watch/{j}" for i in range(220)
                     for j in range(2)]
            singleton=[f"https://single{i}.org/watch/one" for i in range(20)]
            first,selected,added=expand_scope(root,root,[],primary+singleton)
            self.assertEqual(len(added),12)
            self.assertEqual(sum(h.startswith("single") for h in added),3)
            self.assertEqual(sum(h.startswith("multi") for h in added),9)
            self.assertEqual(set(first),set(selected))
            second,_,added2=expand_scope(root,root,[],primary+singleton)
            self.assertEqual(len(second),24)
            self.assertEqual(sum(h.startswith("single") for h in added2),3)
            self.assertFalse(set(added)&set(added2))

    def test_singleton_only_pool_rotates_without_manual_publishers(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            urls=[f"https://single{i}.org/watch/one" for i in range(18)]
            hosts,_,added=expand_scope(root,root,[],urls)
            self.assertEqual(len(added),12)
            hosts,_,added2=expand_scope(root,root,[],urls)
            self.assertEqual(len(hosts),18)
            self.assertEqual(len(added2),6)
            self.assertFalse(set(added)&set(added2))


    def test_cli_cached_continuation_does_not_force_wat(self):
        import sys
        from video_lifecycle import main
        base=["lifecycle","--binary","node","--data","data","--work","work"]
        for flags, expected in [
            ([],True),
            (["--candidates","seeds.txt"],False),
            (["--candidates","seeds.txt","--wat"],True),
            (["--no-wat"],False),
            (["--dataset-crawl","CC-MAIN-2026-47"],False),
            (["--approved-hosts","hosts.txt"],False),
        ]:
            with self.subTest(flags=flags), patch.object(sys,"argv",base+flags), \
                    patch("video_lifecycle.lifecycle") as run:
                main()
                self.assertIs(run.call_args.kwargs["wat"],expected)
                self.assertIs(run.call_args.kwargs["auto_discover"],
                              "--approved-hosts" not in flags)
                self.assertIsNone(run.call_args.kwargs["dsn"])


    def test_ready_frontier_rounds_reuse_existing_cycle_without_extra_sleep(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            hosts=root/"hosts"
            hosts.write_text("example.org\n")
            def crawl(*args,**kwargs):
                self.assertEqual(kwargs["rounds"],3)
                return {"latest_snapshot":None}
            lifecycle(root/"binary",root/"data",root/"work",hosts,[],
                      crawl_rounds=3,run_cycle=crawl,
                      sleep=lambda _:self.fail("unexpected inter-round lifecycle sleep"))
            with self.assertRaises(ValueError):
                lifecycle(root/"binary",root/"data",root/"work",hosts,[],
                          crawl_rounds=0,run_cycle=crawl)


    def test_alternate_exact_origins_do_not_starve_new_publisher_groups(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            primary=[f"https://multi{i}.org/watch/{j}" for i in range(220)
                     for j in range(2)]
            singleton=[f"https://single{i}.org/watch/one" for i in range(20)]
            alias=["https://www.base.org/watch/one","https://www.other.org/watch/two"]
            hosts,batch,added=expand_scope(root,root,["base.org","other.org"],
                                           primary+singleton+alias)
            self.assertEqual(len(added),12)
            self.assertTrue({"www.base.org","www.other.org"}<=set(added))
            self.assertEqual(sum(h.startswith("single") for h in added),3)
            self.assertEqual(sum(h.startswith("multi") for h in added),7)
            self.assertTrue(set(added)<=set(batch))
            self.assertTrue({"base.org","other.org"}<=set(hosts))
            _,_,again=expand_scope(root,root,[],primary+singleton+alias)
            self.assertFalse(set(again)&set(added))

    def test_no_invented_alternate_origin(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            hosts,_,added=expand_scope(root,root,["base.org"],[])
            self.assertEqual(hosts,["base.org"])
            self.assertEqual(added,[])


    def test_resume_completed_local_datasets_without_download(self):
        import json
        import sys
        from video_lifecycle import main
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            work=root/"work"
            directory=work/"datasets"/"CC-MAIN-2026-47"
            cached=directory/"partition-000"/"seeds.txt"
            cached.parent.mkdir(parents=True)
            url="https://example.org/watch/one"
            cached.write_text(url+"\n")
            (directory/"rotation.json").write_text(json.dumps({"crawl":directory.name,
                "completed":[{"source":"old.parquet","directory":"partition-000","candidates":1}]}))
            other=root/"explicit.txt"
            other.write_text(url+"\nhttps://other.org/watch/two\n")
            def crawl(binary,data,work,hosts,extra,**options):
                self.assertEqual(extra,[url,"https://other.org/watch/two"])
                self.assertEqual(set(hosts),{"example.org","other.org"})
                return {"latest_snapshot":None}
            with patch("video_lifecycle.rotate") as download:
                lifecycle(root/"node",root/"data",work,None,[other,cached],
                          auto_discover=True,run_cycle=crawl)
                download.assert_not_called()
            argv=["lifecycle","--binary",str(root/"node"),"--data",str(root/"data"),
                  "--work",str(work)]
            with patch.object(sys,"argv",argv), patch("video_lifecycle.lifecycle") as run:
                main()
                self.assertFalse(run.call_args.kwargs["wat"])
                self.assertIsNone(run.call_args.kwargs["dataset_crawl"])


    def test_temporary_dataset_failure_preserves_cached_discovery_and_does_not_retry(self):
        import json
        from common_crawl_index_sample import DownloadDeferred
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            work=root/"work"
            directory=work/"datasets"/"CC-MAIN-2026-47"
            seed=directory/"partition-000"/"seeds.txt"
            seed.parent.mkdir(parents=True)
            url="https://example.org/watch/one"
            seed.write_text(url+"\n")
            (directory/"rotation.json").write_text(json.dumps({"crawl":directory.name,
                "completed":[{"source":"old.parquet","directory":"partition-000","candidates":1}]}))
            calls=[]
            def crawl(binary,data,work,hosts,extra,**options):
                self.assertEqual(extra,[url])
                self.assertIn("example.org",hosts)
                calls.append(extra)
                return {"latest_snapshot":None}
            with patch("video_lifecycle.rotate",side_effect=DownloadDeferred("backoff")) as acquire:
                out=lifecycle(root/"node",root/"data",work,None,[],auto_discover=True,
                    dataset_crawl=directory.name,cycles=2,interval=300,
                    sleep=lambda _:None,run_cycle=crawl)
                acquire.assert_called_once()
            self.assertEqual(len(calls),2)
            self.assertEqual(out["dataset_status"],"deferred")
            self.assertEqual(out["dataset_error_type"],"DownloadDeferred")
            self.assertEqual(seed.read_text(),url+"\n")

    def test_dataset_integrity_failure_remains_fatal(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            with patch("video_lifecycle.rotate",side_effect=ValueError("invalid ETag")), \
                 patch("video_lifecycle.cycle") as crawl:
                with self.assertRaisesRegex(RuntimeError,"lifecycle stopped"):
                    lifecycle(root/"node",root/"data",root/"work",None,[],
                        auto_discover=True,dataset_crawl="CC-MAIN-2026-47",run_cycle=crawl)
                crawl.assert_not_called()

    def test_temporary_dataset_error_does_not_mask_permanent_or_local_errors(self):
        from urllib.error import HTTPError, URLError
        from video_lifecycle import temporary_dataset_error
        from common_crawl_index_sample import DownloadDeferred
        for exc in (DownloadDeferred("backoff"),TimeoutError(),ConnectionError(),URLError("DNS"),
                    HTTPError("https://example.org",429,"rate limit",{},None)):
            self.assertTrue(temporary_dataset_error(exc))
        for exc in (ValueError(),PermissionError(),OSError(),RuntimeError(),
                    HTTPError("https://example.org",403,"forbidden",{},None),
                    HTTPError("https://example.org",412,"precondition failed",{},None)):
            self.assertFalse(temporary_dataset_error(exc))


    def test_dataset_backoff_survives_lifecycle_restart(self):
        from common_crawl_index_sample import DownloadDeferred
        from video_lifecycle import dataset_retry_due
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            def crawl(*args,**kw):
                return {"latest_snapshot":None}
            options=dict(auto_discover=True,dataset_crawl="CC-MAIN-2026-47",run_cycle=crawl)
            with patch("video_lifecycle.time.time",return_value=100), \
                 patch("video_lifecycle.rotate",side_effect=DownloadDeferred("busy",retry_after=7200)):
                first=lifecycle(root/"node",root/"data",root/"work",None,[],**options)
            self.assertEqual(first["dataset_retry_at"],7300)
            self.assertEqual(dataset_retry_due(root/"work"),7300)
            with patch("video_lifecycle.time.time",return_value=200), \
                 patch("video_lifecycle.rotate") as acquire:
                second=lifecycle(root/"node",root/"data",root/"work",None,[],**options)
                acquire.assert_not_called()
            self.assertEqual(second["dataset_error_type"],"persisted_backoff")
            with patch("video_lifecycle.time.time",return_value=7301), \
                 patch("video_lifecycle.rotate",return_value=[]) as acquire:
                third=lifecycle(root/"node",root/"data",root/"work",None,[],**options)
                acquire.assert_called_once()
            self.assertEqual(third["dataset_status"],"ok")

    def test_dataset_retry_checkpoint_never_shortens_existing_backoff(self):
        from common_crawl_index_sample import DownloadDeferred
        from video_lifecycle import defer_dataset, dataset_retry_due
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            self.assertEqual(defer_dataset(root,DownloadDeferred("busy",retry_after=9000),now=100),9100)
            self.assertEqual(defer_dataset(root,TimeoutError(),now=200),9100)
            self.assertEqual(dataset_retry_due(root),9100)
