"""Tests for read-only local ARENA asset validation."""
import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from arena_worker.library_validation import validate_local_asset


ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "schemas/library-entry-v1.schema.json").read_text(encoding="utf-8"))
EXAMPLE = json.loads((ROOT / "examples/library-entry-example.json").read_text(encoding="utf-8"))


class LibraryValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "surface.blend"
        self.payload = b"synthetic blender asset bytes"
        self.path.write_bytes(self.payload)
        self.manifest = copy.deepcopy(EXAMPLE)
        self.manifest["asset"]["size_bytes"] = len(self.payload)
        self.manifest["asset"]["sha256"] = hashlib.sha256(self.payload).hexdigest()

    def test_valid_file_and_rights_pass(self):
        report = validate_local_asset(self.manifest, self.path, SCHEMA)
        self.assertEqual(report.result, "passed")
        self.assertTrue(report.eligible)

    def test_rejects_size_mismatch(self):
        self.manifest["asset"]["size_bytes"] += 1
        report = validate_local_asset(self.manifest, self.path, SCHEMA)
        self.assertEqual(report.result, "failed")
        self.assertFalse(report.eligible)
        self.assertIn("byte_size", [item.name for item in report.checks])

    def test_rejects_hash_mismatch(self):
        self.manifest["asset"]["sha256"] = "b" * 64
        report = validate_local_asset(self.manifest, self.path, SCHEMA)
        self.assertEqual(report.result, "failed")

    def test_rejects_format_mismatch(self):
        self.path.rename(self.path.with_suffix(".png"))
        report = validate_local_asset(self.manifest, self.path.with_suffix(".png"), SCHEMA)
        self.assertEqual(report.result, "failed")

    def test_rejects_unknown_or_restricted_rights(self):
        for rights in ("unknown", "restricted"):
            manifest = copy.deepcopy(self.manifest)
            manifest["licensing"]["rights_status"] = rights
            report = validate_local_asset(manifest, self.path, SCHEMA)
            self.assertEqual(report.result, "failed")

    def test_rejects_missing_required_dependency(self):
        self.manifest["dependencies"] = [{
            "resource_id": "AST-000001",
            "version_constraint": ">=1.0.0",
            "required": True,
        }]
        report = validate_local_asset(self.manifest, self.path, SCHEMA)
        self.assertEqual(report.result, "failed")

    def test_accepts_valid_required_dependency(self):
        self.manifest["dependencies"] = [{
            "resource_id": "AST-000001",
            "version_constraint": ">=1.0.0",
            "required": True,
        }]
        dependency = copy.deepcopy(EXAMPLE)
        dependency.update({"id": "AST-000001", "domain": "asset", "status": "validated"})
        dependency["version"] = "1.2.0"
        report = validate_local_asset(
            self.manifest, self.path, SCHEMA, dependency_manifests=[dependency]
        )
        self.assertEqual(report.result, "passed")

    def test_rejects_dependency_version_or_lifecycle_mismatch(self):
        self.manifest["dependencies"] = [{
            "resource_id": "AST-000001",
            "version_constraint": ">=2.0.0",
            "required": True,
        }]
        dependency = copy.deepcopy(EXAMPLE)
        dependency.update({"id": "AST-000001", "domain": "asset", "status": "draft"})
        dependency["version"] = "1.2.0"
        report = validate_local_asset(
            self.manifest, self.path, SCHEMA, dependency_manifests=[dependency]
        )
        self.assertEqual(report.result, "failed")

    def test_does_not_mutate_manifest(self):
        before = copy.deepcopy(self.manifest)
        validate_local_asset(self.manifest, self.path, SCHEMA)
        self.assertEqual(self.manifest, before)


if __name__ == "__main__":
    unittest.main()
