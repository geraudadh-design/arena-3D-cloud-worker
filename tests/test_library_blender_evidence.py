"""Tests for Blender report evidence and compatibility matching."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from arena_worker.library_blender_evidence import validate_blender_inspection_evidence


def valid_report(version="5.0.1"):
    return {
        "report_schema": "arena.blender-inspection.v1",
        "source": {"size_bytes": 123, "sha256": "a" * 64},
        "blender_version": version,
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


class BlenderInspectionEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "report.json"

    def write(self, report):
        self.path.write_text(json.dumps(report), encoding="utf-8")

    def test_accepts_report_version_in_declared_range(self):
        self.write(valid_report())
        result = validate_blender_inspection_evidence(
            self.path,
            compatibility_ranges=("5.0.x",),
            expected_source_size_bytes=123,
            expected_source_sha256="a" * 64,
        )
        self.assertTrue(result.eligible)
        self.assertEqual(result.result, "passed")
        self.assertEqual(result.blender_version, "5.0.1")
        self.assertEqual(len(result.report_sha256), 64)

    def test_rejects_missing_expected_source_identity(self):
        self.write(valid_report())
        result = validate_blender_inspection_evidence(
            self.path, compatibility_ranges=("5.0.x",)
        )
        self.assertFalse(result.eligible)
        self.assertIn("expected_source_identity_required", result.errors)

    def test_accepts_matching_source_identity(self):
        self.write(valid_report())
        result = validate_blender_inspection_evidence(
            self.path,
            compatibility_ranges=("5.0.x",),
            expected_source_size_bytes=123,
            expected_source_sha256="a" * 64,
        )
        self.assertTrue(result.eligible)
        self.assertEqual(result.source_size_bytes, 123)
        self.assertEqual(result.source_sha256, "a" * 64)

    def test_rejects_incomplete_expected_source_identity(self):
        self.write(valid_report())
        result = validate_blender_inspection_evidence(
            self.path,
            compatibility_ranges=("5.0.x",),
            expected_source_sha256="a" * 64,
        )
        self.assertIn("expected_source_identity_incomplete", result.errors)

    def test_rejects_source_size_mismatch(self):
        self.write(valid_report())
        result = validate_blender_inspection_evidence(
            self.path,
            compatibility_ranges=("5.0.x",),
            expected_source_size_bytes=124,
            expected_source_sha256="a" * 64,
        )
        self.assertIn("source_size_mismatch", result.errors)

    def test_rejects_source_sha256_mismatch(self):
        self.write(valid_report())
        result = validate_blender_inspection_evidence(
            self.path,
            compatibility_ranges=("5.0.x",),
            expected_source_size_bytes=123,
            expected_source_sha256="b" * 64,
        )
        self.assertIn("source_sha256_mismatch", result.errors)

    def test_rejects_version_outside_declared_range(self):
        self.write(valid_report("5.1.0"))
        result = validate_blender_inspection_evidence(
            self.path, compatibility_ranges=("5.0.x",)
        )
        self.assertFalse(result.eligible)
        self.assertIn("blender_version_outside_declared_ranges", result.errors)

    def test_rejects_missing_compatibility_range(self):
        self.write(valid_report())
        result = validate_blender_inspection_evidence(self.path, compatibility_ranges=())
        self.assertIn("blender_compatibility_not_declared", result.errors)

    def test_rejects_invalid_report_schema(self):
        report = valid_report()
        report["unexpected"] = True
        self.write(report)
        result = validate_blender_inspection_evidence(
            self.path, compatibility_ranges=("5.0.x",)
        )
        self.assertFalse(result.eligible)
        self.assertIn("top_level_fields_invalid", result.errors)

    def test_rejects_duplicate_json_keys(self):
        self.path.write_text('{"report_schema":"a","report_schema":"b"}', encoding="utf-8")
        result = validate_blender_inspection_evidence(
            self.path, compatibility_ranges=("5.0.x",)
        )
        self.assertIn("report_json_invalid", result.errors)

    def test_rejects_symlink_report(self):
        target = Path(self.temp.name) / "target.json"
        target.write_text(json.dumps(valid_report()), encoding="utf-8")
        self.path.symlink_to(target)
        result = validate_blender_inspection_evidence(
            self.path, compatibility_ranges=("5.0.x",)
        )
        self.assertIn("report_file_invalid", result.errors)


if __name__ == "__main__":
    unittest.main()
