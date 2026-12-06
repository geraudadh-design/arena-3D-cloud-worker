"""Recoverable, read-only manifest-backed ARENA catalogue."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import stat
from typing import Any

from .library_lifecycle_transition import LibraryLifecycleTransitions
from .library_manifest import ManifestValidationError, load_manifest
from .library_registry import LibraryRegistry


@dataclass(frozen=True)
class CatalogueEntry:
    """Validated manifest metadata exposed to catalogue callers."""

    resource_id: str
    domain: str
    name: str
    version: str
    status: str
    format: str
    tags: tuple[str, ...]
    compatibility: tuple[tuple[str, str], ...]
    dependencies: tuple[str, ...]


class LibraryCatalog:
    """Search manifests only after lifecycle recovery and registry consistency checks.

    The explicit SQLite registry is the journal authority. Every search first
    recovers pending lifecycle operations, then holds a SQLite write reservation
    while reading manifests so a concurrent transition cannot create a new
    pending journal between the recovery check and catalogue snapshot.

    A blocked journal, unresolved pending operation, invalid manifest, duplicate
    ID, or manifest/registry mismatch fails the entire query closed. No asset
    binary or storage locator is opened or resolved.
    """

    def __init__(
        self,
        manifest_directory: str | Path,
        schema_path: str | Path,
        registry: LibraryRegistry,
    ):
        if not isinstance(registry, LibraryRegistry):
            raise ManifestValidationError("A LibraryRegistry is required for lifecycle-safe catalogue access.")
        self.manifest_directory = Path(manifest_directory)
        self.schema_path = Path(schema_path)
        self.registry = registry
        self.lifecycle_transitions = LibraryLifecycleTransitions(registry)
        # Construction is the library-catalogue startup boundary: recover and
        # validate the initial snapshot before exposing the catalogue object.
        self._load_entries()

    def _load_entries(self) -> tuple[dict[str, Any], ...]:
        try:
            directory_stat = self.manifest_directory.lstat()
        except OSError as exc:
            raise ManifestValidationError("Manifest directory does not exist.") from exc
        if stat.S_ISLNK(directory_stat.st_mode) or not stat.S_ISDIR(directory_stat.st_mode):
            raise ManifestValidationError("Manifest directory must be a real, non-symlink directory.")

        # Retry a bounded number of times if a transition wins the race between
        # recovery and acquiring the SQLite reservation. Never read through it.
        for _attempt in range(3):
            self.lifecycle_transitions.recover_pending(allowed_manifest_directory=self.manifest_directory)
            with self.registry._connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                unresolved = connection.execute(
                    "SELECT state, operation_id FROM library_lifecycle_journal "
                    "WHERE state IN ('pending', 'blocked') ORDER BY created_at, operation_id"
                ).fetchall()
                blocked = [row for row in unresolved if row["state"] == "blocked"]
                pending = [row for row in unresolved if row["state"] == "pending"]
                if blocked:
                    connection.rollback()
                    raise ManifestValidationError(
                        "Catalogue blocked by an unresolved lifecycle journal entry."
                    )
                if pending:
                    connection.rollback()
                    continue

                manifests: list[dict[str, Any]] = []
                seen_ids: set[str] = set()
                for path in sorted(self.manifest_directory.glob("*.json")):
                    manifest = load_manifest(path, self.schema_path)
                    resource_id = manifest["id"]
                    if resource_id in seen_ids:
                        raise ManifestValidationError(
                            f"Duplicate resource ID in catalogue: {resource_id}"
                        )
                    seen_ids.add(resource_id)

                    row = connection.execute(
                        "SELECT domain, name, status FROM library_resources WHERE resource_id = ?",
                        (resource_id,),
                    ).fetchone()
                    if row is None or (
                        row["domain"] != manifest["domain"]
                        or row["name"] != manifest["name"].strip()
                        or row["status"] != manifest["status"]
                    ):
                        raise ManifestValidationError(
                            f"Manifest and SQLite registry disagree for resource: {resource_id}"
                        )
                    manifests.append(manifest)
                connection.commit()
                return tuple(manifests)

        raise ManifestValidationError(
            "Catalogue could not obtain a stable lifecycle-recovered snapshot."
        )

    def search(
        self,
        *,
        query: str | None = None,
        domain: str | None = None,
        status: str | None = None,
        asset_format: str | None = None,
        tag: str | None = None,
        application: str | None = None,
        dependency_id: str | None = None,
        limit: int = 100,
    ) -> tuple[CatalogueEntry, ...]:
        """Filter recovered manifest metadata; never resolve storage locators."""
        if query is not None and not isinstance(query, str):
            raise ManifestValidationError("Catalogue query must be text.")
        if domain is not None and not isinstance(domain, str):
            raise ManifestValidationError("Domain filter must be text.")
        if status is not None and not isinstance(status, str):
            raise ManifestValidationError("Status filter must be text.")
        if asset_format is not None and not isinstance(asset_format, str):
            raise ManifestValidationError("Format filter must be text.")
        if tag is not None and not isinstance(tag, str):
            raise ManifestValidationError("Tag filter must be text.")
        if application is not None and not isinstance(application, str):
            raise ManifestValidationError("Application filter must be text.")
        if dependency_id is not None and not isinstance(dependency_id, str):
            raise ManifestValidationError("Dependency filter must be text.")
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 500:
            raise ManifestValidationError("Catalogue limit must be an integer from 1 to 500.")

        needle = query.strip().casefold() if query is not None else ""
        results: list[CatalogueEntry] = []
        for manifest in self._load_entries():
            if domain is not None and manifest["domain"] != domain:
                continue
            if status is not None and manifest["status"] != status:
                continue
            if asset_format is not None and manifest["asset"]["format"].casefold() != asset_format.casefold():
                continue
            tags = tuple(manifest["tags"])
            if tag is not None and tag.casefold() not in {item.casefold() for item in tags}:
                continue
            compatibility = tuple(
                (item["application"], item["version_range"])
                for item in manifest["compatibility"]
            )
            if application is not None and application.casefold() not in {
                item[0].casefold() for item in compatibility
            }:
                continue
            dependencies = tuple(
                item["resource_id"] for item in manifest["dependencies"]
            )
            if dependency_id is not None and dependency_id not in dependencies:
                continue
            if needle and not any(
                needle in value.casefold()
                for value in (manifest["id"], manifest["name"], *tags, manifest["asset"]["format"])
            ):
                continue

            results.append(
                CatalogueEntry(
                    resource_id=manifest["id"],
                    domain=manifest["domain"],
                    name=manifest["name"],
                    version=manifest["version"],
                    status=manifest["status"],
                    format=manifest["asset"]["format"],
                    tags=tags,
                    compatibility=compatibility,
                    dependencies=dependencies,
                )
            )

        results.sort(key=lambda item: (item.domain, item.resource_id))
        return tuple(results[:limit])
