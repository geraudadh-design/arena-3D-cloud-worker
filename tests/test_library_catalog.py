"""Tests for the manifest-backed read-only ARENA catalogue."""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from arena_worker.library_catalog import LibraryCatalog
from arena_worker.library_manifest import ManifestValidationError


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "schemas/library-entry-v1.schema.json"
EXAMPLE = json.loads((ROOT / "examples/library-entry-example.json").read_text(encoding="utf-8"))


class LibraryCatalogTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.directory = Path(self.temp_dir.name)
        self._write("entry-one.json", EXAMPLE)
        self.catalog = LibraryCatalog(self.directory, SCHEMA_PATH)

    def _write(self, filename, manifest):
        (self.directory / filename).write_text(
            json.dumps(manifest), encoding="utf-8"
        )

    def test_search_returns_validated_manifest_metadata(self):
        results = self.catalog.search(query="neutral")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].resource_id, "MAT-000042")
        self.assertEqual(results[0].format, "blend")
        self.assertIn("material", results[0].tags)
        self.assertEqual(results[0].compatibility, (("Blender", "4.2.x"),))

    def test_filters_by_domain_status_format_tag_and_application(self):
        results = self.catalog.search(
            domain="material",
            status="draft",
            asset_format="BLEND",
            tag="STUDIO",
            application="blender",
        )
        self.assertEqual([entry.resource_id for entry in results], ["MAT-000042"])
        self.assertEqual(self.catalog.search(domain="scene"), ())

    def test_search_can_filter_dependency_references(self):
        dependent = copy.deepcopy(EXAMPLE)
        dependent["id"] = "AST-000001"
        dependent["domain"] = "asset"
        dependent["name"] = "Studio prop"
        dependent["dependencies"] = [{
            "resource_id": "MAT-000042",
            "version_constraint": ">=1.0.0",
            "required": True,
        }]
        self._write("entry-two.json", dependent)
        results = self.catalog.search(dependency_id="MAT-000042")
        self.assertEqual([entry.resource_id for entry in results], ["AST-000001"])

    def test_search_matches_id_name_tags_and_format(self):
        for query in ("MAT-000042", "Neutral", "example", "blend"):
            with self.subTest(query=query):
                self.assertEqual(len(self.catalog.search(query=query)), 1)

    def test_catalogue_is_sorted_and_limit_is_bounded(self):
        second = copy.deepcopy(EXAMPLE)
        second["id"] = "MAT-000043"
        second["name"] = "Second surface"
        self._write("entry-two.json", second)
        results = self.catalog.search(limit=1)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].resource_id, "MAT-000042")
        with self.assertRaises(ManifestValidationError):
            self.catalog.search(limit=0)

    def test_duplicate_ids_fail_closed(self):
        duplicate = copy.deepcopy(EXAMPLE)
        duplicate["name"] = "Duplicate identity"
        self._write("duplicate.json", duplicate)
        with self.assertRaisesRegex(ManifestValidationError, "Duplicate resource ID"):
            self.catalog.search()

    def test_invalid_manifest_fails_closed(self):
        invalid = copy.deepcopy(EXAMPLE)
        invalid["asset"]["sha256"] = "bad"
        self._write("invalid.json", invalid)
        with self.assertRaises(ManifestValidationError):
            self.catalog.search()

    def test_missing_manifest_directory_is_rejected(self):
        missing = LibraryCatalog(self.directory / "missing", SCHEMA_PATH)
        with self.assertRaises(ManifestValidationError):
            missing.search()


if __name__ == "__main__":
    unittest.main()
