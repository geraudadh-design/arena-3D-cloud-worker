"""Tests for the TEST-only, read-only Google Drive downloader."""
import hashlib
import json
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from urllib.request import Request

from arena_worker.drive_readonly import (
    DriveConfigurationError,
    DriveObjectError,
    DriveTransferError,
    GoogleDriveReadOnly,
)


class FakeResponse:
    def __init__(self, body, *, headers=None, url="https://www.googleapis.com/drive/v3/files/test-file"):
        self._body = body
        self._offset = 0
        self.headers = Message()
        for key, value in (headers or {}).items():
            self.headers[key] = str(value)
        self._url = url
        self.closed = False

    def read(self, amount=-1):
        if amount < 0:
            amount = len(self._body) - self._offset
        part = self._body[self._offset:self._offset + amount]
        self._offset += len(part)
        return part

    def geturl(self):
        return self._url

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class QueueOpener:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, request, timeout=60):
        self.requests.append(request)
        if not self.responses:
            raise AssertionError("Unexpected HTTP request")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def metadata(size, *, file_id="test-file", name="pilot.blend", trashed=False):
    return json.dumps({
        "id": file_id,
        "name": name,
        "mimeType": "application/octet-stream",
        "size": str(size),
        "trashed": trashed,
    }).encode()


class GoogleDriveReadOnlyTests(unittest.TestCase):
    def test_requires_explicit_test_environment_and_token(self):
        with self.assertRaises(DriveConfigurationError):
            GoogleDriveReadOnly(environment="production", access_token="token")
        with self.assertRaises(DriveConfigurationError):
            GoogleDriveReadOnly(environment="test", access_token="")

    def test_rejects_invalid_file_id_before_network(self):
        opener = QueueOpener([])
        client = GoogleDriveReadOnly(environment="test", access_token="secret", opener=opener)
        with self.assertRaises(DriveObjectError):
            client.get_metadata("../private")
        self.assertEqual(opener.requests, [])

    def test_download_streams_and_returns_verified_sha256(self):
        payload = b"ARENA binary test payload" * 100
        opener = QueueOpener([
            FakeResponse(metadata(len(payload)), headers={"Content-Length": len(metadata(len(payload)))}),
            FakeResponse(payload, headers={"Content-Length": len(payload)}),
        ])
        client = GoogleDriveReadOnly(environment="test", access_token="test-token", opener=opener)
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "pilot.blend"
            receipt = client.download_to_path("test-file", target)
            self.assertEqual(target.read_bytes(), payload)
            self.assertEqual(receipt.sha256, hashlib.sha256(payload).hexdigest())
            self.assertEqual(receipt.size_bytes, len(payload))
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.assertEqual(len(opener.requests), 2)
        self.assertEqual(opener.requests[0].get_method(), "GET")
        self.assertEqual(opener.requests[0].get_header("Authorization"), "Bearer test-token")
        self.assertIn("alt=media", opener.requests[1].full_url)

    def test_rejects_metadata_identity_mismatch(self):
        opener = QueueOpener([FakeResponse(metadata(10, file_id="another-file"))])
        client = GoogleDriveReadOnly(environment="test", access_token="token", opener=opener)
        with self.assertRaises(DriveObjectError):
            client.get_metadata("test-file")

    def test_rejects_trashed_file(self):
        opener = QueueOpener([FakeResponse(metadata(10, trashed=True))])
        client = GoogleDriveReadOnly(environment="test", access_token="token", opener=opener)
        with self.assertRaises(DriveObjectError):
            client.get_metadata("test-file")

    def test_rejects_file_larger_than_configured_limit(self):
        opener = QueueOpener([FakeResponse(metadata(100))])
        client = GoogleDriveReadOnly(environment="test", access_token="token",
                                     max_size_bytes=50, opener=opener)
        with self.assertRaises(DriveTransferError):
            client.get_metadata("test-file")

    def test_rejects_truncated_transfer_and_removes_partial_file(self):
        payload = b"short"
        opener = QueueOpener([
            FakeResponse(metadata(10)),
            FakeResponse(payload, headers={"Content-Length": len(payload)}),
        ])
        client = GoogleDriveReadOnly(environment="test", access_token="token", opener=opener)
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "partial.blend"
            with self.assertRaises(DriveTransferError):
                client.download_to_path("test-file", target)
            self.assertFalse(target.exists())

    def test_never_overwrites_existing_destination(self):
        opener = QueueOpener([FakeResponse(metadata(5))])
        client = GoogleDriveReadOnly(environment="test", access_token="token", opener=opener)
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "existing.bin"
            target.write_bytes(b"keep")
            with self.assertRaises(DriveConfigurationError):
                client.download_to_path("test-file", target)
            self.assertEqual(target.read_bytes(), b"keep")

    def test_rejects_non_https_response(self):
        opener = QueueOpener([
            FakeResponse(metadata(5), url="http://example.invalid/file")
        ])
        client = GoogleDriveReadOnly(environment="test", access_token="token", opener=opener)
        with self.assertRaises(DriveTransferError):
            client.get_metadata("test-file")


    def test_uses_token_provider_for_each_drive_request(self):
        class Provider:
            def __init__(self):
                self.calls = 0

            def get_access_token(self):
                self.calls += 1
                return f"token-{self.calls}"

        payload = b"hello"
        opener = QueueOpener([
            FakeResponse(metadata(len(payload))),
            FakeResponse(payload),
        ])
        provider = Provider()
        client = GoogleDriveReadOnly(
            environment="test", token_provider=provider, opener=opener
        )
        with tempfile.TemporaryDirectory() as folder:
            client.download_to_path("test-file", Path(folder) / "asset.bin")
        self.assertEqual(provider.calls, 2)
        self.assertEqual(opener.requests[0].get_header("Authorization"), "Bearer token-1")
        self.assertEqual(opener.requests[1].get_header("Authorization"), "Bearer token-2")

    def test_rejects_static_token_and_provider_together(self):
        with self.assertRaises(DriveConfigurationError):
            GoogleDriveReadOnly(
                environment="test", access_token="static",
                token_provider=object()
            )


if __name__ == "__main__":
    unittest.main()
