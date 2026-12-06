import base64
import hashlib
import io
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

    @staticmethod
    def response(body):
        class Response:
            def __init__(self, value):
                self.value = value

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps(self.value).encode("utf-8")

        return Response(body)

    @patch("arena_worker.gateway.urlopen")
    def test_ping_sends_token_in_json_body(self, mocked_urlopen):
        mocked_urlopen.return_value = self.response({"ok": True, "status": "ONLINE"})
        result = self.client.ping()
        self.assertEqual(result["status"], "ONLINE")
        request = mocked_urlopen.call_args.args[0]
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(payload["action"], "ping")
        self.assertEqual(payload["token"], "private-test-token")

    @patch("arena_worker.gateway.urlopen")
    def test_inventory_sends_bounded_read_only_request(self, mocked_urlopen):
        mocked_urlopen.return_value = self.response({
            "ok": True, "entries": [], "truncated": False
        })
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
    def test_upload_uses_stable_idempotency_key_and_checks_receipt(self, mocked_urlopen):
        content = b"test-upload-content"
        digest = hashlib.sha256(content).hexdigest()
        key = "a" * 32
        replies = [
            {"ok": True, "status": "UPLOAD_STARTED", "sessionId": key,
             "chunkSize": 12288, "totalChunks": 1},
            {"ok": True, "status": "CHUNK_RECEIVED"},
            {"ok": True, "status": "UPLOAD_COMPLETED", "fileId": "drive-file",
             "fileName": "test.txt", "fileSize": len(content), "sha256": digest},
        ]
        mocked_urlopen.side_effect = [self.response(reply) for reply in replies]

        result = self.client.upload_bytes(
            "test.txt", content, "text/plain", idempotency_key=key
        )
        self.assertEqual(result["fileId"], "drive-file")
        self.assertEqual(mocked_urlopen.call_count, 3)

        start_payload = json.loads(mocked_urlopen.call_args_list[0].args[0].data.decode())
        self.assertEqual(start_payload["action"], "upload_start")
        self.assertEqual(start_payload["idempotencyKey"], key)

    @patch("arena_worker.gateway.urlopen")
    def test_upload_completed_start_replay_returns_receipt_without_chunks(self, mocked_urlopen):
        content = b"already-uploaded"
        digest = hashlib.sha256(content).hexdigest()
        mocked_urlopen.return_value = self.response({
            "ok": True,
            "status": "UPLOAD_COMPLETED",
            "fileId": "existing-file",
            "fileName": "test.bin",
            "fileSize": len(content),
            "sha256": digest,
            "idempotentReplay": True,
        })

        result = self.client.upload_bytes(
            "test.bin", content, idempotency_key="b" * 32
        )
        self.assertEqual(result["fileId"], "existing-file")
        self.assertEqual(mocked_urlopen.call_count, 1)

    def test_upload_rejects_invalid_idempotency_key(self):
        with self.assertRaisesRegex(GatewayError, "idempotency key"):
            self.client.upload_bytes("test.txt", b"x", idempotency_key="not-a-key")

    @patch("arena_worker.gateway.urlopen")
    def test_download_streams_chunks_and_verifies_sha256(self, mocked_urlopen):
        content = b"test-download-content"
        digest = hashlib.sha256(content).hexdigest()
        replies = [
            {"ok": True, "fileSize": len(content), "totalChunks": 1,
             "chunkSize": 12288, "sha256": digest, "mimeType": "text/plain",
             "fileName": "test.txt"},
            {"ok": True, "fileId": "drive-file", "index": 0,
             "data": base64.b64encode(content).decode("ascii")},
        ]
        mocked_urlopen.side_effect = [self.response(reply) for reply in replies]

        destination = io.BytesIO()
        receipt = self.client.download_to("drive-file", destination)
        self.assertEqual(destination.getvalue(), content)
        self.assertEqual(receipt["sha256"], digest)
        self.assertEqual(receipt["fileSize"], len(content))
        self.assertEqual(mocked_urlopen.call_count, 2)

    @patch("arena_worker.gateway.urlopen")
    def test_download_bytes_remains_compatible(self, mocked_urlopen):
        content = b"compatibility-helper"
        digest = hashlib.sha256(content).hexdigest()
        replies = [
            {"ok": True, "fileSize": len(content), "totalChunks": 1,
             "chunkSize": 12288, "sha256": digest},
            {"ok": True, "fileId": "drive-file", "index": 0,
             "data": base64.b64encode(content).decode("ascii")},
        ]
        mocked_urlopen.side_effect = [self.response(reply) for reply in replies]
        self.assertEqual(self.client.download_bytes("drive-file"), content)

    @patch("arena_worker.gateway.urlopen")
    def test_download_rejects_corrupted_content(self, mocked_urlopen):
        content = b"valid-content"
        replies = [
            {"ok": True, "fileSize": len(content), "totalChunks": 1,
             "chunkSize": 12288, "sha256": "0" * 64},
            {"ok": True, "fileId": "drive-file", "index": 0,
             "data": base64.b64encode(content).decode("ascii")},
        ]
        mocked_urlopen.side_effect = [self.response(reply) for reply in replies]
        with self.assertRaisesRegex(GatewayError, "SHA-256"):
            self.client.download_bytes("drive-file")

    @patch("arena_worker.gateway.urlopen")
    def test_download_rejects_wrong_chunk_identity(self, mocked_urlopen):
        content = b"valid-content"
        digest = hashlib.sha256(content).hexdigest()
        replies = [
            {"ok": True, "fileSize": len(content), "totalChunks": 1,
             "chunkSize": 12288, "sha256": digest},
            {"ok": True, "fileId": "different-file", "index": 0,
             "data": base64.b64encode(content).decode("ascii")},
        ]
        mocked_urlopen.side_effect = [self.response(reply) for reply in replies]
        with self.assertRaisesRegex(GatewayError, "file identity"):
            self.client.download_bytes("drive-file")


if __name__ == "__main__":
    unittest.main()
