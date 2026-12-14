"""Real Mobster/SQL lifecycle against deterministic Open Platform HTTP fixtures."""
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
import os
import unittest
import uuid
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

import psycopg
from psycopg import sql

from mobster.creator_cloud_store import CredentialVault
from mobster.http_api import create_feed_app
from mobster.migrations import apply_migrations
from mobster.terabox import PART, TeraBox, configure_terabox, domain, request
from mobster.terabox_delivery import byte_range, checked_blocks
from mobster.terabox_transfer import BLOCK

CONFIG = dict(CLIENT_ID="client", CLIENT_SECRET="client-secret", PRIVATE_SECRET="signing-secret",
              APP_ROOT="/From: Other Device/Mobster", PUBLIC_ORIGIN="https://api.example.org",
              PUBLIC_PLAYBACK_APPROVED="true", COMMERCIAL_USE_APPROVED="true",
              FREE_ONLY_VERIFIED="true", MAX_FILE_BYTES=str(5 * PART), DAILY_RELAY_BYTES=str(100 * PART),
              APPROVED_SUBJECT_HASHES=hashlib.sha256(b"123").hexdigest())
ROOT = "/me/storage/terabox/"
UPLOAD = "/me/storage/uploads"


class ProtocolTests(unittest.TestCase):
    def test_provider_host_is_exact_or_subdomain(self):
        self.assertEqual(domain("https://api.terabox.com/"), "https://api.terabox.com")
        for value in ("http://terabox.com", "terabox.com.invalid", "badterabox.com",
                      "evil@terabox.com", "terabox.com:444", "terabox.com/other", "127.0.0.1"):
            with self.assertRaises(ValueError):
                domain(value)

    def test_unknown_provider_errors_and_redirects_fail_closed(self):
        with patch("requests.request") as send:
            for code, value in ((302, {"errno": 0}), (200, {}), (200, {"errno": False})):
                send.return_value.status_code = code
                send.return_value.json.return_value = value
                with self.assertRaises(ValueError):
                    request("POST", "https://www.terabox.com/oauth/gettoken")
                self.assertFalse(send.call_args.kwargs["allow_redirects"])

    def test_documented_shard_receipt_is_endpoint_specific(self):
        url = "https://up.terabox.com/rest/2.0/pcs/superfile2"
        params = dict(uploadid="remote", partseq=0)
        receipt = dict(md5="a" * 32, uploadid="remote", partseq=0)
        with patch("requests.request") as send:
            send.return_value.status_code = 200
            send.return_value.json.return_value = receipt
            self.assertEqual(request("POST", url, params=params), receipt)
            with self.assertRaises(ValueError):
                request("POST", "https://up.terabox.com/oauth/gettoken", params=params)
            for invalid in (dict(receipt, partseq=1), dict(receipt, partseq=False),
                            dict(receipt, uploadid="other"), dict(receipt, errno=1),
                            dict(receipt, md5="wrong"), {}):
                send.return_value.json.return_value = invalid
                with self.assertRaises(ValueError):
                    request("POST", url, params=params)

    def test_policy_is_per_subject_and_each_approval_required(self):
        for key in ("COMMERCIAL_USE_APPROVED", "FREE_ONLY_VERIFIED", "PUBLIC_PLAYBACK_APPROVED"):
            self.assertFalse(TeraBox(Mock(), Mock(), dict(CONFIG, **{key: "false"})).approved("123"))
        self.assertFalse(TeraBox(Mock(), Mock(), CONFIG).approved("124"))

    def test_relay_only_fetches_first_block_until_consumer_advances(self):
        payload = b"x" * BLOCK
        digest = hashlib.sha256(payload).hexdigest()
        target = Mock(size_bytes=10 * BLOCK)
        transfer = Mock()
        def read(_target, _version, start, end):
            return (payload for _ in range((end - start + 1) // BLOCK))
        transfer.read.side_effect = read
        chunks = checked_blocks(transfer, target, "77", 0, target.size_bytes - 1, [digest] * 10)
        self.assertEqual(next(chunks), payload)
        transfer.read.assert_called_once_with(target, "77", 0, BLOCK - 1)
        chunks.close()
        self.assertEqual(transfer.read.call_count, 1)

    def test_relay_bounded_windows_preserve_cross_block_ranges(self):
        payload = b"x" * BLOCK
        digest = hashlib.sha256(payload).hexdigest()
        target = Mock(size_bytes=10 * BLOCK)
        transfer = Mock()
        transfer.read.side_effect = lambda t, v, a, b: (
            payload for _ in range((b - a + 1) // BLOCK))
        first, last = BLOCK - 4, 9 * BLOCK + 3
        result = b"".join(checked_blocks(transfer, target, "77", first, last, [digest] * 10))
        self.assertEqual(result, b"x" * (last - first + 1))
        self.assertEqual([call.args[3] - call.args[2] + 1 for call in transfer.read.call_args_list],
                         [BLOCK, 4 * BLOCK, 4 * BLOCK, BLOCK])

    def test_terabox_keeps_existing_provider_dispatch(self):
        from types import SimpleNamespace
        from mobster.creator_multipart_service import CreatorMultipartService
        from mobster.creator_publication import CreatorPublicationService
        from mobster.creator_catalogue_delivery import CreatorCatalogueDelivery
        connect, store, verify, resolve, ready = (Mock() for _ in range(5))
        store.read_authorization.return_value = ("backblaze_b2", "subject", {})
        service = CreatorMultipartService(connect, store, verify, resolver=resolve)
        publisher = CreatorPublicationService(service, Mock(), ready)
        delivery = CreatorCatalogueDelivery(None, service)
        api = SimpleNamespace(connection_factory=connect, creator_multipart_service=service,
                              creator_publication_service=publisher, media_delivery=delivery)
        cloud = Mock()
        configure_terabox(api, cloud)
        self.assertIs(api.creator_multipart_service, service)
        self.assertIs(api.creator_publication_service, publisher)
        self.assertIs(api.media_delivery, delivery)
        self.assertIs(service.verify_capacity("owner", "cid"), verify.return_value)
        self.assertIs(service.resolve(store, "owner", "cid", expected_provider="backblaze_b2"),
                      resolve.return_value)
        ready.return_value = True
        self.assertTrue(publisher.delivery_ready(Mock(), Mock(provider="backblaze_b2"), "v1"))
        store.read_authorization.return_value = ("terabox", "subject", {})
        self.assertIs(service.verify_capacity("owner", "cid"), cloud.capacity.return_value)
        configure_terabox(api, cloud)
        self.assertIs(api.media_delivery, delivery)

    def test_social_and_legacy_grants_do_not_renew(self):
        from mobster.terabox_delivery import CONTEXT, _claims, grant
        cloud = Mock(vault=CredentialVault(os.urandom(32)), origin=CONFIG["PUBLIC_ORIGIN"])
        target = Mock(upload_id="upload")
        with patch("mobster.terabox_delivery.time.time", return_value=1000):
            url = grant(cloud, "asset", "viewer",
                        dict(contentId="post", sourceType="social_post", mediaType="video"), target, 300)
        sealed = base64.urlsafe_b64decode(url.rsplit("/", 1)[-1])
        self.assertEqual(_claims(cloud, sealed, 1299)[-1], 1300)
        with self.assertRaises(ValueError):
            _claims(cloud, sealed, 1300)
        legacy = cloud.vault.seal(["asset", None,
            dict(contentId="asset", sourceType="catalogue_asset", mediaType="video"),
            "upload", 1300], context=CONTEXT)
        with self.assertRaises(ValueError):
            _claims(cloud, legacy, 1300)

    def test_public_reference_has_no_time_limit(self):
        from mobster.terabox_delivery import CONTEXT, PUBLIC_REFERENCE, _claims, grant
        cloud = Mock(vault=CredentialVault(os.urandom(32)), origin=CONFIG["PUBLIC_ORIGIN"])
        target = Mock(upload_id="upload")
        item = dict(contentId="asset", sourceType="catalogue_asset", mediaType="video")
        url = grant(cloud, "asset", "viewer", item, target, 300)
        sealed = base64.urlsafe_b64decode(url.rsplit("/", 1)[-1])
        self.assertEqual(_claims(cloud, sealed, 2**40), ("asset", "viewer", item, "upload", None))
        invalid = cloud.vault.seal(["asset", "viewer",
            dict(contentId="post", sourceType="social_post", mediaType="video"),
            "upload", None, PUBLIC_REFERENCE], context=CONTEXT)
        with self.assertRaises(ValueError):
            _claims(cloud, invalid, 2**40)

    def test_ranges(self):
        self.assertEqual(byte_range("bytes=-4", 10), (6, 9))
        self.assertEqual(byte_range("bytes=1-30", 10), (1, 9))
        self.assertEqual(byte_range("bytes=4-", 10), (4, 9))
        for header in ("bytes=10-", "bytes=-0", "bytes=3-2", "bytes=1-3,5-6", "bytes=-"):
            with self.assertRaises(ValueError):
                byte_range(header, 10)


@unittest.skipUnless(os.getenv("MOBSTER_AUTH_TEST_DATABASE_URL"), "requires disposable PostgreSQL")
class TeraBoxFlow(unittest.TestCase):
    def setUp(self):
        uri = os.environ["MOBSTER_AUTH_TEST_DATABASE_URL"]
        schema = "tb_" + uuid.uuid4().hex
        with psycopg.connect(uri) as db:
            db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))

        def cleanup():
            with psycopg.connect(uri) as db:
                db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))

        self.addCleanup(cleanup)
        self.connect = lambda: psycopg.connect(uri, options="-c search_path=" + schema)
        self.owner, self.other = str(uuid.uuid4()), str(uuid.uuid4())
        with self.connect() as db:
            apply_migrations(db)
            db.execute("INSERT INTO fluxhub_account(account_id,username) VALUES (%s,'alice'),(%s,'bob')",
                       (self.owner, self.other))
        self.api = create_feed_app(self.connect, os.urandom(32), lambda token: token)
        self.cloud = TeraBox(self.connect, CredentialVault(os.urandom(32)), CONFIG)
        configure_terabox(self.api, self.cloud)
        self.data = b"\0\0\0\x18ftypmp42" + b"x" * PART
        self.sent = []
        self.pending = False
        self.enterContext(patch("requests.request", side_effect=self.respond))
        self.enterContext(patch("requests.get", side_effect=self.read))

    def respond(self, method, url, **kwargs):
        self.assertFalse(kwargs["allow_redirects"])
        name = url.rsplit("/", 1)[-1]
        data = {"errno": 0}
        if name == "devicecode":
            png = b"\x89PNG\r\n\x1a\n" + bytes(8) + (128).to_bytes(4, "big") * 2
            data["data"] = dict(device_code="private-code", interval=3, expires_in=300,
                                qrcode_url="data:image/png;base64," + base64.b64encode(png).decode())
        elif name in ("gettoken", "refreshtoken"):
            form = kwargs["data"]
            expected = "client_" + form["timestamp"] + "_client-secret_signing-secret"
            self.assertEqual(form["sign"], hashlib.md5(expected.encode()).hexdigest())
            if self.pending:
                data["errno"] = 400001
            else:
                data["data"] = dict(access_token="private-access", refresh_token="private-refresh",
                                    expires_in=30 if name == "gettoken" else 3600)
        elif name == "tokeninfo":
            data["data"] = dict(user_id=123, api_domain="api.terabox.com", upload_domain="up.terabox.com")
        elif name == "quota":
            data.update(total=40*PART, used=5*PART)
        elif name == "precreate":
            self.path = kwargs["data"]["path"]
            data.update(uploadid="remote", block_list=list(range(len(json.loads(kwargs["data"]["block_list"])))))
        elif name == "superfile2":
            chunk = kwargs["files"]["file"][1]
            self.sent.append(chunk)
            self.assertEqual(kwargs["params"]["app_id"], 250528)
            data = dict(md5=hashlib.md5(chunk).hexdigest(), uploadid=kwargs["params"]["uploadid"],
                        partseq=kwargs["params"]["partseq"])
        elif name == "create":
            self.assertEqual(b"".join(self.sent), self.data)
            self.assertEqual(kwargs["params"]["rtype"], "1")
            data.update(fs_id=77, path=self.path, size=len(self.data))
        elif name == "filemetas":
            data["info"] = [dict(fs_id=77, isdir=0, path=self.path, size=len(self.data),
                                 dlink="https://d.terabox.com/file")]
        else:
            self.fail(name)
        result = Mock(status_code=200)
        result.json.return_value = data
        return result

    def read(self, url, **kwargs):
        self.assertFalse(kwargs["allow_redirects"])
        self.assertEqual(kwargs["params"]["access_tokens"], "private-access")
        start, end = byte_range(kwargs["headers"]["Range"], len(self.data))
        response = unittest.mock.MagicMock(status_code=206)
        response.__enter__.return_value = response
        response.headers = {"Content-Length": str(end - start + 1),
                            "Content-Range": f"bytes {start}-{end}/{len(self.data)}"}
        response.iter_content.side_effect = lambda size: (
            self.data[i:min(i + size, end + 1)] for i in range(start, end + 1, size))
        return response

    def call(self, path, data=None, *, status=200, owner=None, part=None, header=None):
        raw = data if part else json.dumps(data).encode()
        env = dict(PATH_INFO=path, REQUEST_METHOD="GET" if data is None else "POST",
                   CONTENT_TYPE="application/octet-stream" if part else "application/json",
                   CONTENT_LENGTH=str(len(raw)), HTTP_X_PART_NUMBER=str(part))
        if not path.startswith("/media/") and path != "/feed":
            env["HTTP_AUTHORIZATION"] = "Bearer " + (owner or self.owner)
        env["wsgi.input"] = io.BytesIO(raw)
        if header:
            env["HTTP_RANGE"] = header
        start = Mock()
        result = b"".join(self.api(env, start))
        self.assertEqual(int(start.call_args.args[0][:3]), status, result[:300])
        self.assertNotIn(b"private-", result)
        return result if path.startswith("/media/") else json.loads(result)

    def authorize(self):
        poll = dict(attemptId=self.call(ROOT + "connect", {})["attemptId"])
        self.call(ROOT + "poll", poll, owner=self.other, status=400)
        for pending in (True, False):
            self.pending = pending
            with self.connect() as db:
                db.execute("UPDATE mobster_terabox_device SET next_poll=now()")
            result = self.call(ROOT + "poll", poll)
            self.assertEqual(result["state"], "pending" if pending else "authorized")
        self.call(ROOT + "poll", poll, status=400)
        return result["connectionId"]

    def test_cancel_and_replay(self):
        poll = dict(attemptId=self.call(ROOT + "connect", {})["attemptId"])
        self.call(ROOT + "cancel", poll)
        self.call(ROOT + "poll", poll, status=400)

    def test_transfer_budget_is_shared_and_atomic(self):
        self.cloud.budget = 100

        def spend(_):
            try:
                self.cloud.charge(60)
                return True
            except ValueError:
                return False

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(spend, range(2))), 1)
        self.assertEqual(self.cloud.remaining(), 40)
        self.cloud.charge(40)
        self.assertEqual(self.cloud.remaining(), 0)
        cid = self.authorize()
        self.assertEqual(self.call(ROOT + "preflight", dict(connectionId=cid))["effectiveUploadLimitBytes"], 0)

    def test_explicit_grant_revocation_erases_ciphertext(self):
        cid = self.authorize()
        reply = Mock(status_code=400)
        reply.json.return_value = {"error": "invalid_grant"}
        with patch("requests.request", return_value=reply):
            self.call(ROOT + "preflight", dict(connectionId=cid), status=400)
        with self.connect() as db:
            self.assertEqual(db.execute("""SELECT state,sealed_credentials
                FROM mobster_creator_cloud_connection WHERE connection_id=%s""", (cid,)).fetchone(),
                ("revoked", None))

    def upload(self):
        cid = self.authorize()
        self.call(ROOT + "preflight", dict(connectionId=cid), owner=self.other, status=400)
        limit = self.call(ROOT + "preflight", dict(connectionId=cid))
        self.assertEqual(limit["availableBytes"], 35 * PART)
        self.assertEqual(self.call("/me/uploads/policy")["creatorConnections"][0]["maxUploadBytes"], 5*PART)
        uid = str(uuid.uuid4())
        path = UPLOAD + "/" + uid
        parts = [self.data[i:i+PART] for i in range(0, len(self.data), PART)]
        intent = dict(uploadId=uid, connectionId=cid, sizeBytes=len(self.data), mimeType="video/mp4",
                      blockMd5=[hashlib.md5(part).hexdigest() for part in parts])
        self.call(UPLOAD, intent)
        self.call(path + "/chunk", parts[0], part=1)
        self.assertEqual(self.call(UPLOAD, intent)["completedParts"], [1])
        self.call(path + "/chunk", parts[0], part=1)
        self.call(path + "/chunk", parts[1], part=2, owner=self.other, status=400)
        self.call(UPLOAD, dict(intent, blockMd5=["0" * 32] * len(parts)), status=409)
        self.call(path + "/chunk", b"!" * len(parts[1]), part=2, status=400)
        for index, part in enumerate(parts[1:], 2):
            self.call(path + "/chunk", part, part=index)
        self.call(path + "/complete", {})
        payload = dict(title="Video", attested=True, sha256=hashlib.sha256(self.data).hexdigest())
        self.call(path + "/publish", dict(payload, attested=False), status=400)
        return cid, path, payload

    def test_wrong_sha256_is_terminal_and_not_indexed(self):
        _, path, payload = self.upload()
        wrong = dict(payload, sha256="0" * 64)
        result = self.call(path + "/publish", wrong)
        self.assertEqual(result["state"], "rejected")
        self.assertEqual(result["reason"], "digest_mismatch")
        self.assertTrue(self.call(path + "/publish", wrong)["replayed"])
        self.call(path + "/publish", payload, status=409)
        self.assertEqual(self.call("/feed")["items"], [])

    def test_withdraw_invalidates_existing_grant(self):
        cid, path, payload = self.upload()
        result = self.call(path + "/publish", payload)
        url = self.call("/feed")["items"][0]["mediaUrl"]
        self.call("/me/posts/withdraw", {"assetId": result["contentId"]})
        self.call(urlsplit(url).path[3:], status=404)

    def test_disconnect_hides_content_and_revokes_grants(self):
        cid, path, payload = self.upload()
        self.call(path + "/publish", payload)
        url = self.call("/feed")["items"][0]["mediaUrl"]
        self.call(ROOT + "disconnect", dict(connectionId=cid), owner=self.other, status=400)
        self.call(ROOT + "disconnect", dict(connectionId=cid))
        self.call(urlsplit(url).path[3:], status=404)
        self.assertEqual(self.call("/feed")["items"], [])

    def test_public_reference_never_expires_but_withdrawal_still_revokes(self):
        import time
        from mobster.terabox_delivery import _claims
        _, path, payload = self.upload()
        result = self.call(path + "/publish", payload)
        issued = int(time.time())
        with patch("mobster.terabox_delivery.time.time", return_value=issued):
            url = self.call("/feed")["items"][0]["mediaUrl"]
        media = urlsplit(url).path[3:]
        for elapsed in (301, 7201, 86400 * 365):
            # Patch only the locator clock; provider refresh behavior is covered separately.
            with patch("mobster.terabox_delivery._claims",
                       side_effect=lambda cloud, sealed, now: _claims(cloud, sealed, issued + elapsed)):
                self.assertEqual(self.call(media, header="bytes=10-29", status=206), self.data[10:30])
        self.call("/me/posts/withdraw", {"assetId": result["contentId"]})
        self.call(media, status=404)

    def test_upload_resume_publication_and_anonymous_seek(self):
        cid, path, payload = self.upload()
        published = self.call(path + "/publish", payload)
        self.assertTrue(self.call(path + "/publish", payload)["replayed"])
        feed = self.call("/feed")
        item, = feed["items"]
        self.assertEqual(item["contentId"], published["contentId"])
        url = item["mediaUrl"]
        self.assertTrue(url.startswith(CONFIG["PUBLIC_ORIGIN"] + "/v1/media/terabox/"))
        media = urlsplit(url).path[3:]
        self.call(media + "x", status=404)
        self.call(media, header="bytes=0-1,3-4", status=416)
        self.assertEqual(self.call(media, header=f"bytes={BLOCK-4}-{BLOCK+3}", status=206),
                         self.data[BLOCK-4:BLOCK+4])
        self.assertEqual(self.call(media), self.data)
        self.data = b"!" + self.data[1:]
        self.call(media, status=503)
        self.call(media, status=404)
        self.assertEqual(self.call("/feed")["items"], [])
        self.call(ROOT + "disconnect", dict(connectionId=cid))
        self.call(ROOT + "preflight", dict(connectionId=cid), status=400)
