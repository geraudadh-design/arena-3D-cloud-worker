"""Tests for authenticated Blender inspection attestation binding."""
import hashlib
import hmac
import json
import tempfile
import unittest
from pathlib import Path

from arena_worker.library_blender_limits import MAX_BLEND_INPUT_BYTES
from arena_worker.library_blender_attestation import (
    create_blender_inspection_attestation,
    validate_blender_inspection_attestation,
)

IMAGE = "sha256:" + "b" * 64
INSPECTOR = "1.0.0"
RUN_ID = "47526000000:1"
KEY = b"ARENA_TEST_ONLY_SIGNING_KEY_32_BYTES!!"


def valid_report(source):
    return {
        "report_schema": "arena.blender-inspection.v1",
        "source": {
            "size_bytes": len(source),
            "sha256": hashlib.sha256(source).hexdigest(),
        },
        "blender_version": "5.0.1",
        "counts": {
            "scenes": 1, "collections": 1, "objects": 2, "materials": 1,
            "armatures": 0, "images": 0, "linked_libraries": 0,
        },
        "scene_names": ["Scene"],
        "collection_names": ["Collection"],
        "object_names": ["Camera", "Cube"],
        "object_type_counts": {"CAMERA": 1, "MESH": 1},
        "material_names": ["Material"],
        "armatures": [],
        "truncated": {
            "scenes": False, "collections": False, "objects": False,
            "materials": False, "armatures": False,
        },
    }


class BlenderAttestationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.source_path = root / "project.blend"
        self.report_path = root / "report.json"
        self.attestation_path = root / "attestation.json"
        self.source = b"BLENDER-v5000-synthetic-source"
        self.source_path.write_bytes(self.source)
        self.report_path.write_text(json.dumps(valid_report(self.source)), encoding="utf-8")

    def create(self, key=KEY):
        raw = create_blender_inspection_attestation(
            self.report_path,
            self.source_path,
            image_digest=IMAGE,
            inspector_version=INSPECTOR,
            run_id=RUN_ID,
            signing_key=key,
        )
        self.attestation_path.write_bytes(raw)

    def validate(self, **overrides):
        args = {
            "image_digest": IMAGE,
            "inspector_version": INSPECTOR,
            "run_id": RUN_ID,
            "signing_key": KEY,
        }
        args.update(overrides)
        return validate_blender_inspection_attestation(
            self.attestation_path,
            self.report_path,
            self.source_path,
            **args,
        )

    def test_creates_and_verifies_bound_attestation(self):
        self.create()
        result = self.validate()
        self.assertTrue(result.eligible)
        self.assertEqual(result.result, "passed")
        self.assertEqual(len(result.attestation_sha256), 64)
        self.assertEqual(result.key_id, hashlib.sha256(KEY).hexdigest()[:16])

    def test_rejects_wrong_signing_key(self):
        self.create()
        result = self.validate(signing_key=b"X" * 32)
        self.assertFalse(result.eligible)
        self.assertIn("signature_mismatch", result.errors)
        self.assertIn("key_id_mismatch", result.errors)

    def test_rejects_source_file_change(self):
        self.create()
        self.source_path.write_bytes(self.source + b"changed")
        result = self.validate()
        self.assertIn("source_identity_mismatch", result.errors)

    def test_rejects_report_file_change(self):
        self.create()
        self.report_path.write_text(
            json.dumps(valid_report(self.source), sort_keys=True) + " ",
            encoding="utf-8",
        )
        result = self.validate()
        self.assertIn("report_identity_mismatch", result.errors)

    def test_rejects_image_digest_mismatch(self):
        self.create()
        result = self.validate(image_digest="sha256:" + "c" * 64)
        self.assertIn("image_digest_mismatch", result.errors)

    def test_rejects_inspector_version_mismatch(self):
        self.create()
        result = self.validate(inspector_version="1.0.1")
        self.assertIn("inspector_version_mismatch", result.errors)

    def test_rejects_run_id_mismatch(self):
        self.create()
        result = self.validate(run_id="another-run")
        self.assertIn("run_id_mismatch", result.errors)

    def test_rejects_malformed_key_id(self):
        self.create()
        data = json.loads(self.attestation_path.read_text(encoding="utf-8"))
        data["payload"]["key_id"] = "not-a-key-id"
        self.attestation_path.write_text(json.dumps(data), encoding="utf-8")
        result = self.validate()
        self.assertIn("attestation_key_id_invalid", result.errors)

    def test_rejects_modified_hmac_signature(self):
        self.create()
        data = json.loads(self.attestation_path.read_text(encoding="utf-8"))
        signature = data["signature"]
        data["signature"] = ("0" if signature[0] != "0" else "1") + signature[1:]
        self.attestation_path.write_text(json.dumps(data), encoding="utf-8")
        result = self.validate()
        self.assertFalse(result.eligible)
        self.assertIn("signature_mismatch", result.errors)

    def test_rejects_tampered_signature(self):
        self.create()
        data = json.loads(self.attestation_path.read_text(encoding="utf-8"))
        data["payload"]["run_id"] = "tampered"
        self.attestation_path.write_text(json.dumps(data), encoding="utf-8")
        result = self.validate()
        self.assertIn("signature_mismatch", result.errors)

    def test_rejects_duplicate_json_keys(self):
        self.attestation_path.write_text(
            '{"algorithm":"HMAC-SHA256","algorithm":"none"}', encoding="utf-8"
        )
        result = self.validate()
        self.assertFalse(result.eligible)

    def test_rejects_symlink_attestation(self):
        self.create()
        link = Path(self.temp.name) / "attestation-link.json"
        link.symlink_to(self.attestation_path)
        result = validate_blender_inspection_attestation(
            link, self.report_path, self.source_path,
            image_digest=IMAGE, inspector_version=INSPECTOR,
            run_id=RUN_ID, signing_key=KEY,
        )
        self.assertIn("file_invalid", result.errors)

    def test_rejects_report_claiming_different_source_bytes(self):
        report = valid_report(self.source)
        report["source"]["sha256"] = "f" * 64
        self.report_path.write_text(json.dumps(report), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "report_source_identity_mismatch"):
            create_blender_inspection_attestation(
                self.report_path, self.source_path,
                image_digest=IMAGE, inspector_version=INSPECTOR,
                run_id=RUN_ID, signing_key=KEY,
            )

    def test_rejects_oversized_source_before_attestation(self):
        self.source_path.chmod(0o644)
        with self.source_path.open("wb") as stream:
            stream.truncate(MAX_BLEND_INPUT_BYTES + 1)
        with self.assertRaisesRegex(ValueError, "file_size_limit_exceeded"):
            create_blender_inspection_attestation(
                self.report_path, self.source_path,
                image_digest=IMAGE, inspector_version=INSPECTOR,
                run_id=RUN_ID, signing_key=KEY,
            )

    def test_rejects_short_signing_key(self):
        with self.assertRaises(ValueError):
            create_blender_inspection_attestation(
                self.report_path, self.source_path,
                image_digest=IMAGE, inspector_version=INSPECTOR,
                run_id=RUN_ID, signing_key=b"short",
            )


if __name__ == "__main__":
    unittest.main()
