"""Tests for strict Blender inspection report validation."""
import json
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from arena_worker.library_blender_report import (
    MAX_BLENDER_REPORT_BYTES,
    validate_blender_inspection_report,
)


def valid_report():
    return {
        "report_schema": "arena.blender-inspection.v1",
        "source": {"size_bytes": 123, "sha256": "a" * 64},
        "blender_version": "5.0.1",
        "counts": {
            "scenes": 1,
            "collections": 1,
            "objects": 2,
            "materials": 1,
            "armatures": 1,
            "images": 0,
            "linked_libraries": 0,
        },
        "scene_names": ["Main"],
        "collection_names": ["Set"],
        "object_names": ["Camera", "Hero"],
        "object_type_counts": {"CAMERA": 1, "MESH": 1},
        "material_names": ["Mat"],
        "armatures": [{"name": "Human", "bone_count": 3}],
        "truncated": {
            "scenes": False,
            "collections": False,
            "objects": False,
            "materials": False,
            "armatures": False,
        },
    }


class BlenderReportValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "report.json"

    def write(self, data):
        self.path.write_text(json.dumps(data), encoding="utf-8")

    def test_accepts_valid_allowlisted_report(self):
        self.write(valid_report())
        result = validate_blender_inspection_report(self.path)
        self.assertEqual(result.result, "passed")
        self.assertTrue(result.eligible)

    def test_rejects_invalid_source_identity(self):
        report = valid_report()
        report["source"]["sha256"] = "not-a-sha256"
        self.write(report)
        self.assertIn("source_sha256_invalid", validate_blender_inspection_report(self.path).errors)

    def test_rejects_unlisted_top_level_fields(self):
        report = valid_report()
        report["filepath"] = "/private/project.blend"
        self.write(report)
        self.assertIn("top_level_fields_invalid", validate_blender_inspection_report(self.path).errors)

    def test_rejects_object_type_count_mismatch(self):
        report = valid_report()
        report["object_type_counts"] = {"MESH": 1}
        self.write(report)
        self.assertIn("object_type_total_mismatch", validate_blender_inspection_report(self.path).errors)

    def test_rejects_inconsistent_truncation_flag(self):
        report = valid_report()
        report["truncated"]["objects"] = True
        self.write(report)
        self.assertIn("truncation_flag_mismatch:objects", validate_blender_inspection_report(self.path).errors)

    def test_rejects_boolean_as_numeric_count(self):
        report = valid_report()
        report["counts"]["objects"] = True
        self.write(report)
        self.assertIn("count_invalid:objects", validate_blender_inspection_report(self.path).errors)

    def test_rejects_duplicate_json_keys(self):
        self.path.write_text('{"report_schema":"arena.blender-inspection.v1","report_schema":"other"}', encoding="utf-8")
        self.assertEqual(validate_blender_inspection_report(self.path).result, "failed")

    def test_rejects_non_standard_json_constant(self):
        self.path.write_text('{"value":NaN}', encoding="utf-8")
        self.assertEqual(validate_blender_inspection_report(self.path).result, "failed")

    def test_rejects_oversized_report(self):
        self.path.write_bytes(b" " * (MAX_BLENDER_REPORT_BYTES + 1))
        result = validate_blender_inspection_report(self.path)
        self.assertEqual(result.result, "failed")
        self.assertIn("report_size_limit_exceeded", result.errors)

    def test_report_read_is_bounded_at_limit_plus_one(self):
        self.path.write_bytes(b" " * (MAX_BLENDER_REPORT_BYTES + 1))
        with mock.patch.object(Path, "read_bytes", side_effect=AssertionError("unbounded read")):
            result = validate_blender_inspection_report(self.path)
        self.assertIn("report_size_limit_exceeded", result.errors)

    def test_rejects_missing_report(self):
        self.assertEqual(validate_blender_inspection_report(self.path).result, "failed")

    def test_rejects_symlink_report(self):
        target = Path(self.temp.name) / "target.json"
        target.write_text(json.dumps(valid_report()), encoding="utf-8")
        self.path.symlink_to(target)
        self.assertEqual(validate_blender_inspection_report(self.path).result, "failed")


if __name__ == "__main__":
    unittest.main()
