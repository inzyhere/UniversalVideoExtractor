import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from discover_video_publishers import discover_one, discover, approved_hosts, acknowledge


class PublisherDiscoveryTests(unittest.TestCase):
    def test_resume_and_same_host_admission(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            calls=[]
            def fetch(origin,pending,seen,**kw):
                calls.append(pending)
                url=origin+"/watch/"+str(len(calls))
                return [(url,url,origin+"/map","example.org","Video title",origin+"/cover.jpg"),
                        ("bad","https://other.org/watch/a","", "", "Video","https://other.org/cover.jpg")], (
                        [origin+"/next"] if len(calls)==1 else []),[],1
            urls,_=discover_one("example.org",root,1,now=100,fetch=fetch)
            self.assertEqual(len(urls),1)
            urls,report=discover_one("example.org",root,1,now=101,fetch=fetch)
            self.assertEqual(report["status"],"deferred")
            urls,_=discover_one("example.org",root,1,now=161,fetch=fetch)
            self.assertEqual(len(urls),2)
            self.assertEqual(calls,[None,["https://example.org/next"]])

    def test_interleaving_and_atomic_output(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            def run(host,*args):
                return [f"https://{host}/watch/{n}" for n in range(2)],{"host":host}
            urls=discover(["example.org","other.org"],root/"state",root/"seeds.txt",run=run)
            self.assertEqual(urls[1],"https://other.org/watch/0")
            self.assertEqual((root/"seeds.txt").read_text().splitlines(),urls)

    def test_invalid_host_file_rejected(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"hosts"
            path.write_text("example.org/../bad\n")
            with self.assertRaises(ValueError): approved_hosts(path)

    def test_large_sitemap_drains_backlog_before_next_map(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            calls=[]
            def fetch(origin,pending,seen,**kw):
                calls.append(pending)
                if len(calls)==1:
                    docs=[(str(i),origin+"/watch/"+str(i),origin+"/map","example.org",
                           "Video title "+str(i),origin+"/cover.jpg") for i in range(701)]
                    return docs,[origin+"/next"],[origin+"/map"],1
                return [],[],[],1
            collected=[]
            for now,size in [(100,300),(160,300),(220,101)]:
                urls,report=discover_one("example.org",root,1,now=now,fetch=fetch)
                self.assertEqual(len(urls),size)
                collected.extend(urls)
                self.assertEqual(len(calls),1)
            self.assertEqual(len(set(collected)),701)
            discover_one("example.org",root,1,now=280,fetch=fetch)
            self.assertEqual(calls,[None,["https://example.org/next"]])

    def test_admission_ack_prevents_time_based_candidate_loss(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            calls=[]
            def fetch(origin,pending,seen,**kw):
                calls.append(pending)
                docs=[(str(i),origin+"/watch/"+str(i),origin+"/map","example.org",
                       "Video title "+str(i),origin+"/cover.jpg") for i in range(301)]
                return docs,[],[],1
            first,_=discover_one("example.org",root,1,now=100,fetch=fetch,require_ack=True)
            self.assertEqual(len(first),300)
            again,_=discover_one("example.org",root,1,now=200,fetch=fetch,require_ack=True)
            self.assertEqual(again,first)
            self.assertEqual(acknowledge(root,first[:299]),299)
            remaining,_=discover_one("example.org",root,1,now=300,fetch=fetch,require_ack=True)
            self.assertEqual(remaining,first[299:])
            self.assertEqual(acknowledge(root,remaining),1)
            final,_=discover_one("example.org",root,1,now=400,fetch=fetch,require_ack=True)
            self.assertEqual(final,["https://example.org/watch/300"])
            self.assertEqual(len(calls),1)

    def test_failure_cooldown_increases_and_recovers(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            def fail(*a,**k):
                raise OSError("temporary")
            discover_one("example.org",root,1,now=100,fetch=fail)
            state=json.loads((root/"example.org.json").read_text())
            self.assertEqual(state["next_run"],3700)
            discover_one("example.org",root,1,now=3700,fetch=fail)
            state=json.loads((root/"example.org.json").read_text())
            self.assertEqual(state["next_run"],10900)
            discover_one("example.org",root,1,now=10900,fetch=lambda *a,**k:([],[],[],1))
            state=json.loads((root/"example.org.json").read_text())
            self.assertEqual(state["failures"],0)


    def test_weak_sitemap_evidence_survives_restart_and_ack(self):
        from functools import partial
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            weak="https://example.org/watch/weak"
            strong="https://example.org/watch/strong"
            rejected="https://example.org/watch/rejected"
            def fetch(origin,pending,seen,**kw):
                kw["on_weak_candidates"]([weak,strong,rejected])
                return [(strong,strong,origin+"/map","example.org","Video title",origin+"/cover.jpg")],[],[],1
            run=partial(discover_one,fetch=fetch,now=100)
            for _ in range(2):
                sink=[]
                urls=discover(["example.org"],root/"state",root/"seeds.txt",run=run,
                              require_ack=True,weak_sink=sink,weak_filter=lambda u:u!=rejected)
                self.assertEqual(urls,[strong,weak])
                self.assertEqual(sink,[weak])
            self.assertEqual(acknowledge(root/"state",[weak]),1)
            state=json.loads((root/"state"/"example.org.json").read_text())
            self.assertEqual(state["weak_urls"],[])
            self.assertEqual(state["urls"],[strong])
