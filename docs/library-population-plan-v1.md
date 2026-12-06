# ARENA Library Population Plan V1

**Status:** Stage 12 preparation only. No real asset has been imported by this plan.
**Boundary:** TEST-only local artifact and manifest roots. No Drive, Apps Script Gateway, production storage, or publication.

## 1. Objective

Populate the first useful ARENA library entries without weakening CORE identity, integrity, licensing, compatibility, or lifecycle rules. Stage 12 begins with a small, auditable pilot rather than a bulk import.

A successful import creates a permanent ID and a `draft` manifest. It does not mean the resource is validated or approved for commercial use.

## 2. Preconditions

Before the first real import:

1. Stage 11 importer and its complete CI acceptance must remain green on the branch head.
2. The operator must configure dedicated TEST artifact, manifest, and SQLite registry locations. These must not overlap production folders or the existing production Gateway.
3. The source file must be explicitly supplied by the user/operator and its origin recorded.
4. Rights must be evidenced. If ownership, license, or permission cannot be established, record `unknown`; the item remains blocked from commercial/production use.
5. The resource domain, name, version, compatibility, dependencies, tags, and intended use must be reviewed before import.
6. The file must pass the relevant local integrity and format-specific checks before any lifecycle readiness decision.

No second Apps Script project currently exists for TEST. Do not point the TEST importer or worker at the only deployed production Gateway. A separate TEST Gateway requires a genuinely isolated Apps Script project, independent Script Properties and token, separate Drive roots, and a distinct endpoint; that is outside this stage's local pilot.

## 3. Pilot strategy

Import one resource at a time. Prefer a small, low-risk, non-executable resource with clear provenance and rights. Do not begin with a large scene, archive, unknown third-party project, or batch.

For every candidate, record:

- original filename and byte size;
- source owner/creator and where it came from;
- explicit permission/license and evidence reference, or `unknown`;
- intended CORE domain and descriptive name;
- semantic version;
- actual format and media type;
- supported application/version range, where applicable;
- required dependencies and their resource IDs;
- tags describing function and intended use;
- reason the resource is useful to ARENA.

Do not infer rights from a website download button, filename, file extension, or the fact that a file is publicly accessible.

## 4. Import and verification sequence

1. Review the candidate metadata and rights before importing.
2. Compute and record a source-side SHA-256 for the intake record.
3. Run `LibraryImporter` with explicit `environment="test"` and the dedicated TEST paths.
4. Confirm the receipt reports the expected domain-specific ID, `draft` status, byte count, and digest.
5. Confirm the content-addressed artifact exists and independently verify its byte count and SHA-256.
6. Construct the manifest-backed catalogue and confirm exactly the expected draft entry is visible.
7. Run generic CORE validation and only the domain/format-specific validators actually supported by V1.
8. Preserve validator output and compatibility evidence. Unsupported semantic checks must be reported as unsupported, not treated as passed.
9. Do not promote to `validated` as part of import. Lifecycle readiness and any transition require a separate explicit review.

## 5. Validation limits to disclose

- The Blender header validator reads only the fixed 12-byte `.blend` header; it does not inspect scene contents.
- The secure Blender inspector workflow validates its synthetic fixture and restricted execution boundary; it does not certify arbitrary imported projects or prove their artistic/semantic correctness.
- A JSON preset parser verifies bounded JSON syntax and object shape, not that the settings produce a correct render.
- Extension and MIME type are hints, not proof of file safety or compatibility.
- Unknown or restricted rights are not commercially eligible.
- A `draft` resource is not production-ready, even when its hash and manifest are correct.

## 6. Failure and recovery rules

- Never overwrite a content-addressed object or manifest.
- Never delete an orphan artifact automatically.
- Never recycle an allocated ID.
- If an ID is reserved without a manifest, stop and record the incomplete import for explicit reconciliation.
- If a manifest exists but read-back failed, reconstruct the catalogue and verify registry/manifest agreement before retrying.
- If bytes, hash, registry state, rights, or compatibility disagree, stop and quarantine/block the candidate; do not silently repair or promote it.
- Do not batch-import until the single-item workflow has been exercised and reviewed.

## 7. Stage 12 acceptance criteria

Stage 12's first pilot is accepted only when:

- at least one explicitly approved source is imported into the isolated TEST roots;
- provenance and rights are evidenced or conservatively marked unknown;
- immutable artifact size and SHA-256 match the source;
- manifest schema and registry identity/status agree;
- the catalogue exposes the entry as `draft` without opening the binary;
- applicable validators produce recorded, reproducible results;
- unsupported checks and remaining risks are clearly stated;
- no production Gateway, Drive, publication, overwrite, or deletion operation occurred.

The pilot does not authorize bulk population or production rollout. Scale-up requires a separate review of the first resource and the operational isolation boundary.

## 8. Explicit non-goals

This plan does not import any resource, create TEST folders automatically, call Drive or Apps Script, create a TEST Gateway, promote a resource, change production, or authorize publication.
