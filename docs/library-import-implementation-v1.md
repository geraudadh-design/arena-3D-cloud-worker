# ARENA Library Importer Implementation V1

**Status:** Stage 11 accepted on commit `264c8a2`; TEST-only local import, CI green.

## Code

- `src/arena_worker/library_import.py` implements `LibraryImporter`.
- `tests/test_library_import.py` covers the first import acceptance cases.
- The existing `LocalTestStorage` remains read-only; import writes are isolated in this dedicated importer.
- No Drive, Gateway, Apps Script, or production adapter is referenced.

## Import behavior

The importer requires an explicit `environment="test"`, a permanent `LibraryRegistry`, separate existing artifact and manifest roots, and an explicit CORE schema path. It accepts one regular local file with a reviewed extension and a bounded size.

The importer streams the source in bounded chunks, calculates SHA-256, and publishes the blob under `sha256/<prefix>/<digest>.<extension>` using create-if-absent hard-link semantics. If that key already exists, its contents are read back and verified before reuse. It then reserves a permanent ID, writes a schema-validated CORE manifest with `status="draft"`, and performs a strict read-back and registry consistency check.

The import receipt contains only the resource ID, draft status, SHA-256, byte count, and manifest filename. It does not expose the private storage locator or absolute paths.

## Safety boundaries

- Production and missing environment values are rejected.
- Artifact and manifest roots must be real, existing, separate, non-nested directories.
- Source, destination roots, and object path components reject symlinks.
- No overwrite, delete, move, rename, archive extraction, or content execution is provided.
- Rights and provenance default to `unknown`; the importer never guesses ownership or license.
- No validation evidence is fabricated and no lifecycle promotion is invoked.
- Cross-store failures can leave an immutable orphan blob or a permanently reserved draft ID; automatic deletion or identity reuse is forbidden.

## Verified test coverage

Tests cover successful draft import, digest and manifest contents, content-addressed reuse, production rejection, symlink and non-regular source rejection, empty and oversized source rejection, extension and metadata validation, invalid nested metadata, duplicate tags, corrupted pre-existing object rejection, manifest collision without overwrite, receipt privacy, and destination-root separation.

CI passed on the exact implementation head `264c8a2` for both push and pull-request events. The Worker CI passed Python safety tests, Blender 5.0.1 installation, and the headless synthetic render. The Blender Inspector workflow passed fixture generation, digest-pinned image build, read-only mount preparation, and restricted inspector execution. Stage 11 is complete. This does not authorize production operations.
