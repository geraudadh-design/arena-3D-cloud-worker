"""Tests for bounded allowlisted Blender metadata extraction."""
import importlib.util
import unittest
from pathlib import Path
from types import SimpleNamespace

SCRIPT = Path(__file__).resolve().parents[1] / "src" / "arena_worker" / "blender_inspect_secure.py"
SPEC = importlib.util.spec_from_file_location("arena_blender_inspect_secure", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def item(name, **attrs):
    return SimpleNamespace(name=name, **attrs)


class BlenderInspectorSecureTests(unittest.TestCase):
    def test_report_contains_only_allowlisted_metadata(self):
        fake = SimpleNamespace(
            app=SimpleNamespace(version_string="5.0.1"),
            data=SimpleNamespace(
                scenes=[item("Main")],
                collections=[item("Set")],
                materials=[item("Mat")],
                armatures=[item("Human", bones=[1, 2, 3])],
                objects=[item("Camera", type="CAMERA"), item("Hero", type="MESH")],
                images=[object()],
                libraries=[object()],
            ),
        )
        report = MODULE.build_allowlisted_report(fake, source_size_bytes=123, source_sha256="a" * 64)
        self.assertEqual(report["source"], {"size_bytes": 123, "sha256": "a" * 64})
        self.assertEqual(report["counts"]["objects"], 2)
        self.assertEqual(report["object_type_counts"], {"CAMERA": 1, "MESH": 1})
        self.assertEqual(report["armatures"], [{"name": "Human", "bone_count": 3}])
        self.assertNotIn("filepath", report)
        self.assertNotIn("custom_properties", report)

    def test_collection_iteration_is_bounded(self):
        many = [item(f"Obj-{n:05d}", type="MESH") for n in range(MODULE.MAX_ITEMS_PER_GROUP + 1)]
        fake = SimpleNamespace(
            app=SimpleNamespace(version_string="5.0.1"),
            data=SimpleNamespace(
                scenes=many, collections=[], materials=[], armatures=[],
                objects=many, images=[], libraries=[],
            ),
        )
        report = MODULE.build_allowlisted_report(fake, source_size_bytes=123, source_sha256="a" * 64)
        self.assertEqual(len(report["scene_names"]), MODULE.MAX_ITEMS_PER_GROUP)
        self.assertEqual(len(report["object_names"]), MODULE.MAX_ITEMS_PER_GROUP)
        self.assertTrue(report["truncated"]["scenes"])
        self.assertTrue(report["truncated"]["objects"])
        self.assertEqual(report["counts"]["objects"], MODULE.MAX_ITEMS_PER_GROUP + 1)


if __name__ == "__main__":
    unittest.main()
