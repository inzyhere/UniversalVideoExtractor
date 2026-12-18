import gzip
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from common_crawl_index_sample import paths_from_manifest, sample_paths, choose_partitions, MIB, download_partition

class IndexSampleTests(unittest.TestCase):
    def test_manifest_only_selected_warc_subset(self):
        crawl="CC-MAIN-2026-47"
        base=f"cc-index/table/cc-main/warc/crawl={crawl}/"
        a=base+"subset=warc/part-00001-a.parquet"
        b=base+"subset=warc/part-00002-b.parquet"
        raw=gzip.compress("\n".join([b,a,a,base+"subset=robotstxt/part-1.parquet",
                                     base+"subset=warc/part-../x.parquet","https://evil.org/a"]).encode())
        self.assertEqual(paths_from_manifest(raw,crawl),[a,b])

    def test_samples_spread_and_repeatable(self):
        self.assertEqual(sample_paths(list(range(100)),4),[12,37,62,87])
        with self.assertRaises(ValueError):
            sample_paths([1],2)

    def test_oversized_first_choice_falls_back_within_budget(self):
        paths=list(range(100))
        probes=[]
        def size_of(path):
            probes.append(path)
            return (400 if path==6 else 700)*MIB
        self.assertEqual(choose_partitions(paths,1,512*MIB,size_of),[(6,400*MIB)])
        self.assertEqual(probes,[50,6])

    def test_reports_measured_minimum_without_downloading(self):
        with self.assertRaisesRegex(ValueError,"Smallest measured total: 700 MiB"):
            choose_partitions(list(range(100)),1,512*MIB,lambda _:700*MIB)

    def test_preferred_spread_kept_when_fitting(self):
        self.assertEqual(choose_partitions(list(range(100)),2,512*MIB,lambda _:200*MIB),
                         [(25,200*MIB),(75,200*MIB)])

    def test_timeout_resumes_from_saved_offset(self):
        data=b"PAR1"+b"12345678"+b"PAR1"
        class Response(io.BytesIO):
            def __init__(self, offset, fail):
                super().__init__(data[offset:])
                self.status=206 if offset else 200
                self.headers={"ETag":'"test"',"Content-Length":str(len(data)-offset)}
                if offset:
                    self.headers["Content-Range"]=f"bytes {offset}-{len(data)-1}/{len(data)}"
                self.fail=fail
            def read1(self,n):
                if self.fail and self.tell()>=8:
                    raise TimeoutError("simulated timeout")
                return self.read(min(n,8))
        calls=[]
        def request(path,headers):
            calls.append(headers.copy())
            return Response(8 if "Range" in headers else 0,"Range" not in headers)
        with TemporaryDirectory() as tmp:
            target=download_partition(request,"part-a.parquet",len(data),'"test"',Path(tmp),sleep=lambda _:None)
            self.assertEqual(target.read_bytes(),data)
            self.assertEqual(calls[1]["Range"],"bytes=8-")
            self.assertEqual(calls[1]["If-Match"],'"test"')

    def test_ignored_range_never_appends(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            partial=root/"part-a.partial"
            partial.write_bytes(b"PAR1")
            class Response(io.BytesIO):
                status=200
                headers={"ETag":'"test"',"Content-Length":"12"}
            with self.assertRaisesRegex(ValueError,"invalid resume range"):
                download_partition(lambda *a,**k:Response(b"PAR1abcdPAR1"),"part-a.parquet",12,'"test"',root)
            self.assertEqual(partial.read_bytes(),b"PAR1")

    def test_rotating_single_partition_prefers_a_distant_stratum(self):
        paths=list(range(100))
        probes=[]
        def size_of(path):
            probes.append(path)
            return 200*MIB
        choice=choose_partitions(paths,1,512*MIB,size_of,excluded={50})
        self.assertNotEqual(choice[0][0],50)
        self.assertGreaterEqual(abs(choice[0][0]-50),40)
        self.assertEqual(len(probes),1)

    def test_rotation_respects_budget_and_never_reuses_excluded_partitions(self):
        paths=list(range(100))
        probes=[]
        def size_of(path):
            probes.append(path)
            return 900*MIB if len(probes)==1 else 200*MIB
        chosen=choose_partitions(paths,1,512*MIB,size_of,excluded={6,50})
        self.assertNotIn(chosen[0][0],{6,50})
        self.assertEqual(chosen[0][1],200*MIB)
        self.assertEqual(len(probes),2)


    def test_long_retry_after_defers_without_modifying_partial(self):
        from urllib.error import HTTPError
        from unittest.mock import Mock
        from common_crawl_index_sample import DownloadDeferred
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            partial=root/"part-a.partial"
            partial.write_bytes(b"PAR1")
            request=Mock(side_effect=HTTPError("https://example.org",429,"busy",
                                               {"Retry-After":"7200"},None))
            sleep=Mock()
            with self.assertRaises(DownloadDeferred) as caught:
                download_partition(request,"part-a.parquet",12,'"test"',root,sleep=sleep)
            self.assertEqual(caught.exception.retry_after,7200)
            request.assert_called_once()
            sleep.assert_not_called()
            self.assertEqual(partial.read_bytes(),b"PAR1")

    def test_exhausted_transfer_raises_typed_deferral(self):
        from unittest.mock import Mock
        from common_crawl_index_sample import DownloadDeferred
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            partial=root/"part-a.partial"
            partial.write_bytes(b"PAR1")
            request=Mock(side_effect=TimeoutError())
            sleep=Mock()
            with self.assertRaises(DownloadDeferred):
                download_partition(request,"part-a.parquet",12,'"test"',root,
                                   attempts=2,sleep=sleep)
            self.assertEqual(request.call_count,2)
            sleep.assert_called_once_with(1)
            self.assertEqual(partial.read_bytes(),b"PAR1")


    def test_retry_after_seconds_and_http_date(self):
        from urllib.error import HTTPError
        from email.utils import formatdate
        from common_crawl_index_sample import retry_after_seconds
        for header,expected in [("7200",7200),(formatdate(7300,usegmt=True),7200),
                                ("invalid",3600),("",None)]:
            err=HTTPError("https://example.org",429,"busy",{"Retry-After":header},None)
            self.assertEqual(retry_after_seconds(err,now=100),expected)
