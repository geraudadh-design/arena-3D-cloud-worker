"""Tests for the manifest-backed read-only ARENA catalogue."""

import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from arena_worker.library_catalog import LibraryCatalog
from arena_worker.library_manifest import ManifestValidationError
from arena_worker.library_registry import LibraryRegistry


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "schemas/library-entry-v1.schema.json"
EXAMPLE = json.loads((ROOT / "examples/library-entry-example.json").read_text(encoding="utf-8"))


class LibraryCatalogTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.directory = Path(self.temp_dir.name)
        self.registry = LibraryRegistry(self.directory / "registry.sqlite")
        self.manifest = copy.deepcopy(EXAMPLE)
        identity = self.registry.allocate("material", self.manifest["name"])
        self.manifest["id"] = identity.resource_id
        self._write("entry-one.json", self.manifest)
        self.catalog = LibraryCatalog(self.directory, SCHEMA_PATH, self.registry)

    def _write(self, filename, manifest):
        (self.directory / filename).write_text(
            json.dumps(manifest), encoding="utf-8"
        )

    def test_search_returns_validated_manifest_metadata(self):
        results = self.catalog.search(query="neutral")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].resource_id, self.manifest["id"])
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
        self.assertEqual([entry.resource_id for entry in results], [self.manifest["id"]])
        self.assertEqual(self.catalog.search(domain="scene"), ())

    def test_search_can_filter_dependency_references(self):
        dependent = copy.deepcopy(EXAMPLE)
        dependent["domain"] = "asset"
        dependent["name"] = "Studio prop"
        dependent["id"] = self.registry.allocate("asset", dependent["name"]).resource_id
        dependent["dependencies"] = [{
            "resource_id": self.manifest["id"],
            "version_constraint": ">=1.0.0",
            "required": True,
        }]
        self._write("entry-two.json", dependent)
        results = self.catalog.search(dependency_id=self.manifest["id"])
        self.assertEqual([entry.resource_id for entry in results], [dependent["id"]])

    def test_search_matches_id_name_tags_and_format(self):
        for query in (self.manifest["id"], "Neutral", "example", "blend"):
            with self.subTest(query=query):
                self.assertEqual(len(self.catalog.search(query=query)), 1)

    def test_catalogue_is_sorted_and_limit_is_bounded(self):
        second = copy.deepcopy(self.manifest)
        second["id"] = self.registry.allocate("material", "Second surface").resource_id
        second["name"] = "Second surface"
        self._write("entry-two.json", second)
        results = self.catalog.search(limit=1)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].resource_id, self.manifest["id"])
        with self.assertRaises(ManifestValidationError):
            self.catalog.search(limit=0)

    def test_duplicate_ids_fail_closed(self):
        duplicate = copy.deepcopy(self.manifest)
        self._write("duplicate.json", duplicate)
        with self.assertRaisesRegex(ManifestValidationError, "Duplicate resource ID"):
            self.catalog.search()

    def test_invalid_manifest_fails_closed(self):
        invalid = copy.deepcopy(EXAMPLE)
        invalid["asset"]["sha256"] = "bad"
        self._write("invalid.json", invalid)
        with self.assertRaises(ManifestValidationError):
            self.catalog.search()

    def test_missing_manifest_directory_is_rejected_at_catalogue_startup(self):
        with self.assertRaises(ManifestValidationError):
            LibraryCatalog(self.directory / "missing", SCHEMA_PATH, self.registry)

    def test_pending_transition_is_recovered_before_catalogue_read(self):
        old_bytes = (self.directory / "entry-one.json").read_bytes()
        updated = copy.deepcopy(self.manifest)
        updated["status"] = "validated"
        new_text = json.dumps(updated, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
        new_bytes = new_text.encode("utf-8")
        with self.registry._connect() as connection:
            connection.execute(
                "INSERT INTO library_lifecycle_journal "
                "(operation_id, resource_id, manifest_path, old_sha256, new_sha256, "
                "new_manifest_json, state, created_at, updated_at, error) "
                "VALUES (?, ?, ?, ?, ?, ?, 'pending', '2026-12-05T00:00:00+00:00', "
                "'2026-12-05T00:00:00+00:00', NULL)",
                ("test-pending", self.manifest["id"],
                 str((self.directory / "entry-one.json").resolve()),
                 hashlib.sha256(old_bytes).hexdigest(),
                 hashlib.sha256(new_bytes).hexdigest(), new_text),
            )
        # Constructing the catalogue is the startup boundary and must recover
        # the pending transition before the object becomes available.
        startup_catalogue = LibraryCatalog(self.directory, SCHEMA_PATH, self.registry)
        results = startup_catalogue.search(status="validated")
        self.assertEqual([entry.resource_id for entry in results], [self.manifest["id"]])
        self.assertEqual(self.registry.get(self.manifest["id"]).status, "validated")
        with self.registry._connect() as connection:
            row = connection.execute(
                "SELECT state FROM library_lifecycle_journal WHERE operation_id = 'test-pending'"
            ).fetchone()
        self.assertEqual(row["state"], "completed")

    def test_recovery_blocks_manifest_path_outside_catalogue_directory(self):
        with tempfile.TemporaryDirectory() as outside:
            outside_path = Path(outside) / "external-manifest.json"
            outside_path.write_text(json.dumps(self.manifest), encoding="utf-8")
            old_bytes = outside_path.read_bytes()
            updated = copy.deepcopy(self.manifest)
            updated["status"] = "validated"
            new_text = json.dumps(updated, ensure_ascii=False, sort_keys=True, indent=2) + "\\n"
            new_bytes = new_text.encode("utf-8")
            with self.registry._connect() as connection:
                connection.execute(
                    "INSERT INTO library_lifecycle_journal "
                    "(operation_id, resource_id, manifest_path, old_sha256, new_sha256, "
                    "new_manifest_json, state, created_at, updated_at, error) "
                    "VALUES (?, ?, ?, ?, ?, ?, 'pending', '2026-12-05T00:00:00+00:00', "
                    "'2026-12-05T00:00:00+00:00', NULL)",
                    ("test-outside-path", self.manifest["id"], str(outside_path.resolve()),
                     hashlib.sha256(old_bytes).hexdigest(),
                     hashlib.sha256(new_bytes).hexdigest(), new_text),
                )

            with self.assertRaisesRegex(ManifestValidationError, "blocked by an unresolved lifecycle"):
                LibraryCatalog(self.directory, SCHEMA_PATH, self.registry)

            self.assertEqual(outside_path.read_bytes(), old_bytes)
            self.assertEqual(self.registry.get(self.manifest["id"]).status, "draft")
            with self.registry._connect() as connection:
                row = connection.execute(
                    "SELECT state FROM library_lifecycle_journal WHERE operation_id = 'test-outside-path'"
                ).fetchone()
            self.assertEqual(row["state"], "blocked")

    def test_blocked_journal_fails_catalogue_closed(self):
        with self.registry._connect() as connection:
            connection.execute(
                "INSERT INTO library_lifecycle_journal "
                "(operation_id, resource_id, manifest_path, old_sha256, new_sha256, "
                "new_manifest_json, state, created_at, updated_at, error) "
                "VALUES (?, ?, ?, ?, ?, ?, 'blocked', '2026-12-05T00:00:00+00:00', "
                "'2026-12-05T00:00:00+00:00', 'external manifest change')",
                ("test-blocked", self.manifest["id"], "unused", "0" * 64, "1" * 64, "{}"),
            )
        with self.assertRaisesRegex(ManifestValidationError, "blocked by an unresolved lifecycle"):
            self.catalog.search()

    def test_manifest_registry_status_mismatch_fails_closed(self):
        changed = copy.deepcopy(self.manifest)
        changed["status"] = "validated"
        self._write("entry-one.json", changed)
        with self.assertRaisesRegex(ManifestValidationError, "disagree"):
            self.catalog.search()


if __name__ == "__main__":
    unittest.main()
