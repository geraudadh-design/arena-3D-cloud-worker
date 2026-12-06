"""Tests for the TEST-only immutable ARENA library importer."""
import hashlib
import json
import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from arena_worker.library_import import (
    ImportConfigurationError,
    ImportConflictError,
    ImportLimitError,
    ImportSourceError,
    LibraryImportError,
    LibraryImporter,
)
from arena_worker.library_registry import LibraryRegistry
from arena_worker.library_catalog import LibraryCatalog


ROOT = Path(__file__).resolve().parents[1]
SCHEMA = ROOT / "schemas" / "library-entry-v1.schema.json"


class LibraryImporterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.artifacts = self.root / "artifacts"
        self.manifests = self.root / "manifests"
        self.artifacts.mkdir()
        self.manifests.mkdir()
        self.registry = LibraryRegistry(self.root / "registry.sqlite3")
        self.importer = LibraryImporter(
            environment="test",
            artifact_root=self.artifacts,
            manifest_root=self.manifests,
            schema_path=SCHEMA,
            registry=self.registry,
            max_size_bytes=1024,
            chunk_size=7,
        )
        self.source = self.root / "sample.blend"
        self.source.write_bytes(b"ARENA-test-content")

    def import_sample(self, **kwargs):
        domain = kwargs.pop("domain", "material")
        name = kwargs.pop("name", "Sample material")
        return self.importer.import_file(
            self.source, domain=domain, name=name, **kwargs,
        )

    def test_import_creates_immutable_blob_and_draft_manifest(self):
        receipt = self.import_sample(
            source_type="unknown",
            rights_status="unknown",
            tags=["test", "material"],
        )
        digest = hashlib.sha256(self.source.read_bytes()).hexdigest()
        locator = f"sha256/{digest[:2]}/{digest}.blend"
        blob = self.artifacts / locator
        manifest_path = self.manifests / receipt.manifest_name

        self.assertEqual(receipt.resource_id, "MAT-000001")
        self.assertEqual(receipt.status, "draft")
        self.assertEqual(receipt.sha256, digest)
        self.assertEqual(receipt.size_bytes, len(self.source.read_bytes()))
        self.assertTrue(blob.is_file())
        self.assertEqual(blob.read_bytes(), self.source.read_bytes())
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["id"], receipt.resource_id)
        self.assertEqual(manifest["status"], "draft")
        self.assertEqual(manifest["storage"]["provider"], "local_artifact_store")
        self.assertEqual(manifest["storage"]["locator"], locator)
        self.assertEqual(manifest["licensing"]["rights_status"], "unknown")
        self.assertNotIn("validation", manifest)
        self.assertEqual(self.registry.get(receipt.resource_id).status, "draft")
        self.assertEqual(manifest_path.stat().st_mode & 0o777, 0o600)

    def test_imported_draft_is_visible_in_metadata_catalogue_only(self):
        receipt = self.import_sample(tags=["draft-import"])
        catalogue = LibraryCatalog(self.manifests, SCHEMA, self.registry)
        results = catalogue.search(query="Sample material", status="draft")
        self.assertEqual([item.resource_id for item in results], [receipt.resource_id])
        self.assertEqual(results[0].status, "draft")
        self.assertEqual(results[0].format, "blend")

    def test_import_uses_content_address_and_does_not_overwrite_existing_blob(self):
        first = self.import_sample()
        blob = self.artifacts / "sha256" / first.sha256[:2] / f"{first.sha256}.blend"
        before = blob.read_bytes()
        second = self.import_sample(name="Second resource")
        self.assertNotEqual(first.resource_id, second.resource_id)
        self.assertEqual(blob.read_bytes(), before)
        self.assertEqual(len(list(self.manifests.glob("*.json"))), 2)

    def test_rejects_production_or_missing_environment(self):
        for value in ("production", "", None):
            with self.subTest(environment=value):
                with self.assertRaises(ImportConfigurationError):
                    LibraryImporter(
                        environment=value,
                        artifact_root=self.artifacts,
                        manifest_root=self.manifests,
                        schema_path=SCHEMA,
                        registry=self.registry,
                    )

    def test_rejects_symlinked_source_and_non_regular_source(self):
        link = self.root / "linked.blend"
        link.symlink_to(self.source)
        with self.assertRaises(ImportSourceError):
            self.importer.import_file(link, domain="material", name="Linked")
        directory = self.root / "directory.blend"
        directory.mkdir()
        with self.assertRaises(ImportSourceError):
            self.importer.import_file(directory, domain="material", name="Directory")

    def test_rejects_empty_and_oversized_sources(self):
        empty = self.root / "empty.blend"
        empty.write_bytes(b"")
        with self.assertRaises(ImportSourceError):
            self.importer.import_file(empty, domain="material", name="Empty")
        large = self.root / "large.blend"
        large.write_bytes(b"x" * 1025)
        with self.assertRaises(ImportLimitError):
            self.importer.import_file(large, domain="material", name="Large")

    def test_rejects_unapproved_extension_and_invalid_metadata_before_registry(self):
        unsupported = self.root / "payload.exe"
        unsupported.write_bytes(b"payload")
        with self.assertRaises(LibraryImportError):
            self.importer.import_file(unsupported, domain="material", name="Unsupported")
        with self.assertRaises(LibraryImportError):
            self.import_sample(version="1.0")
        with self.assertRaises(LibraryImportError):
            self.import_sample(rights_status="probably-owned")
        self.assertEqual(self.registry.list_ids(), ())

    def test_manifest_schema_rejects_invalid_nested_metadata_before_registry(self):
        with self.assertRaises(Exception):
            self.import_sample(compatibility=[{"application": "Blender"}])
        self.assertEqual(self.registry.list_ids(), ())

    def test_rejects_duplicate_tags(self):
        with self.assertRaises(LibraryImportError):
            self.import_sample(tags=["same", "same"])
        self.assertEqual(self.registry.list_ids(), ())

    def test_existing_blob_is_verified_before_reuse(self):
        receipt = self.import_sample()
        blob = self.artifacts / "sha256" / receipt.sha256[:2] / f"{receipt.sha256}.blend"
        blob.write_bytes(b"tampered")
        with self.assertRaises(ImportConflictError):
            self.import_sample(name="Another resource")
        self.assertEqual(self.registry.list_ids(), (receipt.resource_id,))

    def test_manifest_collision_does_not_overwrite_existing_manifest(self):
        # Force the first reserved ID's manifest name to exist before the import.
        (self.manifests / "MAT-000001.json").write_text("keep", encoding="utf-8")
        with self.assertRaises(ImportConflictError):
            self.import_sample()
        self.assertEqual((self.manifests / "MAT-000001.json").read_text(), "keep")
        self.assertEqual(self.registry.get("MAT-000001").status, "draft")

    def test_receipt_does_not_expose_private_locator_or_absolute_paths(self):
        receipt = self.import_sample()
        serialized = repr(receipt)
        self.assertNotIn(str(self.artifacts), serialized)
        self.assertNotIn("sha256/", serialized)
        self.assertNotIn("token", serialized.lower())

    def test_rejects_same_or_nested_artifact_and_manifest_roots(self):
        with self.assertRaises(ImportConfigurationError):
            LibraryImporter(
                environment="test", artifact_root=self.artifacts,
                manifest_root=self.artifacts, schema_path=SCHEMA, registry=self.registry,
            )
        nested = self.artifacts / "manifests"
        nested.mkdir()
        with self.assertRaises(ImportConfigurationError):
            LibraryImporter(
                environment="test", artifact_root=self.artifacts,
                manifest_root=nested, schema_path=SCHEMA, registry=self.registry,
            )

    def test_rejects_symlinked_destination_root(self):
        link = self.root / "artifact-link"
        link.symlink_to(self.artifacts, target_is_directory=True)
        with self.assertRaises(ImportConfigurationError):
            LibraryImporter(
                environment="test",
                artifact_root=link,
                manifest_root=self.manifests,
                schema_path=SCHEMA,
                registry=self.registry,
            )


    def test_interruption_before_identity_reservation_leaves_reusable_orphan_blob(self):
        real_allocate = self.registry.allocate
        with patch.object(self.registry, "allocate", side_effect=RuntimeError("simulated interruption")):
            with self.assertRaises(RuntimeError):
                self.import_sample()

        digest = hashlib.sha256(self.source.read_bytes()).hexdigest()
        blob = self.artifacts / "sha256" / digest[:2] / f"{digest}.blend"
        self.assertEqual(blob.read_bytes(), self.source.read_bytes())
        self.assertEqual(self.registry.list_ids(), ())
        self.assertEqual(list(self.manifests.glob("*.json")), [])

        # A later run verifies and reuses the immutable blob, then completes normally.
        with patch.object(self.registry, "allocate", wraps=real_allocate):
            receipt = self.import_sample(name="Recovered import")
        self.assertEqual(receipt.resource_id, "MAT-000001")
        self.assertEqual(blob.read_bytes(), self.source.read_bytes())
        self.assertTrue((self.manifests / receipt.manifest_name).is_file())

    def test_interruption_after_identity_reservation_never_reuses_reserved_id(self):
        from arena_worker import library_import as importer_module

        real_link = os.link
        calls = {"count": 0}

        def fail_manifest_publication(*args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 2:
                raise OSError("simulated interruption before manifest publication")
            return real_link(*args, **kwargs)

        with patch.object(importer_module.os, "link", side_effect=fail_manifest_publication):
            with self.assertRaises(LibraryImportError):
                self.import_sample(name="Interrupted import")

        # Blob publication and permanent ID reservation happened, but no manifest
        # became visible. The reserved ID is intentionally not recycled.
        self.assertEqual(self.registry.list_ids(), ("MAT-000001",))
        self.assertFalse((self.manifests / "MAT-000001.json").exists())

        recovered = self.import_sample(name="Retry after interruption")
        self.assertEqual(recovered.resource_id, "MAT-000002")
        self.assertTrue((self.manifests / recovered.manifest_name).is_file())
        catalogue = LibraryCatalog(self.manifests, SCHEMA, self.registry)
        self.assertEqual(
            [entry.resource_id for entry in catalogue.search(status="draft")],
            ["MAT-000002"],
        )


    def test_interruption_after_manifest_publication_leaves_recoverable_draft(self):
        from arena_worker import library_import as importer_module

        real_read = importer_module._read_json_object
        failed = {"once": False}

        def fail_first_manifest_read(path, *, limit, label):
            if label == "manifest" and not failed["once"]:
                failed["once"] = True
                raise OSError("simulated interruption during manifest read-back")
            return real_read(path, limit=limit, label=label)

        with patch.object(importer_module, "_read_json_object", side_effect=fail_first_manifest_read):
            with self.assertRaises(LibraryImportError):
                self.import_sample(name="Published before interruption")

        manifest_path = self.manifests / "MAT-000001.json"
        self.assertTrue(manifest_path.is_file())
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["status"], "draft")
        self.assertEqual(self.registry.get("MAT-000001").status, "draft")

        # Catalogue startup is the recovery boundary for an already-published draft.
        catalogue = LibraryCatalog(self.manifests, SCHEMA, self.registry)
        entries = catalogue.search(status="draft")
        self.assertEqual([entry.resource_id for entry in entries], ["MAT-000001"])


if __name__ == "__main__":
    unittest.main()
