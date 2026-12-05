# ARENA Library System — CORE V1

**Status:** initial architecture specification  
**Scope:** metadata contract and governance only. This change does not connect to Drive, move assets, or change production.

## 1. Purpose

CORE is the common contract used by every ARENA library. It makes each reusable resource identifiable, versioned, traceable, verifiable, and searchable without relying on its filename or folder location.

Google Drive remains the private source of truth for binary assets. The public worker repository stores schemas, code, tests, and non-sensitive examples only.

## 2. Library domains

| Domain | Prefix | Purpose |
|---|---|---|
| Asset | AST | General reusable source assets and 3D objects |
| Material | MAT | Materials, shaders, and texture sets |
| Rig | RIG | Armatures, controls, and rig definitions |
| Scene | SCN | Environments and scene compositions |
| Template | TPL | Reusable project structures |
| Preset | PRE | Render, camera, color, and quality settings |
| Audio | AUD | Music, sound effects, and voice assets |
| Image | IMG | Still images and graphic resources |
| Video | VID | Video resources and clips |

A resource belongs to exactly one primary domain. A domain-specific extension may add metadata later, but must not redefine CORE fields.

## 3. Stable identity and versions

- Every resource receives one immutable ID: `<PREFIX>-<6 digit sequence>`, e.g. `MAT-000042`.
- IDs are never reused, even after an item is retired.
- A resource's semantic version follows MAJOR.MINOR.PATCH.
- MAJOR: incompatible metadata or resource change.
- MINOR: backward-compatible capability or content addition.
- PATCH: correction that does not change the advertised interface.
- A new binary revision creates a new resource version; it does not silently overwrite the previous binary.
- The resource ID identifies the logical resource; the version identifies a specific revision.

## 4. Lifecycle

Allowed states:

- `draft`: registered but not yet validated; not production-eligible.
- `validated`: required checks passed; may be selected when compatibility matches.
- `deprecated`: retained for existing projects, not selected for new work by default.
- `quarantined`: integrity, safety, licensing, or compatibility concern; blocked from use.

Only a validation process may move an item to `validated`. A failed integrity check must move it to `quarantined` or keep it out of the validated catalogue. Never infer validation from the presence of a file.

## 5. Integrity and storage

Each binary revision records:
- original filename (display metadata only);
- media type and file format;
- byte size;
- SHA-256 digest;
- an opaque storage reference.

The storage reference is an internal locator, not a public URL. Drive file IDs, folder IDs, credentials, signed URLs, and private paths must never appear in public repository examples, logs, or documentation. The worker must verify the downloaded byte count and SHA-256 before opening a resource.

CORE does not authorize rename, move, delete, overwrite, upload, or publication. Those operations require separate capability design and explicit approval.

## 6. Dependencies and compatibility

Dependencies refer to other resource IDs and may specify a version constraint. A resource is not production-ready if a required dependency is missing, quarantined, or incompatible.

Compatibility records identify the application and supported version range. For Blender resources, record the supported Blender range explicitly; do not assume compatibility from the file extension alone.

## 7. Provenance and licensing

Every entry records who/what supplied it, when it was registered, and the applicable license or rights status. Unknown rights are represented as `unknown`, not guessed. Items with unresolved rights must not be used in public/commercial outputs until reviewed.

## 8. Validation record

Validation is evidence, not a manually asserted label. Record:
- validator name and version;
- UTC validation timestamp;
- result;
- named checks and outcomes;
- optional report reference (opaque, private locator).

At minimum, binary validation checks file presence, byte size, SHA-256, and metadata/schema validity. Domain-specific validators are added by each library.

## 9. Catalogue and indexing

The catalogue is a derived index of metadata. It is rebuildable from authoritative manifests and must not become the only copy of asset metadata. Search should support ID, name, domain, tags, status, format, compatibility, and dependency references. The initial SQLite-backed catalogue search supports exact ID, case-insensitive name substring, domain, status, and a bounded result limit. It is read-only and searches registry metadata only; it does not resolve or download binary assets. The standard-library manifest loader validates JSON entries against the CORE V1 schema subset and checks that the ID prefix matches the declared domain. It reads only the manifest and schema files; the storage locator is treated as opaque text and is never opened. The manifest-backed catalogue scans an explicitly supplied manifest directory and filters validated entries by ID/name/tag/format, domain, status, application compatibility, and dependency ID. Invalid manifests and duplicate IDs fail closed rather than disappearing silently. No binary asset is opened or resolved.

The initial local validation engine accepts an explicit local file path and checks regular-file presence, byte size, SHA-256, extension/format, usage-rights status, and required dependency presence, lifecycle state, and supported SemVer constraints. It does not resolve the storage locator, access Drive, modify the file, or change the manifest lifecycle state. Supported dependency constraints are exact SemVer, `>=`, `<=`, `>`, `<`, and `*`; unsupported constraints fail closed.

The Blender-specific header validator reads only the fixed 12-byte `.blend` header. It checks the `BLENDER` signature, pointer width, byte order, embedded Blender major/minor version, and declared compatibility expression (`X.Y.x`, exact `X.Y.Z`, or comma-separated comparisons). It never launches Blender or loads a project, so it does not execute embedded scripts or inspect scene internals.

## 10. Safety rules

1. Never overwrite an existing source asset.
2. Never treat a filename as identity.
3. Never trust caller-supplied storage folder IDs.
4. Never open a binary before integrity verification.
5. Never use draft, quarantined, or incompatible resources in an approved production job.
6. Keep private storage references and secrets out of Git.
7. Keep Drive operations read-only until separately authorized.
8. Preserve old revisions for traceability; retirement is a state change, not silent deletion.

## 11. Initial implementation sequence

1. Publish and test this metadata schema.
2. Add an ID allocator that checks collisions and never reuses IDs.
3. Add read-only registry catalogue search, a schema-driven standard-library manifest loader, and manifest-backed catalogue filters.
4. Add read-only Drive metadata resolution behind the existing TEST gateway boundary.
5. Add domain-specific validation, beginning with generic assets and Blender resources.
6. Add controlled staging writes only after explicit approval and a separate security review.

## 12. Non-goals for CORE V1

- No asset upload/download implementation.
- No Drive folder creation or migration.
- No production credentials or endpoints.
- No auto-publication.
- No automatic deletion or cleanup.
- No Blender asset processing.


The validation dispatcher runs the generic CORE checks first and, for `blend` resources, automatically invokes the Blender header validator using only compatibility ranges declared for the Blender application in the manifest. Eligibility requires both layers to pass. Other formats currently receive CORE checks only; they are not treated as format-specifically validated. The dispatcher is read-only and does not change manifest lifecycle state.


### Domain declaration policies (V1)

The dispatcher also applies conservative declaration profiles for material, rig, scene, template, and preset resources. Material, rig, scene, and template entries currently accept `.blend` only and must declare a non-empty Blender compatibility range. Presets accept `.blend` or `.json`; `.blend` presets also require a Blender compatibility range. These checks validate the declared domain, format, and application metadata only. They do not inspect Blender materials, armatures, scene contents, template internals, or preset semantics. A `.blend` resource must additionally pass the 12-byte header validator. Unsupported domain formats fail closed; domains without a V1 profile continue to receive CORE checks only.

The preset `.json` path now has a bounded strict parser: it accepts UTF-8 JSON objects up to 4 MiB, rejects duplicate keys, non-standard numeric constants, invalid UTF-8, malformed JSON, and non-object roots. It never executes content or changes the file. This validates JSON syntax and basic shape only; it does not yet validate application-specific preset settings or prove that a preset produces a correct render.


## 13. CORE manifest and lifecycle hardening — Stage 7

The standard-library manifest loader now rejects duplicate JSON object keys and
non-standard numeric constants, requires an object root, and reads manifests
and schemas through bounded regular-file reads. Symlinked inputs, files above
the configured limits (1 MiB for a manifest and 512 KiB for a schema), and
files that change size or identity during the read fail closed. Date-time
fields must use an RFC 3339-style timestamp with an explicit UTC offset.
The V1 schema-subset validator also enforces array item bounds and numeric
maximums when those constraints are declared.

Lifecycle readiness remains deliberately read-only. It verifies manifest and
registry identity/status agreement, validation results, domain declaration,
and signed Blender evidence where required. A ready result is only a
proposal to move a resource from draft to validated; it does not update SQLite
or rewrite a manifest. CORE V1 does not yet provide a cross-store atomic commit
for the manifest and registry, so callers must not treat readiness as a
completed lifecycle transition. Production use remains blocked until a
separately reviewed persistence workflow can update both authoritative
records consistently. Invalid non-object lifecycle input is reported as
blocked rather than causing an attribute error.


## 14. Journaled lifecycle transition — Stage 8

The lifecycle writer adds a SQLite intent journal for the controlled
`draft` to `validated` transition. It checks a caller-supplied SHA-256 of
the manifest captured when readiness was evaluated, verifies the manifest
and registry still identify the same draft resource, and refuses a second
pending transition for the same resource.

The writer records the intended manifest content and its before/after hashes
in SQLite before replacing the manifest. The replacement uses a temporary
file in the same directory, flushes and fsyncs the file, uses `os.replace`,
and fsyncs the containing directory where supported. SQLite is finalized
after the manifest replacement. A crash between these stores can therefore
leave a pending journal entry, but it does not silently erase the intent.

Recovery is idempotent for the two journaled file states:
- If the manifest still matches the recorded old hash, recovery writes the
  journaled new content and then finalizes the registry.
- If the manifest already matches the recorded new hash, recovery only
  finalizes the registry.
- If the manifest matches neither hash, or the journal target hash is invalid,
  recovery marks the operation blocked and does not overwrite the unexpected
  file.

The journal is an intent/recovery protocol, not a distributed transaction:
SQLite and the filesystem cannot be committed atomically together. A pending
or blocked journal must be treated as not production-ready. Recovery must run
before lifecycle-dependent catalogue use, and callers must continue to
revalidate resource bytes and evidence at the point of use. This stage does
not integrate Drive, change production storage, or publish assets.


## 15. Lifecycle recovery at catalogue boundary — Stage 9

The manifest-backed catalogue now requires an explicit `LibraryRegistry`
instance. The registry is also the SQLite journal authority; a catalogue
cannot be constructed in an unjournaled compatibility mode.

Before each search, the catalogue invokes idempotent recovery. It then obtains
a SQLite `BEGIN IMMEDIATE` reservation, checks that no journal entry remains
pending or blocked, and holds that reservation while reading the manifest
snapshot. This prevents a concurrent lifecycle writer from inserting a new
pending transition between recovery and the catalogue read. A bounded retry
handles the case where a writer wins the race before the reservation is
acquired.

Every manifest must also match its SQLite resource identity, domain, name,
and lifecycle status. A blocked journal, unresolved pending operation,
duplicate ID, invalid manifest, or registry mismatch fails the complete
catalogue query closed; the catalogue does not silently return a partial
result. Recovery can update the manifest and SQLite lifecycle status as part
of its journal protocol, but it never touches binary assets, storage locators,
Drive, or production services.

Catalogue construction is the library-catalogue startup boundary:
it performs recovery and validates an initial snapshot before returning the
catalogue object. Every later search repeats recovery and consistency checks.

Recovery invoked by the catalogue is confined to regular manifest files
directly inside its configured, non-symlink manifest directory. Journal entries
whose paths escape that directory are blocked without writing to the target.
Recovery also checks that the before-state manifest and journal target identify
the journaled resource and represent the expected `draft` to `validated`
transition.

The SQLite `BEGIN IMMEDIATE` reservation serializes cooperating catalogue and
lifecycle-writer instances that share the same SQLite database file, including
across processes. It does not coordinate clients using independent database
copies or storage replicas. Filesystem actors that bypass this protocol can
still race or modify manifests; callers must revalidate asset bytes and
evidence at point of use.
