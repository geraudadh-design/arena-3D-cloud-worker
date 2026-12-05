"""Tests for the read-only ARENA CORE manifest loader."""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from arena_worker.library_manifest import (
    ManifestValidationError,
    load_manifest,
    validate_manifest,
)


ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "schemas/library-entry-v1.schema.json").read_text(encoding="utf-8"))
EXAMPLE = json.loads((ROOT / "examples/library-entry-example.json").read_text(encoding="utf-8"))


class LibraryManifestTests(unittest.TestCase):
    def test_accepts_core_example(self):
        result = validate_manifest(copy.deepcopy(EXAMPLE), SCHEMA)
        self.assertEqual(result["id"], "MAT-000042")
        self.assertEqual(result["storage"]["locator"], "PRIVATE_LOCATOR_PLACEHOLDER")

    def test_rejects_missing_required_field(self):
        manifest = copy.deepcopy(EXAMPLE)
        del manifest["licensing"]
        with self.assertRaisesRegex(ManifestValidationError, "missing required field"):
            validate_manifest(manifest, SCHEMA)

    def test_rejects_domain_identifier_prefix_mismatch(self):
        manifest = copy.deepcopy(EXAMPLE)
        manifest["id"] = "AST-000042"
        with self.assertRaisesRegex(ManifestValidationError, "prefix does not match domain"):
            validate_manifest(manifest, SCHEMA)

    def test_rejects_invalid_hash_and_semver(self):
        for path, value in (
            (("asset", "sha256"), "not-a-hash"),
            (("version",), "1.0"),
        ):
            manifest = copy.deepcopy(EXAMPLE)
            target = manifest
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = value
            with self.subTest(path=path):
                with self.assertRaises(ManifestValidationError):
                    validate_manifest(manifest, SCHEMA)

    def test_rejects_unexpected_fields(self):
        manifest = copy.deepcopy(EXAMPLE)
        manifest["private_token"] = "must-not-be-here"
        with self.assertRaisesRegex(ManifestValidationError, "unexpected fields"):
            validate_manifest(manifest, SCHEMA)

    def test_rejects_duplicate_tags_and_invalid_dependency(self):
        manifest = copy.deepcopy(EXAMPLE)
        manifest["tags"] = ["material", "material"]
        with self.assertRaisesRegex(ManifestValidationError, "duplicate array items"):
            validate_manifest(manifest, SCHEMA)
        manifest = copy.deepcopy(EXAMPLE)
        manifest["dependencies"] = [{
            "resource_id": "BAD-000001",
            "version_constraint": ">=1.0.0",
            "required": True,
        }]
        with self.assertRaises(ManifestValidationError):
            validate_manifest(manifest, SCHEMA)

    def test_loads_from_disk_without_touching_asset_locator(self):
        with tempfile.TemporaryDirectory() as directory:
            manifest_path = Path(directory) / "entry.json"
            schema_path = Path(directory) / "schema.json"
            manifest_path.write_text(json.dumps(EXAMPLE), encoding="utf-8")
            schema_path.write_text(json.dumps(SCHEMA), encoding="utf-8")
            loaded = load_manifest(manifest_path, schema_path)
        self.assertEqual(loaded["id"], EXAMPLE["id"])

    def test_rejects_malformed_json(self):
        with tempfile.TemporaryDirectory() as directory:
            manifest_path = Path(directory) / "bad.json"
            schema_path = Path(directory) / "schema.json"
            manifest_path.write_text("{broken", encoding="utf-8")
            schema_path.write_text(json.dumps(SCHEMA), encoding="utf-8")
            with self.assertRaises(ManifestValidationError):
                load_manifest(manifest_path, schema_path)


if __name__ == "__main__":
    unittest.main()
