"""TEST-only bridge from a read-only Drive download into the CORE draft importer.

The source is staged ephemerally, checked against an owner-approved SHA-256 and
size, then copied by LibraryImporter into its isolated TEST artifact store.
No Drive write operation exists in this bridge.
"""
from __future__ import annotations

import hashlib
import re
import tempfile
from pathlib import Path
from typing import Any

from .drive_readonly import GoogleDriveReadOnly, DriveReadError
from .library_import import LibraryImporter, LibraryImportError, ImportConfigurationError


_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class DriveImportBridgeError(RuntimeError):
    """Base class for fail-closed Drive-to-library import errors."""


class DriveImportVerificationError(DriveImportBridgeError):
    """Downloaded bytes do not match the independently approved identity."""


def import_drive_file_to_test_library(
    *,
    drive: GoogleDriveReadOnly,
    importer: LibraryImporter,
    file_id: str,
    expected_size_bytes: int,
    expected_sha256: str,
    staging_root: str | Path,
    domain: str,
    resource_name: str,
    **manifest_metadata: Any,
):
    """Verify one approved Drive object and import it as an unknown-rights draft.

    The staging directory must already exist. The temporary copy is removed
    after the importer has created its own content-addressed TEST copy.
    """
    if not isinstance(drive, GoogleDriveReadOnly):
        raise ImportConfigurationError("A GoogleDriveReadOnly client is required.")
    if not isinstance(importer, LibraryImporter) or importer.environment != "test":
        raise ImportConfigurationError("A TEST LibraryImporter is required.")
    if not isinstance(expected_size_bytes, int) or isinstance(expected_size_bytes, bool) or expected_size_bytes < 1:
        raise DriveImportVerificationError("An independently approved positive file size is required.")
    if not isinstance(expected_sha256, str) or not _SHA256.fullmatch(expected_sha256):
        raise DriveImportVerificationError("An independently approved lowercase SHA-256 is required.")
    if "rights_status" in manifest_metadata or "source_type" in manifest_metadata:
        raise DriveImportVerificationError(
            "This bridge keeps provenance and rights unknown until separately reviewed."
        )

    root = Path(staging_root).absolute()
    try:
        if root.is_symlink() or not root.is_dir():
            raise DriveImportVerificationError("Staging root must be an existing real directory.")
        with tempfile.TemporaryDirectory(prefix="arena-drive-test-", dir=root) as temporary:
            stage = Path(temporary)
            # Use a controlled suffix so untrusted Drive filenames cannot affect paths.
            metadata = drive.get_metadata(file_id)
            suffix = Path(metadata["name"]).suffix.lower()
            if suffix not in {
                ".blend", ".fbx", ".obj", ".mtl", ".gltf", ".glb",
                ".png", ".jpg", ".jpeg", ".exr", ".hdr",
                ".wav", ".mp3", ".ogg", ".flac",
                ".mp4", ".mov", ".webm", ".json",
            }:
                raise DriveImportVerificationError("Drive file extension is not in the importer allowlist.")
            staged_file = stage / f"source{suffix}"
            receipt = drive.download_to_path(file_id, staged_file)
            if receipt.size_bytes != expected_size_bytes:
                raise DriveImportVerificationError("Downloaded file size did not match the approved identity.")
            if receipt.sha256 != expected_sha256:
                raise DriveImportVerificationError("Downloaded file SHA-256 did not match the approved identity.")
            if metadata["size_bytes"] != expected_size_bytes:
                raise DriveImportVerificationError("Drive metadata size did not match the approved identity.")

            return importer.import_file(
                staged_file,
                domain=domain,
                name=resource_name,
                source_type="unknown",
                rights_status="unknown",
                **manifest_metadata,
            )
    except DriveImportBridgeError:
        raise
    except (DriveReadError, LibraryImportError):
        raise
