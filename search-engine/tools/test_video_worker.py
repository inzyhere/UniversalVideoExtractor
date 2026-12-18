import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from video_worker import production_dsn, supervise, PRODUCTION_HOST


class WorkerTests(unittest.TestCase):
    def test_independent_wat_worker_without_catalogues_or_database(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            def crawl(*args,**kwargs):
                self.assertTrue(kwargs["wat"])
                self.assertFalse(kwargs["federated"])
                self.assertIsNone(kwargs["dsn"])
                return {"database_applied":False,"wat_candidates":6,"wat_acknowledged":3}
            result=supervise(root/"binary",root/"data",root/"work",root/"hosts",[],None,
                             once=True,wat=True,federated=False,run=crawl,clock=lambda:100)
            self.assertEqual(result["wat_acknowledged"],3)
            self.assertFalse(result["publication"])

    def test_private_endpoint_guard(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"dsn"
            path.write_text(f"postgresql://user:password@{PRODUCTION_HOST}/neondb?sslmode=require")
            path.chmod(0o600)
            self.assertIn(PRODUCTION_HOST,production_dsn(path))
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                production_dsn(path)
            path.chmod(0o600)
            path.write_text("postgresql://u:p@other.neon.tech/db?sslmode=require")
            with self.assertRaises(ValueError):
                production_dsn(path)

    def test_restart_resumes_and_failure_is_redacted(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            dsn=root/"dsn"
            dsn.write_text(f"postgresql://user:password@{PRODUCTION_HOST}/neondb?sslmode=require")
            dsn.chmod(0o600)
            args=(root/"binary",root/"data",root/"work",root/"hosts",[],dsn)
            def fail(*args,**kwargs):
                raise RuntimeError("secret")
            first=supervise(*args,once=True,run=fail,clock=lambda:100)
            self.assertEqual(first["status"],"error")
            self.assertNotIn("secret",json.dumps(first))
            second=supervise(*args,once=True,run=lambda *a,**k:{"database_applied":True,"eligible":7},clock=lambda:100)
            self.assertEqual(second["sequence"],2)
            self.assertEqual(second["eligible"],7)
            self.assertEqual(second["failures"],0)


    def test_local_only_supervisor_never_requires_production_dsn(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            def crawl(*args,**kwargs):
                self.assertIsNone(kwargs["dsn"])
                self.assertTrue(kwargs["auto_discover"])
                self.assertTrue(kwargs["federated"])
                self.assertEqual(kwargs["lightweight_cdx"],"latest")
                return {"database_applied":False,"eligible":3}
            result=supervise(root/"binary",root/"data",root/"work",root/"hosts",[],None,
                             once=True,run=crawl,clock=lambda:100,lightweight_cdx="latest")
            self.assertEqual(result["status"],"ok")
            self.assertFalse(result["publication"])
            self.assertEqual(result["eligible"],3)


    def test_ready_backlog_drains_fast_only_while_progressing(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            args=(root/"binary",root/"data",root/"work",root/"hosts",[],None)
            def crawl(*args,**kwargs):
                self.assertEqual(kwargs["pages"],300)
                self.assertEqual(kwargs["seconds"],600)
                return {"database_applied":False,"seed_acknowledgements":5,
                        "frontier":{"ready":20,"pending":30,"done":10,"failed":0}}
            opts=dict(once=True,run=crawl,clock=lambda:100,pages=300,seconds=600)
            first=supervise(*args,**opts)
            self.assertEqual(first["next_due"],160)
            self.assertEqual(first["next_reason"],"ready_backlog")
            stalled=supervise(*args,**opts)
            self.assertEqual(stalled["next_due"],1900)
            self.assertEqual(stalled["next_reason"],"normal_interval")

    def test_cooldown_only_frontier_keeps_normal_interval(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            result=supervise(root/"binary",root/"data",root/"work",root/"hosts",[],None,
                once=True,clock=lambda:100,run=lambda *a,**k:{
                    "database_applied":False,"frontier":{"ready":0,"pending":100,"done":20,"failed":0}})
            self.assertEqual(result["next_due"],1900)
            self.assertEqual(result["next_reason"],"normal_interval")
