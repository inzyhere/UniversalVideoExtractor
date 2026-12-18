import unittest
from unittest.mock import MagicMock,patch
from backend.mobster.video_crawl_runner import normalize_origin,claim,finish

class CrawlRunnerTests(unittest.TestCase):
    def test_origin_boundary(self):
        self.assertEqual(normalize_origin("https://example.org/"),"https://example.org")
        for url in ("https://example.org/path","https://127.0.0.1","http://example.org","https://example.org/?x=y"):
            with self.assertRaises(ValueError): normalize_origin(url)

    def test_claim_is_locked_and_bounded(self):
        db=MagicMock()
        cur=db.cursor.return_value.__enter__.return_value
        cur.fetchone.return_value=("https://example.org",[],[],0)
        job=claim(db)
        self.assertEqual(job[0],"https://example.org")
        self.assertIn("FOR UPDATE SKIP LOCKED",cur.execute.call_args.args[0])

    @patch("backend.mobster.video_crawl_runner.import_documents")
    def test_expired_lease_cannot_write_index(self,importer):
        db=MagicMock()
        db.cursor.return_value.__enter__.return_value.fetchone.return_value=None
        self.assertFalse(finish(db,("https://example.org","token",[],[],0),[],[],[],None))
        importer.assert_not_called()

    @patch("backend.mobster.video_crawl_runner.import_documents",return_value=2)
    def test_failure_backoff_and_atomic_checkpoint(self,importer):
        db=MagicMock()
        cur=db.cursor.return_value.__enter__.return_value
        cur.fetchone.return_value=("https://example.org",)
        job=("https://example.org","token",[],[],1)
        self.assertTrue(finish(db,job,[],["https://example.org/map.xml"],[],"sitemap_unavailable"))
        importer.assert_called_once_with(db,[])
        params=cur.execute.call_args.args[1]
        self.assertEqual(params[2:6],(2,600,"sitemap_unavailable",2))


    @patch("backend.mobster.video_frontier.enqueue",return_value=2)
    @patch("backend.mobster.video_crawl_runner.import_documents",return_value=0)
    def test_weak_sitemap_hints_are_queued_not_indexed(self,importer,enqueue):
        db=MagicMock()
        db.cursor.return_value.__enter__.return_value.fetchone.return_value=("https://example.org",)
        job=("https://example.org","token",[],[],0)
        one="https://example.org/watch/one"
        two="https://example.org/watch/two"
        self.assertTrue(finish(db,job,[],[],[],None,weak_candidates=[
            one,one,two,"https://other.org/watch/three",
            "https://example.org/videos","https://example.org/watch/private?token=x"]))
        importer.assert_called_once_with(db,[])
        enqueue.assert_called_once_with(db,[one,two],0)

    @patch("backend.mobster.video_frontier.enqueue")
    @patch("backend.mobster.video_crawl_runner.import_documents")
    def test_lost_lease_cannot_enqueue_ordinary_sitemap_hints(self,importer,enqueue):
        db=MagicMock()
        db.cursor.return_value.__enter__.return_value.fetchone.return_value=None
        self.assertFalse(finish(db,("https://example.org","token",[],[],0),[],[],[],None,
                                weak_candidates=["https://example.org/watch/one"]))
        importer.assert_not_called()
        enqueue.assert_not_called()
