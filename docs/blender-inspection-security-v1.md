# ARENA Blender Resource Inspection — Security Boundary V1

**Status:** design gate; synthetic-fixture CI only; not authorization to inspect user-supplied projects.  
**Scope:** requirements for any future inspection of untrusted `.blend` files.  
**Current capability:** general library validation remains header-only. Raw `.blend` headers can be checked directly; recognized Zstandard/gzip-compressed files are explicitly deferred and remain ineligible until isolated inspection. A separate CI workflow builds a restricted container and opens only a generated synthetic Blender fixture. No user-supplied or production `.blend` file is opened.

## 1. Security objective

A Blender project is an untrusted input, even when its filename, manifest, source folder, or uploader appears familiar. A future inspector must not turn metadata validation into an uncontrolled execution or file-access path.

The objective is to extract only explicitly approved structural metadata while preventing project content from gaining access to credentials, network services, unrelated files, or production storage.

This document does not implement or authorize that execution.

## 2. Threat model

Treat all of the following as untrusted:
- the `.blend` file and every linked or packed resource;
- embedded Python scripts, drivers, handlers, expressions, and add-ons;
- external paths and library links declared by the project;
- filenames, manifests, compatibility declarations, and caller-supplied paths;
- malformed, oversized, truncated, or adversarial project data.

Potential impact includes code execution, filesystem disclosure or modification, network access, resource exhaustion, unsafe output paths, and contamination of later production jobs.

A valid SHA-256 digest proves byte identity, not safety. A valid 12-byte header proves only that the file begins with a recognized header, not that Blender can safely load it.

## 3. Required isolation boundary

Any future Blender process that opens an untrusted project must run in a disposable, isolated worker environment with all of these controls:

1. **No secrets:** no Drive tokens, gateway tokens, GitHub credentials, user home credentials, or production environment variables.
2. **No network:** outbound and inbound network access disabled at the operating-system or container boundary; application flags alone are insufficient.
3. **No production mounts:** no Drive sync folders, production directories, host home directory, or shared writable workspace mounted into the process.
4. **Minimal filesystem:** read-only input mount containing only the verified input and explicitly approved dependencies; separate empty temporary directory; separate report-output directory.
5. **No automatic script execution:** launch Blender with `--background` and `--disable-autoexec`; do not enable scripts, add-ons, drivers, or handlers as an inspection shortcut.
6. **Resource limits:** enforce process timeout, memory limit, CPU limit, file-size limit, and output-size limit outside Blender.
7. **Disposable identity:** run as an unprivileged account with no elevated capabilities; destroy the worker and temporary files after each job.
8. **Pinned runtime:** use a pinned, verified Blender build and record its exact version and binary provenance.
9. **Explicit input selection:** accept a local staged path created by the trusted worker, never a caller-supplied arbitrary filesystem path or storage locator.
10. **Output containment:** permit only a bounded machine-readable report in the designated output directory; reject symlinks and unexpected output files.

If the host cannot enforce these controls, the inspector must not open the project.

## 4. Staged processing contract

The future pipeline must remain ordered and fail closed:

1. Validate the manifest and declared rights.
2. Resolve the opaque locator only through an explicitly authorized storage adapter.
3. Stage bytes into an isolated temporary area without overwriting an existing file.
4. Verify exact byte size and SHA-256 before any Blender process starts.
5. Check the fixed 12-byte header and declared Blender compatibility when the file is uncompressed. Recognize Zstandard/gzip signatures but defer their version check to the isolated inspector; do not mark them eligible.
6. Apply configured size and resource limits.
7. Open the project only inside the disposable isolation boundary.
8. Extract only allowlisted metadata fields; do not execute project scripts or evaluate arbitrary expressions.
9. Validate the report against a strict schema and enforce output-size limits.
10. Destroy the worker; retain only the approved report and audit evidence.

Any failed step blocks later steps. A failure must not trigger a fallback to a less isolated execution path.

## 5. Initial metadata allowlist

A first inspector should be deliberately narrow. Candidate read-only fields include:
- Blender version reported by the opened file;
- scene names and counts;
- object names and object-type counts;
- collection names and counts;
- material names and counts;
- armature names and bone counts;
- image and linked-library reference counts, without resolving external paths.

Do not initially extract or evaluate:
- Python text blocks or script contents;
- drivers, handlers, expressions, or add-on code;
- arbitrary custom properties;
- external file contents;
- rendered images, simulations, or geometry generated by executing project logic.

The allowlist must be implemented as explicit field selection, not as a generic dump of Blender data structures.

## 6. Validation result semantics

Keep these results distinct:

- **HEADER_VALID:** raw fixed header and declared compatibility checks passed.
- **COMPRESSED_DEFERRED:** a supported compressed signature was recognized, but the header-only validator cannot establish the embedded Blender version; isolated inspection is required and eligibility remains false.
- **INTEGRITY_VALID:** staged byte size and SHA-256 match the manifest.
- **STRUCTURE_INSPECTED:** isolated Blender process opened the file and returned an allowlisted report.
- **DOMAIN_VALID:** required domain-specific structural rules passed.
- **PRODUCTION_ELIGIBLE:** all required checks, rights, dependencies, and compatibility rules passed.

No earlier result implies a later result. In particular, header validity must never be described as proof that a Blender project is safe or structurally correct.

## 7. Audit evidence

Every future inspection record should include:
- resource ID and version;
- input byte size and SHA-256;
- pinned Blender version and binary digest;
- inspector version and policy version;
- isolation profile identifier;
- start time, duration, and exit status;
- named checks and results;
- bounded report digest and opaque report locator.

Never include credentials, private storage URLs, full local paths, or arbitrary project content in logs.

## 8. Release gates

Do not implement or enable real project loading until all of the following are reviewed and tested:
- the isolation boundary is enforced by the runner, not merely documented in Python;
- tests demonstrate no network, no secret exposure, no production mounts, and no writes outside designated temporary/report locations;
- timeout and memory exhaustion tests fail closed;
- malformed and adversarial fixtures are included;
- the report schema and metadata allowlist are fixed and versioned;
- a separate review approves the exact execution environment.

Until those gates are met, the supported Blender validation remains header-only. Synthetic Blender rendering in CI tests the installed runtime; it is not evidence that untrusted projects can be safely opened.

## 9. Explicit non-authorizations

This design does not authorize Drive access, asset downloads, uploads, migrations, production access, automatic lifecycle changes, or publication. Each such capability requires its own scope and explicit approval.


## 10. Implemented policy gate (not a sandbox)

The initial Python policy gate is implemented in `arena_worker.library_isolation`. It accepts an `IsolationEvidence` attestation and blocks launch unless the evidence source is the trusted launcher and every required control is explicitly true: network disabled, secrets absent, production mounts absent, read-only input, unprivileged identity, disposable worker, enforced resource limits, verified pinned runtime, auto-execution disabled, and isolated report output.

This is a decision gate only. It does not enforce any operating-system control, create a container, inspect mounts, remove secrets, disable network access, or launch Blender. A caller-created or self-asserted evidence object is not proof of isolation. The future runner must generate this evidence only after independently enforcing and verifying the controls. Until that trusted runner exists, no real untrusted `.blend` file may be opened by the inspection feature.


## 11. Secure container command and CI execution

The active command builder is `arena_worker.library_blender_container_secure_v2`. It validates the staged input file, verifies its SHA-256, requires a single-link regular input file owned by the configured non-root UID/GID with read-only, non-executable permissions, checks the output directory ownership and write permissions, requires that directory to be empty, bounds CPU/memory/PID limits, and accepts only an immutable local image ID or a SHA-256 image reference. It returns an argv tuple and never invokes a shell or Docker itself.

The matching runtime recipe is `docker/blender-inspector/Dockerfile.secure`. It requires a digest-pinned Ubuntu base image, installs the exact Blender 5.0.1 package version, copies the inspector as a root-owned read-only file, pre-creates fixed mount points, and runs as UID/GID 10001.

The builder also rejects hard-linked inputs, writable or executable input modes, group/world-writable output directories, unsafe mount delimiters/control characters, and resource limits outside the configured safe ranges. The generated command requests:
- `--network none`, read-only container root, dropped Linux capabilities, and `no-new-privileges`;
- non-root UID/GID, PID/memory/CPU/file-descriptor limits, and a restricted `/tmp`;
- a read-only bind mount for the verified input and a separate writable report directory;
- Blender background mode, `--factory-startup`, `--disable-autoexec`, and `--python-exit-code 17`;
- only the baked entry point `/opt/arena/blender_inspect_secure.py`.

The CI runner `tests/run_blender_inspector_container.py` is the only current caller that launches Docker. It runs only against a synthetic fixture generated during the same CI job. The GitHub-hosted runner is disposable, and the workflow grants repository contents read permission only. This is useful integration evidence, but it is not a complete independent security review of the Docker daemon, host kernel, image provenance, or a production deployment. Never pass a real user project to this workflow or treat CI success as authorization to inspect arbitrary files.

## 12. Allowlisted metadata inspector (synthetic fixture only)

The in-container entry point is `src/arena_worker/blender_inspect_secure.py`. It accepts only the fixed `/input/project.blend` and `/output/report.json` paths, rejects symlinks and pre-existing reports, and recognizes raw Blender, Zstandard-compressed, and legacy gzip signatures. Blender opens the staged project with `use_scripts=False`.

The report contains only Blender version, scene/collection/object/material names and counts, object-type counts, armature names and bone counts, and image/linked-library counts. Lists are capped at 5,000 entries, names at 256 characters, and the report at 1 MiB. The inspector does not resolve linked files or expose external paths, custom properties, script text, drivers, or handlers.

The current CI workflow has successfully built the digest-pinned-base image and opened a generated synthetic scene inside the restricted container. It has not opened a real user project or any production asset. This test proves the synthetic end-to-end path works; it does not establish that every adversarial `.blend` file is safe to load.

## 13. Versioned report schema and validation

The exact output contract is defined in `schemas/blender-inspection-report-v1.schema.json`. The standard-library validator `arena_worker.library_blender_report` enforces the allowlisted top-level and nested fields, bounded arrays and strings, non-negative integer counts, duplicate-key rejection, strict UTF-8 JSON, a 1 MiB file limit, and cross-field count/truncation consistency. Unknown fields fail closed.

The inspector also records the staged input size and SHA-256 in the report. The evidence validator checks those values against the host-staged file identity, as well as the declared Blender compatibility range. The synthetic container runner verifies the input hash inside the container before inspection and then requires the returned report to match the same size and SHA-256. This binds the report to the exact fixture bytes; it does not prove runner provenance or make the source project safe.


## 14. Signed inspection evidence binding (synthetic CI only)

The inspector report now embeds the staged source byte size and SHA-256. The host-side evidence validator compares both values with independently measured staged bytes; a report cannot pass source binding merely by declaring its own hash.

The `arena_worker.library_blender_attestation` module creates an `arena.blender-inspection-attestation.v2` canonical JSON sidecar authenticated with HMAC-SHA256. Its signed payload binds:
- exact source byte size and SHA-256;
- exact report byte size and SHA-256;
- immutable Docker image ID digest;
- inspector version;
- GitHub workflow run ID and attempt;
- a 16-hex-character key ID derived from the signing key fingerprint.

The sidecar is created only by the host-side runner after the Blender container exits. The signing key is generated in host memory and is never included in the container command, environment, or mounts. Verification recomputes source and report identities, checks the expected image/inspector/run values, verifies the key ID against the supplied key, and compares the HMAC using constant-time comparison. The key ID is suitable for selecting a key from a future rotation-aware trust store.

**Important limitation:** the current CI uses an ephemeral per-run HMAC key to test the mechanism and verifies the sidecar in the same job. This proves that the binding and tamper-detection code works; it does not provide a durable signature that can be verified after the job ends. A persistent deployment still requires an independently protected signing key, key identifier/rotation policy, trusted launcher provenance, and an explicit trust store. Until those are implemented and reviewed, the sidecar is test evidence only and does not make a user project production-eligible.

HMAC authenticity depends on keeping the signing key secret from the inspected process. A key supplied by the project, report, or container is never trusted. A hash alone is integrity evidence, not signer authentication.


## 15. Combined inspection acceptance gate (read-only)

The module `arena_worker.library_blender_acceptance` combines CORE and declaration-policy validation, report schema/source/compatibility checks, and HMAC attestation verification. It accepts a resource whose Blender header validator returned either `passed` (raw header) or `deferred` (recognized compressed header), provided the exact source bytes, report bytes, image digest, inspector version, run ID, and signature all verify.

The module `arena_worker.library_blender_domain_validation` then checks minimum structure for profiled domains: at least one material for `material`, an armature containing bones for `rig`, at least one scene for `scene`, and at least one collection for `template`. A truncated rig armature list can return `deferred`; unprofiled domains remain `not_applicable`. A successful structural domain result is `DOMAIN_VALID`; a valid inspection with insufficient domain structure remains `STRUCTURE_INSPECTED`. In both cases `production_eligible` remains false. Licensing/dependency policy and any production promotion remain separate downstream decisions. These gates do not launch Blender, stage files, write the registry, change lifecycle state, access Drive, or publish assets.

The verifier assumes its signing key is supplied by a trusted host-side caller. The current CI key is ephemeral and is not a durable trust anchor. Persistent use still requires protected key provisioning, rotation, trusted launcher provenance, and separate security review. The host-only loader `arena_worker.library_signing_key.load_host_signing_key` now defines a no-cost environment interface: `ARENA_INSPECTOR_SIGNING_KEY_B64` must decode to exactly 32 bytes. It fails closed when missing or malformed, does not generate a fallback key, and exposes only a short fingerprint in safe metadata. No persistent key is configured or stored by this change.


## 16. Read-only lifecycle readiness

The module `arena_worker.library_lifecycle_eligibility` evaluates whether a resource can be proposed for the `draft` → `validated` transition. It requires matching resource identity, passing CORE checks, passing domain declaration policy, passing format-specific validation, and a draft lifecycle status. It also reads the SQLite registry and verifies that the resource ID, domain, name, and current status match the manifest. Blender resources additionally require accepted signed inspection evidence; `material`, `rig`, `scene`, and `template` require `DOMAIN_VALID`.

A successful result is `ready` with `proposed_status: validated`. It is only a recommendation: the report explicitly says `mutation_performed: false`. The gate reads the registry but never updates it, changes a manifest, writes Drive, or promotes any resource. Any eventual status transition remains a separate, explicitly authorized operation.


## 17. Rotation-aware host keyring policy

The host-only keyring loader is implemented in `arena_worker.library_signing_keyring`. Its versioned JSON policy stores only key IDs, statuses, and strict environment-variable names; key bytes remain in the trusted host environment. Each configured key is checked against its SHA-256-derived 16-character key ID. Exactly one key must be marked `active`; previous keys may remain `verify_only` so historical attestations can still be verified during rotation. Unknown key IDs, missing key material, duplicate policy keys, symlinked policy files, malformed encodings, and fingerprint mismatches fail closed.

This is a trust-policy and provisioning interface, not an encrypted secret store. The policy file must be protected against unauthorized modification, and referenced environment variables must be provisioned by the deployment's protected secret mechanism. The loader deliberately requires all listed key materials to be available; removing an old key from the environment before retiring its attestations causes startup failure rather than silent loss of verification capability. The CI synthetic runner still uses an ephemeral key and does not yet consume this persistent keyring.


## 8. Adversarial input and resource ceilings — Stage 6

The isolated inspection path applies an explicit maximum staged `.blend` input size of **2 GiB**. This limit is checked before host-side hashing, while streaming the hash, and again inside the inspector. A changing or growing input is rejected rather than silently processed.

The report validator reads at most **1 MiB + 1 byte** before deciding whether the report exceeds its limit. It does not rely on a prior file-size check followed by an unbounded read.

The inspector accepts exactly one Blender argument separator (`--`) and exactly two fixed paths after it. Extra arguments, missing separators, repeated separators, caller-selected paths, and existing output files are rejected.

The host launcher retains its bounded process timeout and Docker CPU, memory, PID, read-only-root, no-network, non-root, and no-autoexec controls. A timeout or non-zero container exit is a failed inspection, never a fallback to host-side Blender execution.

These controls reduce resource-exhaustion and argument-confusion risks. They do not prove that Blender, the Docker daemon, the host kernel, or the host staging process is vulnerability-free. The current CI fixture remains synthetic and does not authorize opening real user or production projects.
