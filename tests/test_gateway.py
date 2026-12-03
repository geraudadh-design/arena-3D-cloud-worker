import base64
import hashlib
import json
import unittest
from unittest.mock import patch

from arena_worker.gateway import (
    DriveGatewayClient,
    GatewayConfig,
    GatewayError,
)


class GatewayConfigTests(unittest.TestCase):
    def test_loads_gateway_credentials_without_exposing_token(self):
        config = GatewayConfig.from_env({
            "ARENA_GATEWAY_URL": "https://example.invalid/exec",
            "ARENA_GATEWAY_TOKEN": "private-test-token",
        })
        self.assertEqual(config.url, "https://example.invalid/exec")
        self.assertNotIn("private-test-token", repr(config))

    def test_rejects_missing_gateway_url(self):
        with self.assertRaisesRegex(GatewayError, "ARENA_GATEWAY_URL"):
            GatewayConfig.from_env({"ARENA_GATEWAY_TOKEN": "secret"})

    def test_rejects_missing_gateway_token(self):
        with self.assertRaisesRegex(GatewayError, "ARENA_GATEWAY_TOKEN"):
            GatewayConfig.from_env({"ARENA_GATEWAY_URL": "https://example.invalid/exec"})

    def test_rejects_non_https_gateway_url(self):
        with self.assertRaisesRegex(GatewayError, "HTTPS"):
            GatewayConfig.from_env({
                "ARENA_GATEWAY_URL": "http://example.invalid/exec",
                "ARENA_GATEWAY_TOKEN": "secret",
            })


class GatewayClientTests(unittest.TestCase):
    def setUp(self):
        self.client = DriveGatewayClient(
            GatewayConfig("https://example.invalid/exec", "private-test-token")
        )

    @patch("arena_worker.gateway.urlopen")
    def test_ping_sends_token_in_json_body(self, mocked_urlopen):
        class Response:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return b'{"ok":true,"status":"ONLINE"}'

        mocked_urlopen.return_value = Response()
        result = self.client.ping()
        self.assertEqual(result["status"], "ONLINE")
        request = mocked_urlopen.call_args.args[0]
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(payload["action"], "ping")
        self.assertEqual(payload["token"], "private-test-token")

    @patch("arena_worker.gateway.urlopen")
    def test_inventory_sends_bounded_read_only_request(self, mocked_urlopen):
        class Response:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return b'{"ok":true,"entries":[],"truncated":false}'

        mocked_urlopen.return_value = Response()
        result = self.client.inventory(max_depth=4, max_items=200)
        self.assertEqual(result["entries"], [])
        request = mocked_urlopen.call_args.args[0]
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(payload["action"], "inventory")
        self.assertEqual(payload["maxDepth"], 4)
        self.assertEqual(payload["maxItems"], 200)

    def test_inventory_limits_are_validated_locally(self):
        with self.assertRaisesRegex(GatewayError, "max_depth"):
            self.client.inventory(max_depth=99)
        with self.assertRaisesRegex(GatewayError, "max_items"):
            self.client.inventory(max_items=0)

    @patch("arena_worker.gateway.urlopen")
    def test_upload_uses_chunks_and_checks_receipt(self, mocked_urlopen):
        content = b"test-upload-content"
        digest = hashlib.sha256(content).hexdigest()
        replies = [
            {"ok": True, "sessionId": "session-1", "chunkSize": 12288, "totalChunks": 1},
            {"ok": True, "status": "CHUNK_RECEIVED"},
            {"ok": True, "fileId": "drive-file", "fileSize": len(content), "sha256": digest},
        ]

        class Response:
            def __init__(self, body):
                self.body = body
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return json.dumps(self.body).encode("utf-8")

        mocked_urlopen.side_effect = [Response(reply) for reply in replies]
        result = self.client.upload_bytes("test.txt", content, "text/plain")
        self.assertEqual(result["fileId"], "drive-file")
        self.assertEqual(mocked_urlopen.call_count, 3)

    @patch("arena_worker.gateway.urlopen")
    def test_download_reassembles_and_verifies_sha256(self, mocked_urlopen):
        content = b"test-download-content"
        digest = hashlib.sha256(content).hexdigest()
        replies = [
            {"ok": True, "fileSize": len(content), "totalChunks": 1,
             "chunkSize": 12288, "sha256": digest},
            {"ok": True, "index": 0, "data": base64.b64encode(content).decode("ascii")},
        ]

        class Response:
            def __init__(self, body):
                self.body = body
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return json.dumps(self.body).encode("utf-8")

        mocked_urlopen.side_effect = [Response(reply) for reply in replies]
        self.assertEqual(self.client.download_bytes("drive-file"), content)
        self.assertEqual(mocked_urlopen.call_count, 2)

    @patch("arena_worker.gateway.urlopen")
    def test_download_rejects_corrupted_content(self, mocked_urlopen):
        content = b"valid-content"
        replies = [
            {"ok": True, "fileSize": len(content), "totalChunks": 1,
             "chunkSize": 12288, "sha256": "0" * 64},
            {"ok": True, "index": 0,
             "data": base64.b64encode(content).decode("ascii")},
        ]

        class Response:
            def __init__(self, body):
                self.body = body
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return json.dumps(self.body).encode("utf-8")

        mocked_urlopen.side_effect = [Response(reply) for reply in replies]
        with self.assertRaisesRegex(GatewayError, "SHA-256"):
            self.client.download_bytes("drive-file")


if __name__ == "__main__":
    unittest.main()
