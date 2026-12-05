# ARENA Blender Inspector — Secure Runtime V1

This is the implementation-specific companion to `blender-inspection-security-v1.md`.

## Components

- `src/arena_worker/blender_inspect_secure.py`: allowlisted report extraction, bounded iteration, fixed input/output paths, raw/Zstandard/gzip signature checks, `use_scripts=False`, exclusive report creation, and a 1 MiB report cap.
- `src/arena_worker/library_blender_container_secure_v2.py`: Docker argv builder and exact-profile validator/fingerprinter; never starts Docker.
- `docker/blender-inspector/Dockerfile.secure`: digest-pinned Ubuntu base, exact Blender 5.0.1 package, non-root runtime user, root-owned read-only inspector, and fixed mount points.
- `tests/run_blender_inspector_container.py`: the only current Docker launcher; used only by the synthetic CI workflow.
- Unit tests cover allowlisted metadata, bounded extraction, immutable image references, input hash and ownership, fixed paths, symlink rejection, unsupported signatures, and pre-existing report rejection.

## Build and runtime contract

The CI workflow builds the image using the reviewed Ubuntu base digest embedded in the Dockerfile (or an explicit digest-pinned override). Blender is pinned to package version `5.0.1+dfsg-1ubuntu1`, and the image records inspector version `1.0.0`.

The runtime command accepts only an immutable local image ID or SHA-256 image reference and uses `--pull=never`; the image must already exist locally. Immediately before launch, the CI runner revalidates the complete argv against the exact restricted profile and emits a SHA-256 fingerprint of the command arguments. The command builder also requires a single-link input file with owner-readable, non-writable, non-executable permissions; rejects group/world-writable output directories; and bounds CPU and memory limits. It requests `--network none`, a read-only container root, dropped Linux capabilities, `no-new-privileges`, non-root UID/GID, PID/memory/CPU/file-descriptor limits, a restricted `/tmp`, a read-only project mount, and a separate output mount. Blender starts in background/factory-startup mode with `--disable-autoexec` and `--python-exit-code 17`.

The CI workflow runs on a disposable GitHub-hosted runner with repository contents read permission only. It generates a synthetic compressed Blender project containing a material, scene, collection, and a real armature with a bone; builds the image; stages the fixture read-only; verifies the mounted input SHA-256 from inside the container; runs the inspector; validates the report; and checks that only the expected report is emitted. The host then exercises the read-only lifecycle readiness gate independently for the `material`, `rig`, `scene`, and `template` domains.

## Verified synthetic CI result

The successful workflow emits these assertions, plus `ARENA_DOMAIN_MATERIAL=PASS`, `ARENA_DOMAIN_RIG=PASS`, `ARENA_DOMAIN_SCENE=PASS`, and `ARENA_DOMAIN_TEMPLATE=PASS` for the four structural profiles:

- `ARENA_CONTAINER_MOUNT_SHA256=VERIFIED`
- `ARENA_BLENDER_CONTAINER_INSPECTION=PASS`
- `ARENA_BLENDER_ATTESTATION=HMAC_VERIFIED`
- `ARENA_LIFECYCLE_READINESS=READY`
- `ARENA_LIFECYCLE_PROPOSED_STATUS=validated`
- `ARENA_LIFECYCLE_REGISTRY_STATUS_AFTER_CHECK=draft`

The HMAC key is generated in host memory after the container exits and is never passed to the inspected process. It is ephemeral and verifies the CI evidence only; it is not a durable trust anchor.

## Limitations and release gates

This integration test opens only a generated synthetic fixture. It does not authorize inspection of user-supplied or production `.blend` files. CI success does not constitute an independent review of the Docker daemon, host kernel, base-image provenance, package repository, or a production deployment.

Persistent use still requires a trusted launcher, independently protected signing key and rotation policy, adversarial project fixtures, timeout/memory exhaustion tests, output containment tests, and a separate security review. Never run the inspector on a host containing production credentials or production mounts. The command builder and Docker flags are not substitutes for host-level isolation.