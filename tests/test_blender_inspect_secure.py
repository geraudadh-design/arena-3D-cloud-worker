"""Tests for bounded allowlisted Blender metadata extraction."""
import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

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

    def _parse_with_temporary_paths(self, payload=bytes.fromhex("28b52ffd") + b"12345678"):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        input_path = root / "input.blend"
        output_path = root / "output.json"
        input_path.write_bytes(payload)
        MODULE.INPUT_PATH = input_path
        MODULE.OUTPUT_PATH = output_path
        return input_path, output_path

    def test_main_opens_project_without_running_embedded_scripts(self):
        input_path, output_path = self._parse_with_temporary_paths()
        fake_bpy = types.ModuleType("bpy")
        fake_bpy.app = SimpleNamespace(version_string="5.0.1")
        fake_bpy.data = SimpleNamespace(
            scenes=[], collections=[], materials=[], armatures=[], objects=[],
            images=[], libraries=[],
        )
        calls = {}

        def open_mainfile(**kwargs):
            calls.update(kwargs)
            return {"FINISHED"}

        fake_bpy.ops = SimpleNamespace(
            wm=SimpleNamespace(open_mainfile=open_mainfile)
        )
        with mock.patch.dict(sys.modules, {"bpy": fake_bpy}):
            with mock.patch.object(sys, "argv", ["blender", "--", str(input_path), str(output_path)]):
                result = MODULE.main()

        self.assertEqual(result, 0)
        self.assertEqual(calls["filepath"], str(input_path))
        self.assertIs(calls["load_ui"], False)
        self.assertIs(calls["use_scripts"], False)
        self.assertTrue(output_path.is_file())

    def test_parser_accepts_only_fixed_staged_paths_and_supported_signature(self):
        input_path, output_path = self._parse_with_temporary_paths()
        parsed = MODULE._parse_paths([str(input_path), str(output_path)])
        self.assertEqual(parsed, (input_path, output_path))

    def test_parser_rejects_caller_selected_paths(self):
        input_path, output_path = self._parse_with_temporary_paths()
        with self.assertRaisesRegex(ValueError, "PATHS_NOT_FIXED"):
            MODULE._parse_paths(["/etc/passwd", str(output_path)])

    def test_parser_rejects_unsupported_signature(self):
        input_path, output_path = self._parse_with_temporary_paths(b"NOT_A_BLEND" + b"!")
        with self.assertRaisesRegex(ValueError, "BLEND_SIGNATURE_INVALID"):
            MODULE._parse_paths([str(input_path), str(output_path)])

    def test_parser_rejects_existing_report(self):
        input_path, output_path = self._parse_with_temporary_paths()
        output_path.write_text("keep", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "OUTPUT_INVALID"):
            MODULE._parse_paths([str(input_path), str(output_path)])

    def test_parser_rejects_symlink_input(self):
        input_path, output_path = self._parse_with_temporary_paths()
        link = input_path.parent / "linked.blend"
        link.symlink_to(input_path)
        MODULE.INPUT_PATH = link
        with self.assertRaisesRegex(ValueError, "SYMLINK"):
            MODULE._parse_paths([str(link), str(output_path)])

    def test_main_rejects_extra_arguments_after_separator(self):
        input_path, output_path = self._parse_with_temporary_paths()
        with mock.patch.object(
            sys, "argv", ["blender", "--", str(input_path), str(output_path), "--unexpected"]
        ):
            self.assertEqual(MODULE.main(), 17)
        self.assertFalse(output_path.exists())

    def test_main_rejects_missing_argument_separator(self):
        input_path, output_path = self._parse_with_temporary_paths()
        with mock.patch.object(sys, "argv", ["blender", str(input_path), str(output_path)]):
            self.assertEqual(MODULE.main(), 17)
        self.assertFalse(output_path.exists())

    def test_parser_rejects_oversized_input(self):
        input_path, output_path = self._parse_with_temporary_paths()
        with input_path.open("wb") as stream:
            stream.truncate(MODULE.MAX_INPUT_BYTES + 1)
        with self.assertRaisesRegex(ValueError, "INPUT_TOO_LARGE"):
            MODULE._parse_paths([str(input_path), str(output_path)])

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
