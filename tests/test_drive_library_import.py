"""End-to-end TEST bridge tests with mocked Google Drive HTTP responses."""
import hashlib
import json
import tempfile
import unittest
from email.message import Message
from pathlib import Path

from arena_worker.drive_readonly import GoogleDriveReadOnly
from arena_worker.drive_library_import import (
    DriveImportVerificationError,
    import_drive_file_to_test_library,
)
from arena_worker.library_import import LibraryImporter
from arena_worker.library_registry import LibraryRegistry


ROOT = Path(__file__).resolve().parents[1]
SCHEMA = ROOT / "schemas" / "library-entry-v1.schema.json"


class FakeResponse:
    def __init__(self, body):
        self.body = body
        self.headers = Message()

    def read(self, amount=-1):
        if amount < 0:
            amount = len(self.body)
        result, self.body = self.body[:amount], self.body[amount:]
        return result

    def geturl(self):
        return "https://www.googleapis.com/drive/v3/files/test-file"

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class FakeOpener:
    def __init__(self, responses):
        self.responses = list(responses)

    def __call__(self, request, timeout=60):
        if not self.responses:
            raise AssertionError("Unexpected HTTP request")
        return self.responses.pop(0)


def drive_metadata(payload):
    return json.dumps({
        "id": "test-file",
        "name": "ARENA_001_HOMME_URBAIN.blend",
        "mimeType": "application/octet-stream",
        "size": str(len(payload)),
        "trashed": False,
    }).encode()


class DriveLibraryImportBridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.staging = root / "staging"
        self.staging.mkdir()
        self.artifacts = root / "artifacts"
        self.artifacts.mkdir()
        self.manifests = root / "manifests"
        self.manifests.mkdir()
        self.registry = LibraryRegistry(root / "registry.sqlite3")
        self.importer = LibraryImporter(
            environment="test",
            artifact_root=self.artifacts,
            manifest_root=self.manifests,
            schema_path=SCHEMA,
            registry=self.registry,
        )
        self.payload = b"approved Blender TEST payload"
        self.digest = hashlib.sha256(self.payload).hexdigest()

    def make_drive(self):
        return GoogleDriveReadOnly(
            environment="test",
            access_token="fake-test-token",
            opener=FakeOpener([
                FakeResponse(drive_metadata(self.payload)),
                FakeResponse(drive_metadata(self.payload)),
                FakeResponse(self.payload),
            ]),
        )

    def test_verified_drive_file_becomes_unknown_rights_draft_and_stage_is_cleaned(self):
        receipt = import_drive_file_to_test_library(
            drive=self.make_drive(),
            importer=self.importer,
            file_id="test-file",
            expected_size_bytes=len(self.payload),
            expected_sha256=self.digest,
            staging_root=self.staging,
            domain="asset",
            resource_name="Approved pilot copy",
        )
        self.assertEqual(receipt.status, "draft")
        self.assertEqual(receipt.sha256, self.digest)
        manifest = json.loads((self.manifests / receipt.manifest_name).read_text())
        self.assertEqual(manifest["licensing"]["rights_status"], "unknown")
        self.assertEqual(manifest["provenance"]["source_type"], "unknown")
        self.assertEqual(list(self.staging.iterdir()), [])
        blob = self.artifacts / "sha256" / self.digest[:2] / f"{self.digest}.blend"
        self.assertEqual(blob.read_bytes(), self.payload)

    def test_hash_mismatch_fails_before_any_library_registration(self):
        with self.assertRaises(DriveImportVerificationError):
            import_drive_file_to_test_library(
                drive=self.make_drive(),
                importer=self.importer,
                file_id="test-file",
                expected_size_bytes=len(self.payload),
                expected_sha256="0" * 64,
                staging_root=self.staging,
                domain="asset",
                resource_name="Must not import",
            )
        self.assertEqual(self.registry.list_ids(), ())
        self.assertEqual(list(self.manifests.iterdir()), [])
        self.assertEqual(list(self.staging.iterdir()), [])

    def test_caller_cannot_claim_unreviewed_rights(self):
        with self.assertRaises(DriveImportVerificationError):
            import_drive_file_to_test_library(
                drive=self.make_drive(),
                importer=self.importer,
                file_id="test-file",
                expected_size_bytes=len(self.payload),
                expected_sha256=self.digest,
                staging_root=self.staging,
                domain="asset",
                resource_name="No rights shortcut",
                rights_status="owned",
            )
        self.assertEqual(self.registry.list_ids(), ())


if __name__ == "__main__":
    unittest.main()
