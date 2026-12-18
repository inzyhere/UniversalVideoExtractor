from contextlib import closing
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from video_discovery_cycle import merge_seeds, publisher_inventory, cycle, reviewed_frontier_candidates


class DiscoveryCycleTests(unittest.TestCase):
    def test_wat_nonstandard_seed_and_partial_queue_acknowledgement(self):
        import json
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            work=root/"work"
            work.mkdir()
            state=work/"wat-discovery.json"
            first="https://a.org/programs/ocean"
            second="https://b.org/programs/forest"
            state.write_text(json.dumps({"version":1,"next_due":500,"urls":[first,second]}))
            def ingest(binary,data,exports,seeds,approved,**kwargs):
                self.assertEqual(seeds,[first])
                return {"snapshot":"example-snapshot","acknowledged_seeds":[first]}
            result=cycle(root/"binary",root/"data",work,["a.org"],[first,second],
                         wat_candidates=[first,second],wat_state=state,
                         run_discovery=lambda *a,**k:[],run_ingestion=ingest)
            self.assertEqual(result["wat_acknowledged"],1)
            self.assertEqual(json.loads(state.read_text())["urls"],[second])
            self.assertFalse(result["database_applied"])

    def test_open_web_short_video_path_candidates(self):
        from video_discovery_cycle import is_watch, merge_seeds
        url="https://media.example.org/v/conference-talk"
        self.assertTrue(is_watch(url))
        self.assertEqual(merge_seeds([[url,"https://media.example.org/blog/v/article"]],{"media.example.org"}),[url])

    def test_collection_routes_and_weak_origin_budget(self):
        from video_discovery_cycle import is_watch
        for route in ("videos/topic/featured/", "videos/topic/viewed/",
                      "video/browse/conference/", "videos/topic/rated/"):
            self.assertFalse(is_watch("https://a.org/"+route))
        direct = ["https://a.org/watch/"+str(i) for i in range(20)]
        alias = ["https://www.a.org/watch/"+str(i) for i in range(20)]
        other = "https://b.org/watch/1"
        strong = "https://a.org/programs/lecture"
        selected = merge_seeds([direct+alias+[other]], {"a.org","www.a.org","b.org"},
                               metadata_candidates=[strong])
        self.assertEqual(len(selected),10)
        self.assertIn(strong,selected)
        self.assertIn(other,selected)

    def test_observed_link_expansion_is_bounded(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)
            with closing(sqlite3.connect(path/"frontier.sqlite")) as db, db:
                db.execute("CREATE TABLE frontier(url,host,depth,state,discovered_at)")
                db.executemany("INSERT INTO frontier VALUES(?,?,?,?,?)",[
                    ("https://a.org/watch/"+str(i),"a.org",1,"queued",i) for i in range(25)])
                db.execute("INSERT INTO frontier VALUES(?,?,?,?,?)",
                           ("https://b.org/watch/one","b.org",1,"queued",1))
            seeds=reviewed_frontier_candidates(path,{"a.org","b.org"})
            self.assertEqual(len(seeds),5)
            self.assertIn("https://b.org/watch/one",seeds)

    def test_seed_balance_and_review_boundary(self):
        urls=["https://a.org/watch/1","https://a.org/watch/2","https://b.org/watch/1",
              "https://evil.org/watch/1","https://a.org/search/videos/x"]
        self.assertEqual(merge_seeds([urls,urls],{"a.org","b.org"}),
                         [urls[0],urls[2],urls[1]])

    def test_read_only_inventory_never_approves_hosts(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)
            with closing(sqlite3.connect(path/"frontier.sqlite")) as db, db:
                db.execute("CREATE TABLE host_link_edges(source_host,destination_host,last_seen_at)")
                db.execute("CREATE TABLE frontier(url,host,depth,state,discovered_at)")
                db.executemany("INSERT INTO host_link_edges VALUES(?,?,?)",[
                    ("a.org","new.org",100),("a.org","notvideo.org",100)])
                db.execute("INSERT INTO frontier VALUES(?,?,?,?,?)",
                           ("https://new.org/watch/one","new.org",1,"queued",100))
            rows=publisher_inventory(path,{"a.org"},[],now=101)
            self.assertEqual([r["host"] for r in rows],["new.org"])
            self.assertEqual(rows[0]["status"],"review_required")

    def test_reviewed_links_feed_the_seed_lane(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)
            with closing(sqlite3.connect(path/"frontier.sqlite")) as db, db:
                db.execute("CREATE TABLE frontier(url,host,depth,state,discovered_at)")
                db.executemany("INSERT INTO frontier VALUES(?,?,?,?,?)",[
                    ("https://new.org/watch/one","new.org",1,"queued",100),
                    ("https://new.org/search/videos/x","new.org",1,"queued",101),
                    ("https://unknown.org/watch/one","unknown.org",1,"queued",102)])
            self.assertEqual(reviewed_frontier_candidates(path,{"new.org"}),["https://new.org/watch/one"])

    def test_cycle_reuses_ingestion_without_database_application(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            seen=[]
            def discover(*args,**kwargs):
                return ["https://a.org/watch/1","https://unknown.org/watch/1"]
            def ingest(binary,data,exports,seeds,approved,**kwargs):
                seen.extend(seeds)
                return {"snapshot":"example-snapshot"}
            out=cycle(root/"node",root/"data",root/"work",["a.org"],
                      ["https://unknown.org/watch/2"],run_discovery=discover,run_ingestion=ingest)
            self.assertEqual(seen,["https://a.org/watch/1"])
            self.assertEqual(out["new_review_candidates"],1)
            self.assertFalse(out["database_applied"])

    def test_existing_frontier_drains_without_new_seeds(self):
        from unittest.mock import patch
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            calls=[]
            def ingest(binary,data,exports,seeds,approved,**kw):
                calls.append(seeds)
                return {"snapshot":"example-snapshot"}
            with patch("video_discovery_cycle.frontier_status",return_value={"ready":1}):
                out=cycle(root/"node",root/"data",root/"work",["a.org"],[],
                          run_discovery=lambda *a,**k:[],run_ingestion=ingest)
            self.assertEqual(calls,[[]])
            self.assertEqual(out["latest_snapshot"],"example-snapshot")


    def test_observed_links_survive_sitemap_cooldown(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            data=root/"data"
            data.mkdir()
            with closing(sqlite3.connect(data/"frontier.sqlite")) as db, db:
                db.execute("CREATE TABLE host_link_edges(source_host,destination_host,last_seen_at)")
                db.execute("CREATE TABLE frontier(url,host,depth,state,discovered_at)")
                db.executemany("INSERT INTO frontier VALUES(?,?,?,?,?)",[
                    ("https://a.org/watch/next","a.org",1,"queued",100),
                    ("https://a.org/blog/watch/article","a.org",1,"queued",101),
                    ("https://unknown.org/watch/one","unknown.org",1,"queued",102)])
            def discover(hosts,*args,**kwargs):
                self.assertEqual(hosts,[])
                return []
            def ingest(binary,data,exports,seeds,approved,**kwargs):
                self.assertEqual(seeds,["https://a.org/watch/next"])
                return {"snapshot":"example-snapshot"}
            from unittest.mock import patch
            with patch("video_discovery_cycle.frontier_status",return_value={"ready":0}):
                out=cycle(root/"node",data,root/"work",["a.org"],[],
                          sitemap_hosts=[],run_discovery=discover,run_ingestion=ingest)
            self.assertEqual(out["reviewed_link_candidates"],1)

    def test_publisher_inventory_counts_distinct_urls_across_inputs(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)
            url="https://new.org/watch/one"
            with closing(sqlite3.connect(path/"frontier.sqlite")) as db, db:
                db.execute("CREATE TABLE host_link_edges(source_host,destination_host,last_seen_at)")
                db.execute("CREATE TABLE frontier(url,host,depth,state,discovered_at)")
                db.execute("INSERT INTO frontier VALUES(?,?,?,?,?)",
                           (url,"new.org",1,"queued",100))
            rows=publisher_inventory(path,set(),[url,url],now=101)
            self.assertEqual(rows[0]["candidate_observations"],1)
            rows=publisher_inventory(path,set(),[url,"https://new.org/watch/two"],now=101)
            self.assertEqual(rows[0]["candidate_observations"],2)

    def test_tied_publisher_order_is_stable_and_not_alphabetical(self):
        with TemporaryDirectory() as tmp:
            urls=["https://sample%d.org/watch/one"%i for i in range(12)]
            first=publisher_inventory(Path(tmp),set(),urls)
            second=publisher_inventory(Path(tmp),set(),list(reversed(urls)))
            hosts=[row["host"] for row in first]
            self.assertEqual(hosts,[row["host"] for row in second])
            self.assertNotEqual(hosts,sorted(hosts))

    def test_direct_hint_budget_skips_every_existing_explicit_seed(self):
        from video_discovery_cycle import fresh_direct_hints
        with TemporaryDirectory() as tmp:
            data=Path(tmp)
            urls=["https://a.org/watch/"+str(i) for i in range(7)]
            with closing(sqlite3.connect(data/"frontier.sqlite")) as db, db:
                db.execute("CREATE TABLE frontier(url,depth,state,completed_at)")
                db.executemany("INSERT INTO frontier VALUES(?,?,?,?)",[
                    (urls[0],0,"done",604899),
                    (urls[1],0,"queued",None),
                    (urls[2],0,"leased",None),
                    (urls[3],0,"done",100),
                    (urls[4],1,"queued",None),
                    (urls[5],0,"failed",None)])
            self.assertEqual(fresh_direct_hints(data,urls+urls),[urls[4],urls[6]])

    def test_weak_collection_routes_are_not_video_hints(self):
        from video_discovery_cycle import is_watch
        for route in ("videos/trending?page_id=1", "videos/popular",
                      "videos/topic/latest"):
            self.assertFalse(is_watch("https://a.org/"+route))
        self.assertTrue(is_watch("https://a.org/videos/trending-topic-interview"))

    def test_observed_time_aliases_share_one_crawl_seed(self):
        from video_discovery_cycle import observed_seed_url
        base="https://www.youtube.com/watch?v=abcdefghijk"
        self.assertEqual(observed_seed_url(base+"&t=129s"),base)
        self.assertEqual(observed_seed_url(base+"&t=1328"),base)
        for suffix in ("&t=129s&v=abcdefghijk","&t=abc","&t=1&list=example"):
            self.assertEqual(observed_seed_url(base+suffix),base+suffix)
        with TemporaryDirectory() as tmp:
            path=Path(tmp)
            with closing(sqlite3.connect(path/"frontier.sqlite")) as db, db:
                db.execute("CREATE TABLE frontier(url,host,depth,state,discovered_at)")
                db.executemany("INSERT INTO frontier VALUES(?,?,?,?,?)",[
                    (base+"&t="+str(i),"www.youtube.com",1,"queued",i)
                    for i in range(10)])
                other="https://www.youtube.com/watch?v=12345678901"
                db.execute("INSERT INTO frontier VALUES(?,?,?,?,?)",
                           (other,"www.youtube.com",1,"queued",20))
                db.commit()
                self.assertEqual(reviewed_frontier_candidates(path,{"www.youtube.com"}),[base,other])
                db.execute("INSERT INTO frontier VALUES(?,?,?,?,?)",
                           (base,"www.youtube.com",0,"done",21))
            self.assertEqual(reviewed_frontier_candidates(path,{"www.youtube.com"}),[other])
            with closing(sqlite3.connect(path/"frontier.sqlite")) as db, db:
                db.execute("UPDATE frontier SET state='failed' WHERE url=?",(base,))
            self.assertEqual(reviewed_frontier_candidates(path,{"www.youtube.com"}),[other])


    def test_malformed_ui_links_do_not_spend_weak_crawl_slots(self):
        from video_discovery_cycle import is_watch
        weak = ["https://a.org/video/cookie-settings",
                "https://a.org/video/talk/info%40a.org",
                "https://a.org/videos/talk/page/17/"]
        for url in weak:
            self.assertFalse(is_watch(url))
        legitimate = "https://a.org/video/cookie-settings-explained"
        self.assertTrue(is_watch(legitimate))
        self.assertEqual(merge_seeds([weak+[legitimate]],{"a.org"}),[legitimate])
        self.assertEqual(merge_seeds([],{"a.org"},metadata_candidates=[weak[2]]),[weak[2]])

    def test_observed_budget_is_shared_by_www_aliases(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)
            with closing(sqlite3.connect(path/"frontier.sqlite")) as db, db:
                db.execute("CREATE TABLE frontier(url,host,depth,state,discovered_at)")
                for host in ("a.org","www.a.org"):
                    db.executemany("INSERT INTO frontier VALUES(?,?,?,?,?)",[
                        ("https://"+host+"/watch/"+str(i),host,1,"queued",i)
                        for i in range(8)])
            observed=reviewed_frontier_candidates(path,{"a.org","www.a.org"})
            self.assertEqual(len(observed),4)
            direct=["https://a.org/watch/direct"+str(i) for i in range(12)]
            merged=merge_seeds([observed,direct],{"a.org","www.a.org"})
            self.assertEqual(len(merged),8)
            self.assertTrue(set(observed)<=set(merged))
            self.assertEqual(len(set(merged)&set(direct)),4)


    def test_inventory_retains_observed_exact_alternate_origin(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            url="https://www.a.org/watch/next"
            with closing(sqlite3.connect(root/"frontier.sqlite")) as db, db:
                db.execute("CREATE TABLE host_link_edges(source_host,destination_host,last_seen_at)")
                db.execute("CREATE TABLE frontier(url,host,depth,state,discovered_at)")
                db.execute("INSERT INTO host_link_edges VALUES(?,?,?)",
                           ("a.org","www.a.org",100))
                db.execute("INSERT INTO frontier VALUES(?,?,?,?,?)",
                           (url,"www.a.org",1,"queued",100))
            inventory=publisher_inventory(root,{"a.org"},[url],now=101)
            self.assertEqual(len(inventory),1)
            self.assertEqual(inventory[0]["host"],"www.a.org")
            self.assertEqual(inventory[0]["candidate_observations"],1)
            self.assertEqual(inventory[0]["observed_linking_publishers"],1)
            self.assertEqual(publisher_inventory(root,{"a.org","www.a.org"},[url],now=101),[])
            self.assertEqual(merge_seeds([[url]],{"a.org"}),[])


    def test_sitemap_weak_hints_share_existing_budget(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            weak=["https://example.org/watch/"+str(i) for i in range(20)]
            strong="https://example.org/programs/metadata"
            def discovery(*args,**kwargs):
                kwargs["weak_sink"].extend(weak)
                return [strong]+weak
            def ingestion(binary,data,exports,seeds,approved,**kwargs):
                self.assertEqual(seeds,[strong]+weak[:8])
                return {"snapshot":"test-snapshot","acknowledged_seeds":seeds}
            out=cycle(root/"node",root/"data",root/"work",["example.org"],[],
                      run_discovery=discovery,run_ingestion=ingestion)
            self.assertEqual(out["sitemap_weak_candidates"],20)
            self.assertEqual(out["combined_seeds"],9)


    def test_weak_source_fairness_with_saturated_sitemap(self):
        sources=[["https://a.org/watch/"+prefix+str(i) for i in range(20)]
                 for prefix in ("observed","sitemap","cdx","direct")]
        chosen=merge_seeds(sources,{"a.org"})
        self.assertEqual(len(chosen),8)
        self.assertEqual([len(set(chosen)&set(s)) for s in sources],[2,2,2,2])

    def test_overlapping_sources_preserve_full_budget_and_metadata_priority(self):
        urls=["https://a.org/watch/"+str(i) for i in range(20)]
        strong="https://a.org/programs/lecture"
        chosen=merge_seeds([urls[:8],urls[:8]+urls[8:],urls[2:]],{"a.org"},
                           metadata_candidates=[strong,urls[0],strong])
        self.assertEqual(chosen[:2],[strong,urls[0]])
        self.assertEqual(len(chosen),10)
        self.assertEqual(len(set(chosen)),10)

    def test_idle_source_slots_reused_without_expanding_alias_budget(self):
        urls=["https://a.org/watch/"+str(i) for i in range(20)]
        alias=["https://www.a.org/watch/"+str(i) for i in range(20)]
        chosen=merge_seeds([[],urls,[],alias],{"a.org","www.a.org"})
        self.assertEqual(len(chosen),8)
        self.assertEqual(len(set(chosen)&set(alias)),4)
        self.assertEqual(merge_seeds([[],urls,[],[]],{"a.org"}),urls[:8])
