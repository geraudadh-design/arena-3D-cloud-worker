"""Security and behavior tests for the TEST-only local storage adapter."""
import os
import tempfile
import unittest
from pathlib import Path

from arena_worker.library_storage import (
    LocalTestStorage,
    StorageAccessDenied,
    StorageConfigurationError,
    StorageLocatorError,
    StorageNotFound,
)


class LocalTestStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "objects"
        self.root.mkdir()
        (self.root / "nested").mkdir()
        (self.root / "nested" / "asset.bin").write_bytes(b"ARENA TEST")
        self.storage = LocalTestStorage(self.root, environment="test")

    def test_stat_reports_size_without_returning_bytes(self):
        result = self.storage.stat("nested/asset.bin")
        self.assertEqual(result.size_bytes, len(b"ARENA TEST"))
        self.assertTrue(result.is_regular_file)

    def test_open_read_streams_exact_object(self):
        with self.storage.open_read("nested/asset.bin") as stream:
            self.assertEqual(stream.read(5), b"ARENA")
            self.assertEqual(stream.read(), b" TEST")

    def test_missing_object_is_reported(self):
        with self.assertRaises(StorageNotFound):
            self.storage.stat("missing.bin")

    def test_moved_object_is_not_found_at_old_locator(self):
        original = self.root / "nested" / "asset.bin"
        moved = self.root / "nested" / "renamed.bin"
        original.rename(moved)
        with self.assertRaises(StorageNotFound):
            self.storage.stat("nested/asset.bin")
        with self.storage.open_read("nested/renamed.bin") as stream:
            self.assertEqual(stream.read(), b"ARENA TEST")

    def test_modified_object_is_read_as_current_bytes_for_resolver_to_verify(self):
        path = self.root / "nested" / "asset.bin"
        before = self.storage.stat("nested/asset.bin")
        path.write_bytes(b"changed bytes")
        after = self.storage.stat("nested/asset.bin")
        self.assertNotEqual(before.size_bytes, after.size_bytes)
        with self.storage.open_read("nested/asset.bin") as stream:
            self.assertEqual(stream.read(), b"changed bytes")

    def test_rejects_parent_traversal_and_noncanonical_locators(self):
        for locator in (
            "../outside.bin",
            "nested/../../outside.bin",
            "/absolute/path",
            "nested//asset.bin",
            "nested/./asset.bin",
            r"nested\asset.bin",
            "",
        ):
            with self.subTest(locator=locator):
                with self.assertRaises(StorageLocatorError):
                    self.storage.stat(locator)

    def test_rejects_symlinked_file(self):
        outside = self.base / "outside.bin"
        outside.write_bytes(b"outside")
        link = self.root / "linked.bin"
        link.symlink_to(outside)
        with self.assertRaises(StorageAccessDenied):
            self.storage.stat("linked.bin")

    def test_rejects_symlinked_directory_component(self):
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "secret.bin").write_bytes(b"secret")
        (self.root / "linked-dir").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(StorageAccessDenied):
            self.storage.stat("linked-dir/secret.bin")

    def test_rejects_directory_as_object(self):
        with self.assertRaises(StorageAccessDenied):
            self.storage.stat("nested")

    def test_rejects_symlinked_storage_root(self):
        alias = self.base / "root-link"
        alias.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(StorageConfigurationError):
            LocalTestStorage(alias, environment="test")

    def test_rejects_missing_or_non_directory_root(self):
        with self.assertRaises(StorageConfigurationError):
            LocalTestStorage(self.base / "missing", environment="test")
        regular_file = self.base / "regular-file"
        regular_file.write_bytes(b"x")
        with self.assertRaises(StorageConfigurationError):
            LocalTestStorage(regular_file, environment="test")

    def test_rejects_production_environment(self):
        with self.assertRaises(StorageConfigurationError):
            LocalTestStorage(self.root, environment="production")

    def test_requires_explicit_environment(self):
        with self.assertRaises(TypeError):
            LocalTestStorage(self.root)


if __name__ == "__main__":
    unittest.main()
