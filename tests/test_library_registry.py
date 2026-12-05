"""Tests for the persistent ARENA library ID registry."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from arena_worker.library_registry import (
    DOMAIN_PREFIXES,
    LibraryRegistry,
    RegistryValidationError,
)


class LibraryRegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.database = Path(self.temp_dir.name) / "registry.sqlite3"
        self.registry = LibraryRegistry(self.database)

    def test_allocates_domain_specific_ids(self):
        for domain, prefix in DOMAIN_PREFIXES.items():
            identity = self.registry.allocate(domain, f"Example {domain}")
            self.assertEqual(identity.resource_id, f"{prefix}-000001")
            self.assertEqual(identity.domain, domain)
            self.assertEqual(identity.status, "draft")

    def test_sequences_are_independent_by_domain(self):
        first = self.registry.allocate("material", "Material one")
        second = self.registry.allocate("material", "Material two")
        scene = self.registry.allocate("scene", "Scene one")
        self.assertEqual(first.resource_id, "MAT-000001")
        self.assertEqual(second.resource_id, "MAT-000002")
        self.assertEqual(scene.resource_id, "SCN-000001")

    def test_ids_persist_after_reopening_registry(self):
        first = self.registry.allocate("rig", "Main character rig")
        reopened = LibraryRegistry(self.database)
        second = reopened.allocate("rig", "Secondary character rig")
        self.assertEqual(first.resource_id, "RIG-000001")
        self.assertEqual(second.resource_id, "RIG-000002")
        self.assertEqual(reopened.get(first.resource_id).name, "Main character rig")

    def test_concurrent_allocations_do_not_duplicate_ids(self):
        def allocate(index):
            return self.registry.allocate("asset", f"Concurrent asset {index}").resource_id

        with ThreadPoolExecutor(max_workers=8) as executor:
            identifiers = list(executor.map(allocate, range(24)))

        self.assertEqual(len(identifiers), len(set(identifiers)))
        self.assertEqual(set(identifiers), {
            f"AST-{sequence:06d}" for sequence in range(1, 25)
        })

    def test_list_ids_can_be_filtered_by_domain(self):
        self.registry.allocate("material", "Metal")
        self.registry.allocate("scene", "Studio")
        self.registry.allocate("material", "Wood")
        self.assertEqual(
            self.registry.list_ids("material"),
            ("MAT-000001", "MAT-000002"),
        )
        self.assertEqual(len(self.registry.list_ids()), 3)

    def test_rejects_unknown_domain_and_invalid_name(self):
        with self.assertRaises(RegistryValidationError):
            self.registry.allocate("unknown", "Something")
        with self.assertRaises(RegistryValidationError):
            self.registry.allocate("asset", "   ")

    def test_rejects_malformed_lookup_id(self):
        with self.assertRaises(RegistryValidationError):
            self.registry.get("MAT-not-an-id")


    def test_catalogue_search_matches_name_case_insensitively_and_exact_id(self):
        material = self.registry.allocate("material", "Brushed Copper")
        self.registry.allocate("scene", "Copper workshop")
        self.assertEqual(
            [item.resource_id for item in self.registry.search(query="cOpPeR")],
            [material.resource_id, "SCN-000001"],
        )
        self.assertEqual(
            [item.resource_id for item in self.registry.search(query="MAT-000001")],
            [material.resource_id],
        )

    def test_catalogue_search_combines_domain_and_status_filters(self):
        self.registry.allocate("material", "Steel")
        self.registry.allocate("scene", "Steel studio")
        results = self.registry.search(query="steel", domain="material", status="draft")
        self.assertEqual([item.resource_id for item in results], ["MAT-000001"])

    def test_catalogue_search_escapes_sql_wildcards(self):
        self.registry.allocate("asset", "100% Cotton")
        self.registry.allocate("asset", "100X Cotton")
        results = self.registry.search(query="100%")
        self.assertEqual([item.name for item in results], ["100% Cotton"])

    def test_catalogue_search_respects_limit_and_empty_results(self):
        for index in range(4):
            self.registry.allocate("image", f"Logo {index}")
        self.assertEqual(len(self.registry.search(query="logo", limit=2)), 2)
        self.assertEqual(self.registry.search(query="not present"), ())

    def test_catalogue_search_rejects_invalid_filters_and_limits(self):
        for kwargs in (
            {"domain": "unknown"},
            {"status": "published"},
            {"limit": 0},
            {"limit": 501},
            {"limit": True},
            {"query": "x" * 161},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(RegistryValidationError):
                    self.registry.search(**kwargs)

    def test_identity_delete_is_blocked_by_database(self):
        identity = self.registry.allocate("image", "Logo")
        with self.registry._connect() as connection:
            with self.assertRaisesRegex(Exception, "identities are permanent"):
                connection.execute(
                    "DELETE FROM library_resources WHERE resource_id = ?",
                    (identity.resource_id,),
                )
        self.assertIsNotNone(self.registry.get(identity.resource_id))


if __name__ == "__main__":
    unittest.main()
