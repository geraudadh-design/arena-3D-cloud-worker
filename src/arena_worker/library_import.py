"""TEST-only, create-if-absent importer for ARENA CORE library resources.

The importer is deliberately separate from LocalTestStorage, which remains
read-only. It creates immutable content-addressed blobs and draft manifests;
it never validates, promotes, deletes, or publishes resources.
"""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
import secrets
import stat
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .library_manifest import (
    MAX_MANIFEST_BYTES,
    ManifestValidationError,
    _read_json_object,
    validate_manifest,
)
from .library_registry import LibraryRegistry, RegistryValidationError


class LibraryImportError(RuntimeError):
    """Base class for fail-closed library import errors."""


class ImportConfigurationError(LibraryImportError):
    """Raised when the importer is not explicitly and safely configured."""


class ImportSourceError(LibraryImportError):
    """Raised when the source file cannot be read as a stable regular file."""


class ImportLimitError(LibraryImportError):
    """Raised when a source exceeds the configured import limit."""


class ImportConflictError(LibraryImportError):
    """Raised when a manifest or content key already exists unexpectedly."""


@dataclass(frozen=True)
class ImportReceipt:
    resource_id: str
    status: str
    sha256: str
    size_bytes: int
    manifest_name: str


_ALLOWED_EXTENSIONS = {
    ".blend", ".fbx", ".obj", ".mtl", ".gltf", ".glb",
    ".png", ".jpg", ".jpeg", ".exr", ".hdr",
    ".wav", ".mp3", ".ogg", ".flac",
    ".mp4", ".mov", ".webm",
    ".json",
}
_DOMAIN_PREFIX = {
    "asset": "AST", "material": "MAT", "rig": "RIG",
    "scene": "SCN", "template": "TPL", "preset": "PRE",
    "audio": "AUD", "image": "IMG", "video": "VID",
}
_SOURCE_TYPES = {"created_in_house", "licensed", "user_supplied", "public_domain", "unknown"}
_RIGHTS_STATUSES = {"owned", "licensed", "public_domain", "user_authorized", "unknown", "restricted"}
_SEMVER = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
_NAME = re.compile(r"^[^/\\\x00]{1,160}$")
_TAG = re.compile(r"^[^\x00]{1,40}$")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _check_real_directory(path: str | Path, label: str) -> Path:
    candidate = Path(path).absolute()
    try:
        for component in (candidate, *candidate.parents):
            info = component.lstat()
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                raise ImportConfigurationError(f"{label} path components must be real directories.")
    except ImportConfigurationError:
        raise
    except OSError as exc:
        raise ImportConfigurationError(f"{label} directory is unavailable.") from exc
    return candidate


def _open_directory(path: Path) -> int:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
        if not stat.S_ISDIR(os.fstat(fd).st_mode):
            os.close(fd)
            raise ImportConfigurationError("Import directory is not a real directory.")
        return fd
    except ImportConfigurationError:
        raise
    except OSError as exc:
        raise ImportConfigurationError("Import directory cannot be opened safely.") from exc


def _ensure_child_directory(parent_fd: int, name: str) -> int:
    try:
        os.mkdir(name, mode=0o700, dir_fd=parent_fd)
    except FileExistsError:
        pass
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        child_fd = os.open(name, flags, dir_fd=parent_fd)
    except OSError as exc:
        raise ImportConfigurationError("Artifact directory cannot be traversed safely.") from exc
    if not stat.S_ISDIR(os.fstat(child_fd).st_mode):
        os.close(child_fd)
        raise ImportConfigurationError("Artifact path component is not a directory.")
    return child_fd


def _safe_source(path: str | Path) -> tuple[Path, os.stat_result, int]:
    source = Path(path).absolute()
    try:
        for parent in source.parents:
            info = parent.lstat()
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                raise ImportSourceError("Source path contains a symlink or non-directory ancestor.")
        before = source.lstat()
        if stat.S_ISLNK(before.st_mode) or not stat.S_ISREG(before.st_mode):
            raise ImportSourceError("Source must be a regular non-symlink file.")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        fd = os.open(source, flags)
        opened = os.fstat(fd)
        if (
            not stat.S_ISREG(opened.st_mode)
            or (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino)
        ):
            os.close(fd)
            raise ImportSourceError("Source changed before it could be opened.")
        return source, before, fd
    except (ImportSourceError, ImportLimitError):
        raise
    except OSError as exc:
        raise ImportSourceError("Source file is unavailable or unreadable.") from exc


class LibraryImporter:
    """Import one local file into an explicitly configured TEST library.

    Both destination roots must already exist. Artifact and manifest creation
    are create-if-absent only. The SQLite identity reservation is permanent.
    """

    def __init__(
        self,
        *,
        environment: str,
        artifact_root: str | Path,
        manifest_root: str | Path,
        schema_path: str | Path,
        registry: LibraryRegistry,
        max_size_bytes: int = 2 * 1024 * 1024 * 1024,
        chunk_size: int = 1024 * 1024,
    ) -> None:
        if environment != "test":
            raise ImportConfigurationError("Only the explicit TEST import environment is enabled.")
        if not isinstance(registry, LibraryRegistry):
            raise ImportConfigurationError("A LibraryRegistry is required.")
        if not isinstance(max_size_bytes, int) or isinstance(max_size_bytes, bool) or max_size_bytes < 1:
            raise ImportConfigurationError("max_size_bytes must be a positive integer.")
        if not isinstance(chunk_size, int) or isinstance(chunk_size, bool) or not 1 <= chunk_size <= 16 * 1024 * 1024:
            raise ImportConfigurationError("chunk_size must be between 1 byte and 16 MiB.")

        self.environment = environment
        self.artifact_root = _check_real_directory(artifact_root, "Artifact root")
        self.manifest_root = _check_real_directory(manifest_root, "Manifest root")
        if (self.artifact_root == self.manifest_root
                or self.artifact_root in self.manifest_root.parents
                or self.manifest_root in self.artifact_root.parents):
            raise ImportConfigurationError("Artifact and manifest roots must be separate, non-nested directories.")
        self.schema_path = Path(schema_path).absolute()
        self.registry = registry
        self.max_size_bytes = max_size_bytes
        self.chunk_size = chunk_size
        # Fail at construction if the schema is absent, symlinked, or malformed.
        _read_json_object(self.schema_path, limit=512 * 1024, label="CORE schema")

    def import_file(
        self,
        source_path: str | Path,
        *,
        domain: str,
        name: str,
        version: str = "1.0.0",
        description: str | None = None,
        source_type: str = "unknown",
        creator: str | None = None,
        source_reference: str | None = None,
        rights_status: str = "unknown",
        license_name: str | None = None,
        licensing_notes: str | None = None,
        compatibility: Iterable[dict[str, str]] = (),
        dependencies: Iterable[dict[str, Any]] = (),
        tags: Iterable[str] = (),
        media_type: str | None = None,
    ) -> ImportReceipt:
        """Copy one source to immutable TEST storage and register a draft entry."""
        if self.environment != "test":
            raise ImportConfigurationError("Production imports are disabled.")
        if not isinstance(domain, str) or domain not in _DOMAIN_PREFIX:
            raise LibraryImportError("Unsupported CORE resource domain.")
        if not isinstance(name, str) or not _NAME.fullmatch(name.strip()):
            raise LibraryImportError("Resource name must contain 1 to 160 safe characters.")
        name = name.strip()
        if not isinstance(version, str) or not _SEMVER.fullmatch(version):
            raise LibraryImportError("Version must use semantic version X.Y.Z.")
        if (not isinstance(source_type, str) or source_type not in _SOURCE_TYPES
                or not isinstance(rights_status, str) or rights_status not in _RIGHTS_STATUSES):
            raise LibraryImportError("Provenance or rights status is not in the CORE allowlist.")
        if description is not None and (not isinstance(description, str) or len(description) > 2000):
            raise LibraryImportError("Description must not exceed 2000 characters.")
        if creator is not None and (not isinstance(creator, str) or len(creator) > 160):
            raise LibraryImportError("Creator metadata is invalid.")
        if source_reference is not None and (not isinstance(source_reference, str) or len(source_reference) > 512):
            raise LibraryImportError("Source reference metadata is invalid.")
        if license_name is not None and (not isinstance(license_name, str) or len(license_name) > 160):
            raise LibraryImportError("License name metadata is invalid.")
        if licensing_notes is not None and (not isinstance(licensing_notes, str) or len(licensing_notes) > 1000):
            raise LibraryImportError("Licensing notes metadata is invalid.")

        try:
            if isinstance(compatibility, (str, bytes)) or isinstance(dependencies, (str, bytes)) or isinstance(tags, (str, bytes)):
                raise TypeError
            compatibility = list(compatibility)
            dependencies = list(dependencies)
            tags = list(tags)
        except (TypeError, ValueError) as exc:
            raise LibraryImportError("Compatibility, dependencies, and tags must be iterable collections.") from exc
        if not all(isinstance(item, dict) for item in compatibility + dependencies):
            raise LibraryImportError("Compatibility and dependency entries must be objects.")
        if not all(isinstance(item, str) and _TAG.fullmatch(item) for item in tags):
            raise LibraryImportError("Tags must contain 1 to 40 characters.")
        if len(tags) != len(set(tags)):
            raise LibraryImportError("Tags must be unique.")

        source, before, source_fd = _safe_source(source_path)
        temporary_path: Path | None = None
        try:
            if before.st_size < 1:
                raise ImportSourceError("Empty source files are not importable.")
            if before.st_size > self.max_size_bytes:
                raise ImportLimitError("Source exceeds the configured import size limit.")

            extension = source.suffix.lower()
            if extension not in _ALLOWED_EXTENSIONS:
                raise LibraryImportError("Source file extension is not in the reviewed allowlist.")
            asset_format = extension[1:]
            detected_type, _ = mimetypes.guess_type(source.name)
            chosen_media_type = media_type or detected_type or "application/octet-stream"

            artifact_fd = _open_directory(self.artifact_root)
            try:
                temp_fd, temp_name = tempfile.mkstemp(prefix=".arena-import-", dir=self.artifact_root)
                temporary_path = Path(temp_name)
                digest = hashlib.sha256()
                copied = 0
                try:
                    os.fchmod(temp_fd, 0o600)
                    with os.fdopen(source_fd, "rb") as input_stream, os.fdopen(temp_fd, "wb") as output_stream:
                        source_fd = -1
                        while True:
                            chunk = input_stream.read(self.chunk_size)
                            if not chunk:
                                break
                            copied += len(chunk)
                            if copied > self.max_size_bytes:
                                raise ImportLimitError("Source exceeded the configured import size limit.")
                            digest.update(chunk)
                            output_stream.write(chunk)
                        output_stream.flush()
                        os.fsync(output_stream.fileno())
                        after = os.fstat(input_stream.fileno())
                    if (
                        copied != before.st_size
                        or (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino)
                        or before.st_size != after.st_size
                        or before.st_mtime_ns != after.st_mtime_ns
                        or before.st_ctime_ns != after.st_ctime_ns
                    ):
                        raise ImportSourceError("Source changed or was truncated during import.")
                except Exception:
                    if source_fd >= 0:
                        os.close(source_fd)
                        source_fd = -1
                    raise

                hexdigest = digest.hexdigest()
                shard = hexdigest[:2]
                object_name = f"{hexdigest}.{asset_format}"
                hash_root_fd = _ensure_child_directory(artifact_fd, "sha256")
                try:
                    shard_fd = _ensure_child_directory(hash_root_fd, shard)
                    try:
                        try:
                            os.link(temporary_path.name, object_name, src_dir_fd=artifact_fd, dst_dir_fd=shard_fd, follow_symlinks=False)
                        except FileExistsError:
                            # A content-address collision is reusable only after a full read-back.
                            existing_fd = os.open(
                                object_name,
                                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0),
                                dir_fd=shard_fd,
                            )
                            try:
                                with os.fdopen(existing_fd, "rb") as existing_stream:
                                    existing_stat = os.fstat(existing_stream.fileno())
                                    if not stat.S_ISREG(existing_stat.st_mode):
                                        raise ImportConflictError("Existing content-addressed object is not a regular file.")
                                    existing_hash = hashlib.sha256()
                                    existing_size = 0
                                    for chunk in iter(lambda: existing_stream.read(self.chunk_size), b""):
                                        existing_size += len(chunk)
                                        existing_hash.update(chunk)
                                    if existing_size != copied or existing_hash.hexdigest() != hexdigest:
                                        raise ImportConflictError("Existing content-addressed object failed integrity verification.")
                            except OSError as exc:
                                raise ImportConflictError("Existing content-addressed object cannot be verified.") from exc
                        os.fsync(shard_fd)
                        os.fsync(hash_root_fd)
                    finally:
                        os.close(shard_fd)
                finally:
                    os.close(hash_root_fd)
            finally:
                os.close(artifact_fd)

            # Validate all caller-controlled manifest data before permanently reserving an ID.
            now = _utc_now()
            placeholder = f"{_DOMAIN_PREFIX[domain]}-000001"
            manifest: dict[str, Any] = {
                "schema_version": "1.0.0",
                "id": placeholder,
                "domain": domain,
                "name": name,
                "version": version,
                "status": "draft",
                "asset": {
                    "filename": source.name[:255],
                    "media_type": chosen_media_type,
                    "format": asset_format,
                    "size_bytes": copied,
                    "sha256": hexdigest,
                },
                "storage": {
                    "provider": "local_artifact_store",
                    "locator": f"sha256/{shard}/{object_name}",
                },
                "provenance": {
                    "source_type": source_type,
                    "registered_at": now,
                },
                "licensing": {"rights_status": rights_status},
                "compatibility": compatibility,
                "dependencies": dependencies,
                "tags": tags,
                "created_at": now,
                "updated_at": now,
            }
            if description is not None:
                manifest["description"] = description
            if creator is not None:
                manifest["provenance"]["creator"] = creator
            if source_reference is not None:
                manifest["provenance"]["source_reference"] = source_reference
            if license_name is not None:
                manifest["licensing"]["license_name"] = license_name
            if licensing_notes is not None:
                manifest["licensing"]["notes"] = licensing_notes

            schema = _read_json_object(self.schema_path, limit=512 * 1024, label="CORE schema")
            validate_manifest(manifest, schema)

            try:
                identity = self.registry.allocate(domain, name)
            except RegistryValidationError as exc:
                raise LibraryImportError("Unable to reserve a permanent resource identity.") from exc
            manifest["id"] = identity.resource_id
            validate_manifest(manifest, schema)

            manifest_name = f"{identity.resource_id}.json"
            manifest_fd = _open_directory(self.manifest_root)
            temporary_manifest: Path | None = None
            try:
                fd, temp_manifest_name = tempfile.mkstemp(prefix=".arena-manifest-", dir=self.manifest_root)
                temporary_manifest = Path(temp_manifest_name)
                payload = (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
                if len(payload) > MAX_MANIFEST_BYTES:
                    raise LibraryImportError("Generated manifest exceeds the CORE size limit.")
                with os.fdopen(fd, "wb") as output:
                    os.fchmod(output.fileno(), 0o600)
                    output.write(payload)
                    output.flush()
                    os.fsync(output.fileno())
                try:
                    os.link(temporary_manifest.name, manifest_name, src_dir_fd=manifest_fd, dst_dir_fd=manifest_fd, follow_symlinks=False)
                except FileExistsError as exc:
                    raise ImportConflictError("Manifest already exists; it was not overwritten.") from exc
                os.fsync(manifest_fd)
            finally:
                os.close(manifest_fd)
                if temporary_manifest is not None:
                    try:
                        temporary_manifest.unlink(missing_ok=True)
                    except OSError:
                        pass

            # Strict read-back proves that the exact persisted manifest is loadable.
            persisted = _read_json_object(self.manifest_root / manifest_name, limit=MAX_MANIFEST_BYTES, label="manifest")
            validate_manifest(persisted, schema)
            registered = self.registry.get(identity.resource_id)
            if registered is None or (
                registered.domain != domain or registered.name != name or registered.status != "draft"
            ):
                raise LibraryImportError("Persisted manifest and registry identity do not agree.")

            return ImportReceipt(
                resource_id=identity.resource_id,
                status="draft",
                sha256=hexdigest,
                size_bytes=copied,
                manifest_name=manifest_name,
            )
        except OSError as exc:
            raise LibraryImportError("A filesystem operation failed during import.") from exc
        finally:
            if source_fd >= 0:
                os.close(source_fd)
            if temporary_path is not None:
                try:
                    temporary_path.unlink(missing_ok=True)
                except OSError:
                    pass
