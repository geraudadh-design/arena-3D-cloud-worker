"""Run one owner-authorized Google Drive → ephemeral TEST-library import.

All identifiers and expected fingerprints are read from GitHub Actions secrets.
No file bytes, Drive IDs, hashes, or resource IDs are printed or uploaded.
"""
from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

from arena_worker.drive_library_import import import_drive_file_to_test_library
from arena_worker.drive_readonly import GoogleDriveReadOnly
from arena_worker.google_oauth import GoogleOAuthRefreshTokenProvider
from arena_worker.library_import import LibraryImporter
from arena_worker.library_registry import LibraryRegistry


def required_secret(name: str) -> str:
    value = os.environ.get(name, "")
    if not value.strip():
        raise SystemExit(f"Required GitHub Actions secret is missing: {name}")
    return value.strip()


def main() -> None:
    file_id = required_secret("ARENA_GOOGLE_DRIVE_PILOT_FILE_ID")
    expected_size_raw = required_secret("ARENA_GOOGLE_DRIVE_PILOT_SIZE_BYTES")
    expected_sha256 = required_secret("ARENA_GOOGLE_DRIVE_PILOT_SHA256").lower()

    if not expected_size_raw.isdecimal() or int(expected_size_raw) < 1:
        raise SystemExit("Pilot expected-size secret must be a positive decimal integer.")
    if re.fullmatch(r"[0-9a-f]{64}", expected_sha256) is None:
        raise SystemExit("Pilot expected-SHA256 secret must be 64 lowercase hexadecimal characters.")

    runner_temp = Path(required_secret("RUNNER_TEMP"))
    if not runner_temp.is_dir() or runner_temp.is_symlink():
        raise SystemExit("GitHub runner temporary directory is unavailable.")

    repository_root = Path(__file__).resolve().parents[1]
    schema_path = repository_root / "schemas" / "library-entry-v1.schema.json"

    with tempfile.TemporaryDirectory(prefix="arena-drive-test-import-", dir=runner_temp) as work:
        root = Path(work)
        staging = root / "staging"
        artifacts = root / "artifacts"
        manifests = root / "manifests"
        for directory in (staging, artifacts, manifests):
            directory.mkdir(mode=0o700)

        registry = LibraryRegistry(root / "registry.sqlite3")
        importer = LibraryImporter(
            environment="test",
            artifact_root=artifacts,
            manifest_root=manifests,
            schema_path=schema_path,
            registry=registry,
        )
        oauth = GoogleOAuthRefreshTokenProvider()
        drive = GoogleDriveReadOnly(
            environment="test",
            token_provider=oauth,
        )

        receipt = import_drive_file_to_test_library(
            drive=drive,
            importer=importer,
            file_id=file_id,
            expected_size_bytes=int(expected_size_raw),
            expected_sha256=expected_sha256,
            staging_root=staging,
            domain="asset",
            resource_name="ARENA 001 Homme urbain — TEST pilot",
            description="Owner-authorized Drive intake test; rights and provenance remain unreviewed.",
        )

        if receipt.status != "draft" or receipt.sha256 != expected_sha256:
            raise SystemExit("TEST import receipt failed its final integrity/status check.")

        print("DRIVE_TO_TEST_IMPORT=SUCCESS")
        print("IMPORT_STATUS=DRAFT")
        print("RIGHTS_STATUS=UNKNOWN")
        print("PROVENANCE_STATUS=UNKNOWN")
        print("STORAGE=EPHEMERAL_GITHUB_RUNNER")
        print("DRIVE_OPERATIONS=READ_ONLY")


if __name__ == "__main__":
    main()
