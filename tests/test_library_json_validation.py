"""Tests for strict read-only ARENA JSON preset validation."""
import tempfile
import unittest
from pathlib import Path

from arena_worker.library_json_validation import (
    MAX_PRESET_JSON_BYTES,
    validate_json_preset,
)


class JsonPresetValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "preset.json"

    def test_accepts_valid_utf8_json_object(self):
        self.path.write_text('{"render": {"samples": 64}, "engine": "BLENDER_EEVEE_NEXT"}', encoding="utf-8")
        report = validate_json_preset(self.path)
        self.assertEqual(report.result, "passed")
        self.assertTrue(report.eligible)

    def test_rejects_invalid_json(self):
        self.path.write_text('{"render": ', encoding="utf-8")
        self.assertEqual(validate_json_preset(self.path).result, "failed")

    def test_rejects_duplicate_keys(self):
        self.path.write_text('{"render": 32, "render": 64}', encoding="utf-8")
        self.assertEqual(validate_json_preset(self.path).result, "failed")

    def test_rejects_non_standard_numeric_constants(self):
        self.path.write_text('{"exposure": NaN}', encoding="utf-8")
        self.assertEqual(validate_json_preset(self.path).result, "failed")

    def test_rejects_non_object_root(self):
        self.path.write_text('[1, 2, 3]', encoding="utf-8")
        self.assertEqual(validate_json_preset(self.path).result, "failed")

    def test_rejects_invalid_utf8(self):
        self.path.write_bytes(b'{"name":"\xff"}')
        self.assertEqual(validate_json_preset(self.path).result, "failed")

    def test_rejects_oversized_file(self):
        self.path.write_bytes(b" " * (MAX_PRESET_JSON_BYTES + 1))
        report = validate_json_preset(self.path)
        self.assertEqual(report.result, "failed")
        self.assertEqual(report.byte_size, MAX_PRESET_JSON_BYTES + 1)

    def test_rejects_missing_file(self):
        self.assertEqual(validate_json_preset(self.path).result, "failed")


if __name__ == "__main__":
    unittest.main()
