"""Tests for the read-only ARENA library validation dispatcher."""
import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from arena_worker.library_validation_dispatch import validate_library_resource


ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "schemas/library-entry-v1.schema.json").read_text(encoding="utf-8"))
EXAMPLE = json.loads((ROOT / "examples/library-entry-example.json").read_text(encoding="utf-8"))


class LibraryValidationDispatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "surface.blend"
        self.payload = b"BLENDER-v400synthetic body"
        self.path.write_bytes(self.payload)
        self.manifest = copy.deepcopy(EXAMPLE)
        self.manifest["asset"]["size_bytes"] = len(self.payload)
        self.manifest["asset"]["sha256"] = hashlib.sha256(self.payload).hexdigest()
        self.manifest["compatibility"] = [
            {"application": "Blender", "version_range": "4.0.x"}
        ]

    def test_dispatches_blend_after_core_and_passes_both(self):
        report = validate_library_resource(self.manifest, self.path, SCHEMA)
        self.assertEqual(report.result, "passed")
        self.assertTrue(report.eligible)
        self.assertEqual(report.core.result, "passed")
        self.assertEqual(report.domain_policy.result, "passed")
        self.assertIsNotNone(report.specialized)
        self.assertEqual(report.specialized.blender_version, "4.0.0")
        self.assertEqual(report.as_dict()["specialized"]["result"], "passed")

    def test_defers_compressed_blend_until_isolated_inspection(self):
        payload = bytes.fromhex("28b52ffd") + b"synthetic compressed payload"
        self.path.write_bytes(payload)
        self.manifest["asset"]["size_bytes"] = len(payload)
        self.manifest["asset"]["sha256"] = hashlib.sha256(payload).hexdigest()
        report = validate_library_resource(self.manifest, self.path, SCHEMA)
        self.assertEqual(report.core.result, "passed")
        self.assertEqual(report.domain_policy.result, "passed")
        self.assertEqual(report.specialized.result, "deferred")
        self.assertTrue(report.specialized.inspection_required)
        self.assertEqual(report.result, "deferred")
        self.assertFalse(report.eligible)

    def test_rejects_blend_without_declared_blender_compatibility(self):
        self.manifest["compatibility"] = []
        report = validate_library_resource(self.manifest, self.path, SCHEMA)
        self.assertEqual(report.core.result, "passed")
        self.assertEqual(report.specialized.result, "failed")
        self.assertFalse(report.eligible)

    def test_rejects_blend_version_outside_declared_range(self):
        self.manifest["compatibility"][0]["version_range"] = "4.2.x"
        report = validate_library_resource(self.manifest, self.path, SCHEMA)
        self.assertEqual(report.result, "failed")
        self.assertFalse(report.eligible)

    def test_generic_failure_blocks_dispatch_result(self):
        self.manifest["asset"]["sha256"] = "b" * 64
        report = validate_library_resource(self.manifest, self.path, SCHEMA)
        self.assertEqual(report.core.result, "failed")
        self.assertEqual(report.specialized.result, "passed")
        self.assertFalse(report.eligible)

    def test_non_blend_format_runs_core_only(self):
        self.path.rename(self.path.with_suffix(".png"))
        self.manifest["id"] = "AST-000042"
        self.manifest["domain"] = "asset"
        self.manifest["asset"]["filename"] = "surface.png"
        self.manifest["asset"]["format"] = "png"
        self.manifest["asset"]["media_type"] = "image/png"
        report = validate_library_resource(self.manifest, self.path.with_suffix(".png"), SCHEMA)
        self.assertEqual(report.result, "passed")
        self.assertIsNone(report.specialized)

    def test_domain_policy_failure_blocks_eligibility(self):
        png_path = self.path.with_suffix(".png")
        self.path.rename(png_path)
        self.manifest["asset"]["filename"] = "surface.png"
        self.manifest["asset"]["format"] = "png"
        self.manifest["asset"]["media_type"] = "image/png"
        report = validate_library_resource(self.manifest, png_path, SCHEMA)
        self.assertEqual(report.core.result, "passed")
        self.assertEqual(report.domain_policy.result, "failed")
        self.assertFalse(report.eligible)

    def test_missing_blender_compatibility_blocks_material(self):
        self.manifest["compatibility"] = []
        report = validate_library_resource(self.manifest, self.path, SCHEMA)
        self.assertEqual(report.domain_policy.result, "failed")
        self.assertFalse(report.eligible)

    def test_dispatches_json_preset_content_validation(self):
        json_path = self.path.with_suffix(".json")
        payload = b'{"render":{"samples":64}}'
        json_path.write_bytes(payload)
        self.manifest["id"] = "PRE-000042"
        self.manifest["domain"] = "preset"
        self.manifest["asset"]["filename"] = "surface.json"
        self.manifest["asset"]["format"] = "json"
        self.manifest["asset"]["media_type"] = "application/json"
        self.manifest["asset"]["size_bytes"] = len(payload)
        self.manifest["asset"]["sha256"] = hashlib.sha256(payload).hexdigest()
        self.manifest["compatibility"] = []
        report = validate_library_resource(self.manifest, json_path, SCHEMA)
        self.assertEqual(report.result, "passed")
        self.assertEqual(report.specialized.as_dict()["format"], "json")

    def test_rejects_invalid_json_preset_content(self):
        json_path = self.path.with_suffix(".json")
        payload = b'{"render":'
        json_path.write_bytes(payload)
        self.manifest["id"] = "PRE-000042"
        self.manifest["domain"] = "preset"
        self.manifest["asset"]["filename"] = "surface.json"
        self.manifest["asset"]["format"] = "json"
        self.manifest["asset"]["media_type"] = "application/json"
        self.manifest["asset"]["size_bytes"] = len(payload)
        self.manifest["asset"]["sha256"] = hashlib.sha256(payload).hexdigest()
        self.manifest["compatibility"] = []
        report = validate_library_resource(self.manifest, json_path, SCHEMA)
        self.assertEqual(report.core.result, "passed")
        self.assertEqual(report.specialized.result, "failed")
        self.assertFalse(report.eligible)

    def test_does_not_mutate_manifest(self):
        before = copy.deepcopy(self.manifest)
        validate_library_resource(self.manifest, self.path, SCHEMA)
        self.assertEqual(self.manifest, before)


if __name__ == "__main__":
    unittest.main()
