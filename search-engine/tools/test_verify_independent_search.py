from datetime import datetime, timezone, timedelta
from pathlib import Path
import unittest
from unittest.mock import patch

from verify_independent_search import compare_snapshots


class CoverageDeltaTests(unittest.TestCase):
    def test_distinguishes_overlap_reobservations_and_new_domains(self):
        now = datetime.now(timezone.utc)
        past = now - timedelta(days=1)
        snapshots = {
            Path("baseline"): {"old": ("a.org", past),
                               "shared": ("a.org", past)},
            Path("historical"): {"shared": ("a.org", now),
                                 "older": ("b.org", past)},
            Path("current"): {"old": ("a.org", now),
                              "shared": ("a.org", now),
                              "new-on-old": ("b.org", now),
                              "new-on-new": ("c.org", now)},
        }
        with patch("verify_independent_search.snapshot_identities",
                   side_effect=lambda path, now: snapshots[path]):
            report = compare_snapshots(Path("current"),
                                       [Path("baseline"), Path("historical")], now)
        self.assertEqual(report, {
            "baseline_records": 3, "current_records": 4,
            "identities_not_in_baselines": 2, "overlapping_identities": 2,
            "reobserved_identities": 1, "domains_not_in_baselines": ["c.org"],
            "new_identities_on_new_domains": 1,
        })


    def test_rotation_uses_only_new_partition_and_never_publishes(self):
        import json
        import sys
        from tempfile import TemporaryDirectory
        from types import ModuleType
        from verify_independent_search import main

        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            prior=root/"prior"
            prior.mkdir()
            (prior/"download-plan.json").write_text(json.dumps({
                "crawl":"CC-MAIN-2026-47", "partitions":[{"path":"old.parquet"}]}))
            argv=["verify","--root",str(root/"new"),
                  "--binary",str(root/"node"),
                  "--rotate-from-sample",str(prior),"--dataset-mib","512"]
            with patch.object(sys,"argv",argv), \
                 patch.dict(sys.modules,{"psycopg":ModuleType("psycopg")}), \
                 patch("verify_independent_search.native_available",return_value=True), \
                 patch("verify_independent_search.lifecycle",return_value={
                     "latest_snapshot":None,"exported_records":0}) as run, \
                 patch("verify_independent_search.report"):
                self.assertEqual(main(),2)
            self.assertEqual(run.call_args.args[4],[])
            options=run.call_args.kwargs
            self.assertEqual(options["dataset_crawl"],"CC-MAIN-2026-47")
            self.assertEqual(options["dataset_mib"],512)
            self.assertEqual(options["dataset_partitions"],1)
            self.assertEqual(options["existing_samples"],[prior.resolve()])
            self.assertEqual(options["snapshot_hints"],[])
            self.assertFalse(options["wat"])
            self.assertFalse(options["federated"])
            self.assertNotIn("dsn",options)


    def test_cached_candidate_continuation_uses_existing_lifecycle(self):
        import sys
        from tempfile import TemporaryDirectory
        from types import ModuleType
        from verify_independent_search import main

        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            seeds=root/"seeds.txt"
            seeds.write_text("https://example.org/watch/one\n")
            other=root/"other.txt"
            other.write_text("https://another.org/watch/two\n")
            argv=["verify","--root",str(root/"crawl"),
                  "--binary",str(root/"node"),"--candidate-file",str(seeds),
                  "--candidate-file",str(other),"--candidate-file",str(seeds),
                  "--cycles","3","--crawl-rounds","2"]
            with patch.object(sys,"argv",argv), \
                 patch.dict(sys.modules,{"psycopg":ModuleType("psycopg")}), \
                 patch("verify_independent_search.native_available",return_value=True), \
                 patch("verify_independent_search.lifecycle",return_value={
                     "latest_snapshot":None,"exported_records":0}) as run, \
                 patch("verify_independent_search.subprocess.run") as subprocess_run, \
                 patch("verify_independent_search.report"):
                self.assertEqual(main(),2)
            self.assertEqual(run.call_args.args[4],[seeds.resolve(),other.resolve()])
            self.assertEqual(run.call_args.kwargs["cycles"],3)
            self.assertEqual(run.call_args.kwargs["crawl_rounds"],2)
            self.assertEqual(run.call_args.kwargs["interval"],300)
            self.assertNotIn("dataset_crawl",run.call_args.kwargs)
            self.assertNotIn("dsn",run.call_args.kwargs)
            subprocess_run.assert_not_called()


    def test_combined_snapshot_inputs_are_unique_and_bounded(self):
        from tempfile import TemporaryDirectory
        from verify_independent_search import evaluation_inputs

        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            primary=root/"primary"
            other=root/"other"
            primary.mkdir()
            other.mkdir()
            with patch("verify_independent_search.directory_manifest",
                       return_value=(1,30)) as read:
                result=evaluation_inputs(primary,(1,48),[other,primary,other])
                self.assertEqual(result,[(primary,(1,48)),(other,(1,30))])
                read.assert_called_once_with(other)
            with patch("verify_independent_search.directory_manifest",
                       return_value=(200,100000)):
                with self.assertRaises(ValueError):
                    evaluation_inputs(primary,(1,48),[other])
            with self.assertRaises(ValueError):
                evaluation_inputs(primary,(1,48),[root/"missing"])


    def test_result_coverage_counts_shared_identity_only_once(self):
        from verify_independent_search import result_coverage
        results=[
            {"url":"https://www.example.org/video/one?utm_source=test"},
            {"url":"https://example.org/video/two"},
            {"url":"https://another.org/watch/three"},
        ]
        self.assertEqual(result_coverage(results,{"https://example.org/video/one",
                                                  "https://example.org/video/two"}),
                         {"primary_snapshot_matches":2,"included_snapshot_only_matches":1})
        self.assertEqual(result_coverage([],set()),
                         {"primary_snapshot_matches":0,"included_snapshot_only_matches":0})


    def test_query_workloads_distinguish_smoke_and_synthetic_intent(self):
        from verify_independent_search import evaluation_queries, QUERIES, INTENT_PROBES
        probes=evaluation_queries()
        self.assertEqual([q for q, kind in probes if kind=="smoke"],list(QUERIES))
        self.assertEqual([q for q, kind in probes if kind=="synthetic_intent"],list(INTENT_PROBES))
        from verify_independent_search import MIXED_LANGUAGE_PROBES
        self.assertEqual([q for q, kind in probes if kind=="mixed_language_diagnostic"],list(MIXED_LANGUAGE_PROBES))
        self.assertEqual(len(probes),len(QUERIES)+len(INTENT_PROBES)+len(MIXED_LANGUAGE_PROBES))
        self.assertIn("AAI ko hindi translation kya hai aur iske maayne batao",MIXED_LANGUAGE_PROBES)
        self.assertTrue(any("ophen" in q for q in MIXED_LANGUAGE_PROBES))

    def test_custom_query_workload_preserves_unicode_and_order(self):
        from tempfile import TemporaryDirectory
        from verify_independent_search import evaluation_queries
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"queries.txt"
            path.write_text("  phone charging but not increasing  \n\nहिंदी कहानी\nphone charging but not increasing\n",encoding="utf-8")
            self.assertEqual(evaluation_queries(path),[
                ("phone charging but not increasing","operator_supplied"),
                ("हिंदी कहानी","operator_supplied"),
            ])
            for invalid in ("\n", "x"*301, "\n".join(str(i) for i in range(201)), "x"*65537):
                path.write_text(invalid,encoding="utf-8")
                with self.assertRaises(ValueError):
                    evaluation_queries(path)


    def test_rotation_continues_existing_root_with_cached_inputs(self):
        import json
        import sys
        from tempfile import TemporaryDirectory
        from types import ModuleType
        from verify_independent_search import main

        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            prior=root/"prior"
            prior.mkdir()
            (prior/"download-plan.json").write_text(json.dumps({
                "crawl":"CC-MAIN-2026-47","partitions":[{"path":"old.parquet"}]}))
            cache=root/"seeds.txt"
            cache.write_text("https://example.org/watch/one\n")
            argv=["verify","--root",str(root/"existing"),
                  "--binary",str(root/"node"),
                  "--rotate-from-sample",str(prior),
                  "--dataset-partitions","2","--dataset-mib","768",
                  "--candidate-file",str(cache),"--cycles","1"]
            with patch.object(sys,"argv",argv), \
                 patch.dict(sys.modules,{"psycopg":ModuleType("psycopg")}), \
                 patch("verify_independent_search.native_available",return_value=True), \
                 patch("verify_independent_search.lifecycle",return_value={
                     "latest_snapshot":None,"exported_records":0}) as run, \
                 patch("verify_independent_search.report"):
                self.assertEqual(main(),2)
            self.assertEqual(run.call_args.args[4],[cache.resolve()])
            options=run.call_args.kwargs
            self.assertEqual(options["dataset_crawl"],"CC-MAIN-2026-47")
            self.assertEqual(options["dataset_partitions"],2)
            self.assertEqual(options["existing_samples"],[prior.resolve()])
            self.assertEqual(options["cycles"],1)
            self.assertNotIn("dsn",options)


    def test_resume_verifier_from_completed_local_dataset_without_source_flags(self):
        import json
        import sys
        from tempfile import TemporaryDirectory
        from types import ModuleType
        from verify_independent_search import main
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            directory=root/"work"/"datasets"/"CC-MAIN-2026-47"
            seed=directory/"partition-000"/"seeds.txt"
            seed.parent.mkdir(parents=True)
            seed.write_text("https://example.org/watch/one\n")
            (directory/"rotation.json").write_text(json.dumps({"crawl":directory.name,
                "completed":[{"source":"old.parquet","directory":"partition-000","candidates":1}]}))
            argv=["verify","--root",str(root),"--binary",str(root/"node")]
            with patch.object(sys,"argv",argv), \
                 patch.dict(sys.modules,{"psycopg":ModuleType("psycopg")}), \
                 patch("verify_independent_search.native_available",return_value=True), \
                 patch("verify_independent_search.lifecycle",return_value={
                     "latest_snapshot":None,"exported_records":0}) as run, \
                 patch("verify_independent_search.subprocess.run") as acquire, \
                 patch("verify_independent_search.report"):
                self.assertEqual(main(),2)
            self.assertEqual(run.call_args.args[4],[])
            self.assertNotIn("dataset_crawl",run.call_args.kwargs)
            self.assertFalse(run.call_args.kwargs["wat"])
            acquire.assert_not_called()


    def test_semantic_comparison_preserves_contextual_lexical_candidates(self):
        from unittest.mock import MagicMock
        from verify_independent_search import semantic_comparison
        from mobster.video_search import row
        db=MagicMock()
        exact=row("Marine documentary","https://example.org/watch/one",provider="Mobster Index")
        exact["_publisher_description"]="Ocean currents"
        semantic=row("海流について","https://example.org/watch/two",provider="Mobster Index")
        with patch("mobster.video_semantic_search.recall",return_value=([semantic],False)) as recall:
            result=semantic_comparison(db,(MagicMock(),0.85),"ocean currents",[exact])
        self.assertEqual(result["status"],"complete")
        self.assertEqual(result["semantic_count"],1)
        self.assertEqual(result["fused_count"],2)
        self.assertEqual(result["added_identities"],1)
        self.assertFalse(result["recovered_empty_query"])
        self.assertEqual(result["fused_results"][0]["relevance_tier"],28)
        self.assertEqual(recall.call_args.kwargs,{"public_index":True})

    def test_semantic_comparison_failure_is_nonfatal(self):
        from unittest.mock import MagicMock
        from verify_independent_search import semantic_comparison
        db=MagicMock()
        with patch("mobster.video_semantic_search.recall",side_effect=RuntimeError("unavailable")):
            result=semantic_comparison(db,(MagicMock(),0.85),"ocean currents",[])
        self.assertEqual(result["status"],"unavailable")
        self.assertEqual(result["error"],"RuntimeError")
        db.transaction.assert_called_once()

    def test_optional_semantic_setup_missing_configuration_does_not_touch_database(self):
        from unittest.mock import MagicMock
        from verify_independent_search import prepare_semantic
        db=MagicMock()
        with patch("mobster.video_semantic_search.configured",return_value=None), \
             patch("verify_independent_search.report") as report:
            self.assertIsNone(prepare_semantic(db,max_batches=1,max_seconds=1))
        self.assertFalse(db.mock_calls)
        self.assertEqual(report.call_args.kwargs["status"],"not_configured")


    def test_trace_preserves_statement_and_bound_parameters(self):
        from unittest.mock import MagicMock
        from verify_independent_search import RetrievalTrace, explain_retrieval
        db=MagicMock()
        cur=db.cursor.return_value.__enter__.return_value
        cur.fetchall.return_value=[("title",)]
        trace=RetrievalTrace(db)
        sql="SELECT title FROM example WHERE title=%s"
        params=("example",)
        with trace.cursor() as cursor:
            cursor.execute(sql,params)
            self.assertEqual(cursor.fetchall(),[("title",)])
        cur.execute.assert_called_once_with(sql,params)
        db.execute.return_value.fetchone.return_value=([{"Plan":{
            "Node Type":"Limit","Plan Rows":1,"Total Cost":2.0,
            "Plans":[{"Node Type":"Index Scan","Index Name":"example_idx"}]}}],)
        plan=explain_retrieval(db,trace)
        self.assertEqual(plan["nodes"],{"Limit":1,"Index Scan":1})
        self.assertEqual(plan["indexes"],["example_idx"])
        self.assertFalse(plan["analyzed"])
        db.execute.assert_called_with("EXPLAIN (FORMAT JSON, COSTS TRUE) "+sql,params)
        self.assertGreaterEqual(trace.sql_ms,0)

    def test_profile_failure_does_not_poison_lexical_results(self):
        from unittest.mock import MagicMock
        from verify_independent_search import RetrievalTrace, explain_retrieval
        db=MagicMock()
        trace=RetrievalTrace(db)
        self.assertEqual(explain_retrieval(db,trace),{"status":"no_statement"})
        trace.statement="SELECT title FROM example"
        trace.params=()
        db.execute.side_effect=TimeoutError()
        self.assertEqual(explain_retrieval(db,trace),{"status":"unavailable","error":"TimeoutError"})

    def test_optional_global_discovery_uses_existing_lifecycle(self):
        import sys
        from tempfile import TemporaryDirectory
        from types import ModuleType
        from verify_independent_search import main, sample_global_cdx
        with TemporaryDirectory() as tmp:
            argv=["verify","--root",tmp,"--binary","node","--wat",
                  "--lightweight-cdx","CC-MAIN-2026-47"]
            with patch.object(sys,"argv",argv), \
                 patch.dict(sys.modules,{"psycopg":ModuleType("psycopg")}), \
                 patch("verify_independent_search.native_available",return_value=True), \
                 patch("verify_independent_search.lifecycle",return_value={
                     "latest_snapshot":None,"exported_records":0}) as run, \
                 patch("verify_independent_search.report"):
                self.assertEqual(main(),2)
            self.assertTrue(run.call_args.kwargs["wat"])
            self.assertEqual(run.call_args.kwargs["lightweight_cdx"],"CC-MAIN-2026-47")
            self.assertIs(run.call_args.kwargs["run_cdx"],sample_global_cdx)
            self.assertFalse(run.call_args.kwargs["federated"])
            self.assertNotIn("dsn",run.call_args.kwargs)
