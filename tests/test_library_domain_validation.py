"""Tests for conservative ARENA domain declaration policies."""
import copy
import json
import unittest
from pathlib import Path

from arena_worker.library_domain_validation import validate_domain_declaration


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = json.loads((ROOT / "examples/library-entry-example.json").read_text(encoding="utf-8"))


class LibraryDomainValidationTests(unittest.TestCase):
    def test_material_blend_requires_blender_compatibility(self):
        manifest = copy.deepcopy(EXAMPLE)
        report = validate_domain_declaration(manifest)
        self.assertEqual(report.result, "passed")
        self.assertTrue(report.eligible)
        self.assertEqual(report.as_dict()["scope"], "declaration_only")

    def test_rejects_material_declared_as_png(self):
        manifest = copy.deepcopy(EXAMPLE)
        manifest["asset"]["format"] = "png"
        report = validate_domain_declaration(manifest)
        self.assertEqual(report.result, "failed")

    def test_rejects_rig_without_blender_compatibility(self):
        manifest = copy.deepcopy(EXAMPLE)
        manifest["domain"] = "rig"
        manifest["id"] = "RIG-000042"
        manifest["compatibility"] = []
        report = validate_domain_declaration(manifest)
        self.assertEqual(report.result, "failed")

    def test_scene_accepts_blend_with_blender_compatibility(self):
        manifest = copy.deepcopy(EXAMPLE)
        manifest["domain"] = "scene"
        manifest["id"] = "SCN-000042"
        report = validate_domain_declaration(manifest)
        self.assertEqual(report.result, "passed")

    def test_template_rejects_non_blend(self):
        manifest = copy.deepcopy(EXAMPLE)
        manifest["domain"] = "template"
        manifest["id"] = "TPL-000042"
        manifest["asset"]["format"] = "json"
        report = validate_domain_declaration(manifest)
        self.assertEqual(report.result, "failed")

    def test_preset_accepts_json_without_blender(self):
        manifest = copy.deepcopy(EXAMPLE)
        manifest["domain"] = "preset"
        manifest["id"] = "PRE-000042"
        manifest["asset"]["format"] = "json"
        manifest["compatibility"] = []
        report = validate_domain_declaration(manifest)
        self.assertEqual(report.result, "passed")

    def test_unprofiled_domain_remains_core_governed(self):
        manifest = copy.deepcopy(EXAMPLE)
        manifest["domain"] = "asset"
        manifest["id"] = "AST-000042"
        manifest["asset"]["format"] = "whatever"
        report = validate_domain_declaration(manifest)
        self.assertEqual(report.result, "passed")


if __name__ == "__main__":
    unittest.main()
