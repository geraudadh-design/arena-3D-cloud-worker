#!/usr/bin/env python3
"""Run the ARENA Stage 12 one-file Drive pilot in an ephemeral TEST workspace.\n\nThe runner deliberately exports metadata evidence only; the asset bytes are\ndiscarded with the hosted runner and are never published as a repository artifact.\n"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena_worker.library_catalog import LibraryCatalog
from arena_worker.library_import import LibraryImporter
from arena_worker.library_registry import LibraryRegistry

EXPECTED_NAME = "ARENA_001_HOMME_URBAIN.blend"
EXPECTED_SIZE = 41_691_816
EXPECTED_SHA256 = "102caae8625055910a6ad5d3cba8bd556e03e632811708dfe31687d11b2f304c"
DRIVE_REFERENCE = "https://drive.google.com/file/d/1MFuOIh00ob2vuQQy_HK-kB5TKSm0JFik/view"


def sha256_file(path: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            size += len(chunk)
            digest.update(chunk)
    return size, digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--workspace", required=True, type=Path)
    args = parser.parse_args()

    source = args.source.resolve(strict=True)
    workspace = args.workspace.resolve()
    if source.name != EXPECTED_NAME or not source.is_file() or source.is_symlink():
        raise SystemExit("FAIL: source filename/type does not match the approved pilot.")
    size, digest = sha256_file(source)
    if size != EXPECTED_SIZE or digest != EXPECTED_SHA256:
        raise SystemExit(
            f"FAIL: source integrity mismatch (size={size}, sha256={digest}); no import attempted."
        )

    artifacts = workspace / "artifacts"
    manifests = workspace / "manifests"
    artifacts.mkdir(parents=True, exist_ok=False)
    manifests.mkdir(parents=True, exist_ok=False)
    registry_path = workspace / "registry.sqlite3"
    registry = LibraryRegistry(registry_path)
    importer = LibraryImporter(
        environment="test",
        artifact_root=artifacts,
        manifest_root=manifests,
        schema_path=ROOT / "schemas" / "library-entry-v1.schema.json",
        registry=registry,
        max_size_bytes=100 * 1024 * 1024,
        chunk_size=1024 * 1024,
    )

    receipt = importer.import_file(
        source,
        domain="asset",
        name="Homme urbain — personnage 3D riggé",
        version="1.0.0",
        description=(
            "Personnage 3D Blender. Le rapport d'inspection fourni indique une "
            "géométrie maillée, une armature, des matériaux et des textures intégrées. "
            "Import initial en brouillon ; validation artistique et droits non établis."
        ),
        source_type="user_supplied",
        source_reference=DRIVE_REFERENCE,
        rights_status="unknown",
        compatibility=[{"application": "Blender", "version_range": "4.0.2"}],
        dependencies=[],
        tags=["character", "human", "rigged", "blender", "pilot"],
    )

    expected_locator = f"sha256/{digest[:2]}/{digest}.blend"
    stored_blob = artifacts / expected_locator
    stored_size, stored_digest = sha256_file(stored_blob)
    if stored_size != EXPECTED_SIZE or stored_digest != EXPECTED_SHA256:
        raise SystemExit("FAIL: stored immutable object failed independent read-back.")

    manifest_path = manifests / receipt.manifest_name
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest["status"] != "draft" or manifest["licensing"]["rights_status"] != "unknown":
        raise SystemExit("FAIL: manifest lifecycle or rights state is not conservative.")
    if manifest["asset"]["sha256"] != EXPECTED_SHA256 or manifest["asset"]["size_bytes"] != EXPECTED_SIZE:
        raise SystemExit("FAIL: manifest digest/size mismatch.")

    catalog = LibraryCatalog(manifests, ROOT / "schemas" / "library-entry-v1.schema.json", registry)
    entries = catalog.search(query="Homme urbain", domain="asset", status="draft", asset_format="blend")
    if len(entries) != 1 or entries[0].resource_id != receipt.resource_id:
        raise SystemExit("FAIL: imported draft is not uniquely visible in the TEST catalogue.")

    report = {
        "result": "passed",
        "environment": "test",
        "persistence": "ephemeral_github_actions_runner",
        "resource_id": receipt.resource_id,
        "status": receipt.status,
        "manifest_name": receipt.manifest_name,
        "source_filename": EXPECTED_NAME,
        "source_size_bytes": size,
        "source_sha256": digest,
        "stored_size_bytes": stored_size,
        "stored_sha256": stored_digest,
        "catalogue_entries": len(entries),
        "rights_status": "unknown",
        "production_access": False,
        "drive_or_gateway_writes": False,
        "binary_included_in_report_artifact": False,
        "note": (
            "This run proves the TEST importer and catalogue path. The GitHub-hosted "
            "runner is ephemeral; the binary is not persisted after the job. "
            "No production library or durable remote artifact store is created."
        ),
    }
    report_path = workspace / "stage12-import-report.json"
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    print(f"MANIFEST_PATH={manifest_path}")
    print(f"REPORT_PATH={report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
