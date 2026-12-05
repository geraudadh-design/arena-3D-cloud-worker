"""Verified, bounded streaming resolver for ARENA library assets.

Only validated TEST manifests may be resolved in this implementation. The
resolver owns a private temporary staging directory and exposes the staged
path only after size and SHA-256 verification succeeds.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import stat
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Mapping

from .library_manifest import ManifestValidationError, load_manifest
from .library_registry import LibraryRegistry
from .library_storage import (
    StorageAccessDenied,
    StorageError,
    StorageObjectStat,
)


class ResourceResolutionError(RuntimeError):
    """Base class for resource resolution failures."""


class ResourceNotEligible(ResourceResolutionError):
    """Manifest or registry is not eligible for binary resolution."""


class ResourceIntegrityError(ResourceResolutionError):
    """Stored bytes do not match manifest integrity metadata."""


class ResourceTooLarge(ResourceResolutionError):
    """Asset exceeds the configured streaming size limit."""


class ResourceProviderError(ResourceResolutionError):
    """Provider or environment is not explicitly available."""


@dataclass(frozen=True)
class VerifiedStagedAsset:
    resource_id: str
    path: Path
    size_bytes: int
    sha256: str
    provider: str
    environment: str


class LibraryResourceResolver:
    """Stream and verify one asset into private temporary storage.

    The current implementation intentionally supports TEST only. No provider
    fallback is attempted, and production is rejected before adapter access.
    """

    def __init__(
        self,
        *,
        registry: LibraryRegistry,
        storage_adapters: Mapping[str, object],
        environment: str,
        staging_root: str | Path,
        max_size_bytes: int = 2 * 1024 * 1024 * 1024,
        chunk_size: int = 1024 * 1024,
    ) -> None:
        if environment != "test":
            raise ResourceProviderError("Only the explicit TEST environment is enabled.")
        if not isinstance(registry, LibraryRegistry):
            raise TypeError("A LibraryRegistry is required.")
        if not isinstance(storage_adapters, Mapping) or not storage_adapters:
            raise ResourceProviderError("Explicit storage adapters are required.")
        if (
            not isinstance(max_size_bytes, int)
            or isinstance(max_size_bytes, bool)
            or max_size_bytes < 1
        ):
            raise ValueError("max_size_bytes must be a positive integer.")
        if (
            not isinstance(chunk_size, int)
            or isinstance(chunk_size, bool)
            or not 1 <= chunk_size <= 16 * 1024 * 1024
        ):
            raise ValueError("chunk_size must be between 1 byte and 16 MiB.")

        self.registry = registry
        self.storage_adapters = dict(storage_adapters)
        self.environment = environment
        self.max_size_bytes = max_size_bytes
        self.chunk_size = chunk_size
        self.staging_root = Path(staging_root).absolute()
        # Reject symlinks in every path component, not only at the leaf. This
        # prevents an apparently private staging path from being reached
        # through a redirected ancestor.
        try:
            for component in (self.staging_root, *self.staging_root.parents):
                component_info = component.lstat()
                if stat.S_ISLNK(component_info.st_mode) or not stat.S_ISDIR(component_info.st_mode):
                    raise ResourceResolutionError(
                        "Every staging-root path component must be a real directory."
                    )
            root_info = self.staging_root.lstat()
        except ResourceResolutionError:
            raise
        except OSError as exc:
            raise ResourceResolutionError("Staging root is unavailable.") from exc
        if hasattr(os, "getuid") and root_info.st_uid != os.getuid():
            raise ResourceResolutionError("Staging root must be owned by the current user.")
        if stat.S_IMODE(root_info.st_mode) & 0o077:
            raise ResourceResolutionError("Staging root permissions must exclude group and other.")

    @contextmanager
    def resolve(
        self,
        manifest_path: str | Path,
        schema_path: str | Path,
    ) -> Iterator[VerifiedStagedAsset]:
        """Yield a verified staged file; remove it and its private directory on exit."""
        try:
            manifest = load_manifest(manifest_path, schema_path)
        except ManifestValidationError as exc:
            raise ResourceNotEligible("Manifest failed strict CORE validation.") from exc

        resource_id = manifest["id"]
        identity = self.registry.get(resource_id)
        if identity is None or (
            identity.resource_id != resource_id
            or identity.domain != manifest["domain"]
            or identity.name != manifest["name"].strip()
            or identity.status != manifest["status"]
            or manifest["status"] != "validated"
        ):
            raise ResourceNotEligible("Manifest and registry are not consistently validated.")

        asset = manifest["asset"]
        expected_size = asset["size_bytes"]
        expected_hash = asset["sha256"]
        if expected_size > self.max_size_bytes:
            raise ResourceTooLarge("Manifest asset size exceeds the configured limit.")

        storage = manifest["storage"]
        provider = storage["provider"]
        adapter = self.storage_adapters.get(provider)
        if adapter is None:
            raise ResourceProviderError("No explicitly configured adapter for manifest provider.")
        if getattr(adapter, "provider", None) != provider:
            raise ResourceProviderError("Storage adapter identity does not match manifest provider.")
        if getattr(adapter, "environment", None) != self.environment:
            raise ResourceProviderError("Storage adapter environment does not match resolver.")
        if provider == "google_drive":
            raise ResourceProviderError("Drive adapter is not enabled in this stage.")

        locator = storage["locator"]
        try:
            before: StorageObjectStat = adapter.stat(locator)
        except StorageError as exc:
            raise ResourceResolutionError("Storage metadata lookup failed.") from exc
        if not before.is_regular_file:
            raise ResourceResolutionError("Stored object is not a regular file.")
        if before.size_bytes > self.max_size_bytes:
            raise ResourceTooLarge("Stored object exceeds the configured limit.")
        if before.size_bytes != expected_size:
            raise ResourceIntegrityError("Stored object size differs from manifest metadata.")

        private_dir = Path(tempfile.mkdtemp(prefix="arena-resolve-", dir=self.staging_root))
        os.chmod(private_dir, 0o700)
        staged_path = private_dir / "verified.asset"
        descriptor: int | None = None
        try:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
            flags |= getattr(os, "O_NOFOLLOW", 0)
            descriptor = os.open(staged_path, flags, 0o600)
            os.fchmod(descriptor, 0o600)
            digest = hashlib.sha256()
            copied = 0
            try:
                with os.fdopen(descriptor, "wb") as output:
                    descriptor = None
                    with adapter.open_read(locator) as source:
                        while True:
                            chunk = source.read(self.chunk_size)
                            if not chunk:
                                break
                            if not isinstance(chunk, bytes):
                                raise ResourceResolutionError("Storage stream returned non-binary data.")
                            copied += len(chunk)
                            if copied > self.max_size_bytes or copied > expected_size:
                                raise ResourceTooLarge("Stream exceeded its permitted byte count.")
                            digest.update(chunk)
                            output.write(chunk)
                    output.flush()
                    os.fsync(output.fileno())
            except StorageError as exc:
                raise ResourceResolutionError("Storage stream failed.") from exc

            try:
                after = adapter.stat(locator)
            except StorageError as exc:
                raise ResourceResolutionError("Final storage metadata lookup failed.") from exc
            if not isinstance(after, StorageObjectStat):
                raise ResourceResolutionError("Storage adapter returned invalid final metadata.")
            if not after.is_regular_file:
                raise ResourceResolutionError("Stored object is no longer a regular file.")
            actual_hash = digest.hexdigest()
            if copied != expected_size or after.size_bytes != expected_size:
                raise ResourceIntegrityError("Stream length or final object size differs from manifest.")
            if actual_hash != expected_hash:
                raise ResourceIntegrityError("Stream SHA-256 differs from manifest metadata.")

            file_info = staged_path.lstat()
            directory_info = private_dir.lstat()
            if (
                stat.S_ISLNK(file_info.st_mode)
                or not stat.S_ISREG(file_info.st_mode)
                or stat.S_ISLNK(directory_info.st_mode)
                or not stat.S_ISDIR(directory_info.st_mode)
                or stat.S_IMODE(file_info.st_mode) != 0o600
                or stat.S_IMODE(directory_info.st_mode) != 0o700
            ):
                raise ResourceResolutionError("Private staging integrity check failed.")

            yield VerifiedStagedAsset(
                resource_id=resource_id,
                path=staged_path,
                size_bytes=copied,
                sha256=actual_hash,
                provider=provider,
                environment=self.environment,
            )
        finally:
            if descriptor is not None:
                os.close(descriptor)
            shutil.rmtree(private_dir, ignore_errors=True)
