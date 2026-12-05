"""Tests for bounded, integrity-checked TEST resource resolution."""
import copy
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path

from arena_worker.library_resource_resolver import (
    LibraryResourceResolver,
    ResourceIntegrityError,
    ResourceNotEligible,
    ResourceProviderError,
    ResourceResolutionError,
    ResourceTooLarge,
)
from arena_worker.library_registry import LibraryRegistry
from arena_worker.library_storage import LocalTestStorage, StorageObjectStat


ROOT = Path(__file__).resolve().parents[1]
SCHEMA = ROOT / "schemas/library-entry-v1.schema.json"
EXAMPLE = json.loads((ROOT / "examples/library-entry-example.json").read_text(encoding="utf-8"))


class TruncatedStorage:
    provider = "local_artifact_store"
    environment = "test"

    def __init__(self, wrapped):
        self.wrapped = wrapped

    def stat(self, locator):
        return self.wrapped.stat(locator)

    from contextlib import contextmanager

    @contextmanager
    def open_read(self, locator):
        import io
        yield io.BytesIO(b"short")


class LibraryResourceResolverTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.objects = self.base / "objects"
        self.objects.mkdir(mode=0o700)
        self.staging = self.base / "staging"
        self.staging.mkdir(mode=0o700)
        os.chmod(self.objects, 0o700)
        os.chmod(self.staging, 0o700)
        self.registry = LibraryRegistry(self.base / "registry.sqlite")
        self.payload = b"ARENA verified fixture bytes"
        (self.objects / "asset.bin").write_bytes(self.payload)
        self.storage = LocalTestStorage(self.objects, environment="test")
        self.manifest = copy.deepcopy(EXAMPLE)
        identity = self.registry.allocate("material", self.manifest["name"])
        self.manifest["id"] = identity.resource_id
        self.manifest["status"] = "validated"
        self.manifest["asset"]["filename"] = "asset.bin"
        self.manifest["asset"]["size_bytes"] = len(self.payload)
        self.manifest["asset"]["sha256"] = hashlib.sha256(self.payload).hexdigest()
        self.manifest["storage"] = {
            "provider": "local_artifact_store",
            "locator": "asset.bin",
        }
        with self.registry._connect() as connection:
            connection.execute(
                "UPDATE library_resources SET status = 'validated' WHERE resource_id = ?",
                (identity.resource_id,),
            )
        self.manifest_path = self.base / "manifest.json"
        self._write_manifest()
        self.resolver = LibraryResourceResolver(
            registry=self.registry,
            storage_adapters={"local_artifact_store": self.storage},
            environment="test",
            staging_root=self.staging,
            max_size_bytes=1024,
            chunk_size=4,
        )

    def _write_manifest(self):
        self.manifest_path.write_text(json.dumps(self.manifest), encoding="utf-8")

    def _resolve(self, resolver=None):
        return (resolver or self.resolver).resolve(self.manifest_path, SCHEMA)

    def test_yields_only_fully_verified_file_and_cleans_up_after_context(self):
        with self._resolve() as result:
            self.assertEqual(result.resource_id, self.manifest["id"])
            self.assertEqual(result.path.read_bytes(), self.payload)
            self.assertEqual(result.sha256, self.manifest["asset"]["sha256"])
            self.assertEqual(result.provider, "local_artifact_store")
            self.assertEqual(result.environment, "test")
            staged = result.path
            self.assertEqual(staged.stat().st_mode & 0o777, 0o600)
        self.assertFalse(staged.exists())
        self.assertEqual(list(self.staging.iterdir()), [])

    def test_rejects_manifest_or_registry_not_validated(self):
        self.manifest["status"] = "draft"
        self._write_manifest()
        with self.assertRaises(ResourceNotEligible):
            with self._resolve():
                self.fail("draft asset must not be exposed")

    def test_rejects_registry_manifest_status_mismatch(self):
        with self.registry._connect() as connection:
            connection.execute(
                "UPDATE library_resources SET status = 'draft' WHERE resource_id = ?",
                (self.manifest["id"],),
            )
        with self.assertRaises(ResourceNotEligible):
            with self._resolve():
                self.fail("mismatched resource must not be exposed")

    def test_rejects_wrong_hash_and_removes_partial_staging(self):
        self.manifest["asset"]["sha256"] = "0" * 64
        self._write_manifest()
        with self.assertRaises(ResourceIntegrityError):
            with self._resolve():
                self.fail("unverified file must not be exposed")
        self.assertEqual(list(self.staging.iterdir()), [])

    def test_rejects_size_mismatch_before_creating_staging(self):
        self.manifest["asset"]["size_bytes"] += 1
        self._write_manifest()
        with self.assertRaises(ResourceIntegrityError):
            with self._resolve():
                self.fail("incorrect size must fail")
        self.assertEqual(list(self.staging.iterdir()), [])

    def test_rejects_truncated_stream_and_cleans_partial_file(self):
        resolver = LibraryResourceResolver(
            registry=self.registry,
            storage_adapters={"local_artifact_store": TruncatedStorage(self.storage)},
            environment="test",
            staging_root=self.staging,
            max_size_bytes=1024,
            chunk_size=3,
        )
        with self.assertRaises(ResourceIntegrityError):
            with self._resolve(resolver):
                self.fail("truncated stream must not be exposed")
        self.assertEqual(list(self.staging.iterdir()), [])

    def test_rejects_oversized_manifest_before_storage_access(self):
        resolver = LibraryResourceResolver(
            registry=self.registry,
            storage_adapters={"local_artifact_store": self.storage},
            environment="test",
            staging_root=self.staging,
            max_size_bytes=4,
        )
        with self.assertRaises(ResourceTooLarge):
            with self._resolve(resolver):
                self.fail("oversized manifest must fail")
        self.assertEqual(list(self.staging.iterdir()), [])

    def test_rejects_production_environment(self):
        with self.assertRaises(ResourceProviderError):
            LibraryResourceResolver(
                registry=self.registry,
                storage_adapters={"local_artifact_store": self.storage},
                environment="production",
                staging_root=self.staging,
            )

    def test_rejects_adapter_environment_mismatch(self):
        class WrongEnvironment:
            provider = "local_artifact_store"
            environment = "production"

            def stat(self, locator):
                return self.storage.stat(locator)

        resolver = LibraryResourceResolver(
            registry=self.registry,
            storage_adapters={"local_artifact_store": WrongEnvironment()},
            environment="test",
            staging_root=self.staging,
        )
        with self.assertRaises(ResourceProviderError):
            with self._resolve(resolver):
                self.fail("wrong environment adapter must not be used")

    def test_rejects_unconfigured_provider_without_fallback(self):
        self.manifest["storage"]["provider"] = "other"
        self._write_manifest()
        with self.assertRaises(ResourceProviderError):
            with self._resolve():
                self.fail("provider fallback is forbidden")
        self.assertEqual(list(self.staging.iterdir()), [])

    def test_rejects_insecure_staging_root(self):
        insecure = self.base / "insecure"
        insecure.mkdir(mode=0o755)
        with self.assertRaises(ResourceResolutionError):
            LibraryResourceResolver(
                registry=self.registry,
                storage_adapters={"local_artifact_store": self.storage},
                environment="test",
                staging_root=insecure,
            )


    def test_rejects_stream_that_grows_beyond_manifest_and_cleans_staging(self):
        class GrowingStorage:
            provider = "local_artifact_store"
            environment = "test"

            def stat(inner_self, locator):
                return self.storage.stat(locator)

            from contextlib import contextmanager

            @contextmanager
            def open_read(inner_self, locator):
                import io
                yield io.BytesIO(self.payload + b"extra")

        resolver = LibraryResourceResolver(
            registry=self.registry,
            storage_adapters={"local_artifact_store": GrowingStorage()},
            environment="test",
            staging_root=self.staging,
            max_size_bytes=1024,
            chunk_size=5,
        )
        with self.assertRaises(ResourceTooLarge):
            with self._resolve(resolver):
                self.fail("grown stream must not be exposed")
        self.assertEqual(list(self.staging.iterdir()), [])

    def test_storage_access_error_does_not_leave_staged_file(self):
        from arena_worker.library_storage import StorageAccessDenied

        class DeniedStorage:
            provider = "local_artifact_store"
            environment = "test"

            def stat(inner_self, locator):
                return self.storage.stat(locator)

            from contextlib import contextmanager

            @contextmanager
            def open_read(inner_self, locator):
                raise StorageAccessDenied("fixture denied")
                yield

        resolver = LibraryResourceResolver(
            registry=self.registry,
            storage_adapters={"local_artifact_store": DeniedStorage()},
            environment="test",
            staging_root=self.staging,
            max_size_bytes=1024,
            chunk_size=5,
        )
        with self.assertRaises(ResourceResolutionError):
            with self._resolve(resolver):
                self.fail("inaccessible storage must not be exposed")
        self.assertEqual(list(self.staging.iterdir()), [])

    def test_rejects_same_size_modified_object_by_hash(self):
        class ModifiedStorage:
            provider = "local_artifact_store"
            environment = "test"

            def stat(inner_self, locator):
                return StorageObjectStat(size_bytes=len(self.payload), is_regular_file=True)

            from contextlib import contextmanager

            @contextmanager
            def open_read(inner_self, locator):
                import io
                changed = b"X" + self.payload[1:]
                yield io.BytesIO(changed)

        resolver = LibraryResourceResolver(
            registry=self.registry,
            storage_adapters={"local_artifact_store": ModifiedStorage()},
            environment="test",
            staging_root=self.staging,
            max_size_bytes=1024,
            chunk_size=5,
        )
        with self.assertRaises(ResourceIntegrityError):
            with self._resolve(resolver):
                self.fail("same-size modified object must not be exposed")
        self.assertEqual(list(self.staging.iterdir()), [])

    def test_rejects_adapter_with_wrong_provider_identity(self):
        class WrongProvider:
            provider = "google_drive"
            environment = "test"

            def stat(inner_self, locator):
                return self.storage.stat(locator)

        resolver = LibraryResourceResolver(
            registry=self.registry,
            storage_adapters={"local_artifact_store": WrongProvider()},
            environment="test",
            staging_root=self.staging,
        )
        with self.assertRaises(ResourceProviderError):
            with self._resolve(resolver):
                self.fail("provider mismatch must not be used")


    def test_rejects_staging_root_reached_through_symlinked_ancestor(self):
        alias = self.base / "staging-alias"
        alias.symlink_to(self.base, target_is_directory=True)
        with self.assertRaises(ResourceResolutionError):
            LibraryResourceResolver(
                registry=self.registry,
                storage_adapters={"local_artifact_store": self.storage},
                environment="test",
                staging_root=alias / "staging",
            )

    def test_final_storage_stat_failure_is_normalized_and_cleans_staging(self):
        from arena_worker.library_storage import StorageAccessDenied

        class FinalStatDenied:
            provider = "local_artifact_store"
            environment = "test"

            def __init__(inner_self):
                inner_self.calls = 0

            def stat(inner_self, locator):
                inner_self.calls += 1
                if inner_self.calls == 1:
                    return self.storage.stat(locator)
                raise StorageAccessDenied("final stat denied")

            from contextlib import contextmanager

            @contextmanager
            def open_read(inner_self, locator):
                with self.storage.open_read(locator) as stream:
                    import io
                    yield io.BytesIO(stream.read())

        resolver = LibraryResourceResolver(
            registry=self.registry,
            storage_adapters={"local_artifact_store": FinalStatDenied()},
            environment="test",
            staging_root=self.staging,
            max_size_bytes=1024,
            chunk_size=5,
        )
        with self.assertRaises(ResourceResolutionError):
            with self._resolve(resolver):
                self.fail("failed final stat must not expose staged asset")
        self.assertEqual(list(self.staging.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
