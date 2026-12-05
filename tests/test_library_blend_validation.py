"""Tests for read-only Blender .blend header validation."""
import tempfile
import unittest
from pathlib import Path

from arena_worker.library_blend_validation import validate_blend_header


class BlendValidationTests(unittest.TestCase):
    def _file(self, header):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / "synthetic.blend"
        path.write_bytes(header)
        return path

    def test_accepts_valid_64_bit_little_endian_header_and_range(self):
        path = self._file(b"BLENDER-v400" + b"synthetic body")
        report = validate_blend_header(
            path, compatibility_ranges=["4.0.x"], expected_pointer_bits=64
        )
        self.assertEqual(report.result, "passed")
        self.assertEqual(report.blender_version, "4.0.0")
        self.assertEqual(report.pointer_bits, 64)
        self.assertEqual(report.byte_order, "little")

    def test_accepts_blender_5_header_layout(self):
        path = self._file(b"BLENDER05-00v5000" + b"synthetic body")
        report = validate_blend_header(path, compatibility_ranges=["5.0.x"])
        self.assertEqual(report.result, "passed")
        self.assertEqual(report.blender_version, "5.00.0")
        self.assertEqual(report.pointer_bits, 64)
        self.assertEqual(report.byte_order, "little")
        self.assertEqual(report.format_version, "05")

    def test_rejects_truncated_blender_5_header(self):
        path = self._file(b"BLENDER05-00v500")
        report = validate_blend_header(path, compatibility_ranges=["5.0.x"])
        self.assertEqual(report.result, "failed")

    def test_accepts_32_bit_big_endian_header(self):
        path = self._file(b"BLENDER_V293" + b"body")
        report = validate_blend_header(path, compatibility_ranges=["2.93.x"])
        self.assertEqual(report.result, "passed")
        self.assertEqual(report.pointer_bits, 32)
        self.assertEqual(report.byte_order, "big")

    def test_defers_zstandard_compressed_file_to_isolated_inspection(self):
        path = self._file(b"\x28\xb5\x2f\xfd" + b"compressed payload")
        report = validate_blend_header(path, compatibility_ranges=["5.0.x"])
        self.assertEqual(report.result, "deferred")
        self.assertFalse(report.eligible)
        self.assertTrue(report.inspection_required)
        self.assertEqual(report.compression, "zstandard")
        self.assertIsNone(report.blender_version)
        self.assertTrue(report.as_dict()["inspection_required"])

    def test_defers_legacy_gzip_compressed_file_to_isolated_inspection(self):
        path = self._file(b"\x1f\x8b" + b"compressed payload")
        report = validate_blend_header(path, compatibility_ranges=["4.0.x"])
        self.assertEqual(report.result, "deferred")
        self.assertEqual(report.compression, "gzip")
        self.assertFalse(report.eligible)

    def test_rejects_invalid_magic(self):
        path = self._file(b"NOTBLND-v400")
        report = validate_blend_header(path, compatibility_ranges=["4.0.x"])
        self.assertEqual(report.result, "failed")

    def test_rejects_truncated_header(self):
        path = self._file(b"BLENDER")
        report = validate_blend_header(path, compatibility_ranges=["4.0.x"])
        self.assertEqual(report.result, "failed")

    def test_rejects_unsupported_blender_version(self):
        path = self._file(b"BLENDER-v400")
        report = validate_blend_header(path, compatibility_ranges=["4.2.x"])
        self.assertEqual(report.result, "failed")

    def test_rejects_pointer_size_mismatch(self):
        path = self._file(b"BLENDER-v400")
        report = validate_blend_header(
            path, compatibility_ranges=["4.0.x"], expected_pointer_bits=32
        )
        self.assertEqual(report.result, "failed")

    def test_rejects_missing_compatibility_declaration(self):
        path = self._file(b"BLENDER-v400")
        report = validate_blend_header(path)
        self.assertEqual(report.result, "failed")


if __name__ == "__main__":
    unittest.main()
