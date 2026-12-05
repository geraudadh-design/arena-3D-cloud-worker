"""Tests for legacy, Blender 5, and compressed Blender header validation."""
import tempfile
import unittest
from pathlib import Path

from arena_worker.library_blend_validation import validate_blend_header


class BlenderHeaderV2Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "fixture.blend"

    def validate(self, content, **kwargs):
        self.path.write_bytes(content)
        return validate_blend_header(self.path, **kwargs)

    def test_legacy_64_bit_little_endian_header(self):
        report = self.validate(b"BLENDER-v293", compatibility_ranges=("2.93.x",))
        self.assertEqual(report.result, "passed")
        self.assertEqual(report.blender_version, "2.93.0")
        self.assertEqual(report.pointer_bits, 64)
        self.assertEqual(report.byte_order, "little")
        self.assertEqual(report.format_version, "legacy-12")

    def test_blender_5_64_bit_little_endian_header(self):
        report = self.validate(b"BLENDER17-01v5000", compatibility_ranges=("5.0.x",))
        self.assertEqual(report.result, "passed")
        self.assertEqual(report.blender_version, "5.00.0")
        self.assertEqual(report.pointer_bits, 64)
        self.assertEqual(report.byte_order, "little")
        self.assertEqual(report.format_version, "17")

    def test_blender_5_32_bit_big_endian_header(self):
        report = self.validate(
            b"BLENDER17_01V5012",
            compatibility_ranges=("5.01.2",),
            expected_pointer_bits=32,
        )
        self.assertEqual(report.result, "passed")
        self.assertEqual(report.blender_version, "5.01.2")
        self.assertEqual(report.pointer_bits, 32)
        self.assertEqual(report.byte_order, "big")

    def test_blender_5_header_truncated_to_12_bytes_fails(self):
        report = self.validate(b"BLENDER17-01", compatibility_ranges=("5.0.x",))
        self.assertEqual(report.result, "failed")

    def test_zstandard_compressed_file_is_deferred(self):
        report = self.validate(b"\x28\xb5\x2f\xfd" + b"fixture", compatibility_ranges=("5.0.x",))
        self.assertEqual(report.result, "deferred")
        self.assertTrue(report.inspection_required)
        self.assertFalse(report.eligible)
        self.assertEqual(report.compression, "zstandard")

    def test_gzip_compressed_file_is_deferred(self):
        report = self.validate(b"\x1f\x8b" + b"fixture", compatibility_ranges=("5.0.x",))
        self.assertEqual(report.result, "deferred")
        self.assertEqual(report.compression, "gzip")

    def test_compatibility_mismatch_fails(self):
        report = self.validate(b"BLENDER17-01v5000", compatibility_ranges=("4.5.x",))
        self.assertEqual(report.result, "failed")

    def test_missing_compatibility_range_fails(self):
        report = self.validate(b"BLENDER17-01v5000")
        self.assertEqual(report.result, "failed")


if __name__ == "__main__":
    unittest.main()
