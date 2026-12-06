"""Adversarial tests for strict CORE manifest loading."""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from arena_worker.library_manifest import (
    MAX_MANIFEST_BYTES,
    ManifestValidationError,
    load_manifest,
    validate_manifest,
)

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "schemas/library-entry-v1.schema.json").read_text(encoding="utf-8"))
EXAMPLE = json.loads((ROOT / "examples/library-entry-example.json").read_text(encoding="utf-8"))


class StrictManifestLoadingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.manifest_path = self.root / "manifest.json"
        self.schema_path = self.root / "schema.json"
        self.schema_path.write_text(json.dumps(SCHEMA), encoding="utf-8")

    def test_rejects_duplicate_json_object_keys(self):
        self.manifest_path.write_text(
            '{"schema_version":"1.0.0","schema_version":"1.0.0"}',
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ManifestValidationError, "duplicate JSON object key"):
            load_manifest(self.manifest_path, self.schema_path)

    def test_rejects_non_standard_json_constants(self):
        self.manifest_path.write_text('{"value":NaN}', encoding="utf-8")
        with self.assertRaisesRegex(ManifestValidationError, "Non-standard JSON constant"):
            load_manifest(self.manifest_path, self.schema_path)

    def test_rejects_naive_datetime_without_timezone(self):
        manifest = copy.deepcopy(EXAMPLE)
        manifest["created_at"] = "2026-12-05T12:00:00"
        with self.assertRaisesRegex(ManifestValidationError, "invalid date-time"):
            validate_manifest(manifest, SCHEMA)

    def test_rejects_date_only_value_for_date_time(self):
        manifest = copy.deepcopy(EXAMPLE)
        manifest["updated_at"] = "2026-12-05"
        with self.assertRaisesRegex(ManifestValidationError, "invalid date-time"):
            validate_manifest(manifest, SCHEMA)

    def test_rejects_oversized_manifest_before_json_parsing(self):
        self.manifest_path.write_bytes(b" " * (MAX_MANIFEST_BYTES + 1))
        with self.assertRaisesRegex(ManifestValidationError, "size limit exceeded"):
            load_manifest(self.manifest_path, self.schema_path)

    def test_rejects_manifest_symlink(self):
        target = self.root / "target.json"
        target.write_text(json.dumps(EXAMPLE), encoding="utf-8")
        self.manifest_path.symlink_to(target)
        with self.assertRaisesRegex(ManifestValidationError, "not a symlink"):
            load_manifest(self.manifest_path, self.schema_path)

    def test_rejects_non_object_json_root(self):
        self.manifest_path.write_text("[]", encoding="utf-8")
        with self.assertRaisesRegex(ManifestValidationError, "root must be an object"):
            load_manifest(self.manifest_path, self.schema_path)

    def test_loads_valid_manifest_and_preserves_opaque_locator(self):
        self.manifest_path.write_text(json.dumps(EXAMPLE), encoding="utf-8")
        loaded = load_manifest(self.manifest_path, self.schema_path)
        self.assertEqual(loaded["id"], EXAMPLE["id"])
        self.assertEqual(loaded["storage"]["locator"], "PRIVATE_LOCATOR_PLACEHOLDER")


if __name__ == "__main__":
    unittest.main()
