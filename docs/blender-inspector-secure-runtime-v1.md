# ARENA Blender Inspector — Secure Runtime V1

This is the implementation-specific companion to `blender-inspection-security-v1.md`.

## Components

- `src/arena_worker/blender_inspect_secure.py`: allowlisted report extraction, bounded iteration, fixed input/output paths, header sanity check, `use_scripts=False`, exclusive report creation, 1 MiB report cap.
- `src/arena_worker/library_blender_container_secure.py`: Docker argv builder; never starts Docker.
- `docker/blender-inspector/Dockerfile.secure`: image recipe for Blender 5.0.1, a non-root runtime user, a read-only baked inspector, and pre-created fixed mount targets.
- Matching unit tests verify report shape, bounded collection extraction, command restrictions, digest checks, mount ownership, and rejection cases.

## Build contract

The image build must receive `UBUNTU_BASE_IMAGE` in the exact form `ubuntu:26.04@sha256:<64 lowercase hex characters>`. Resolve and review the official base-image digest before building. The Dockerfile validates the digest format, pins the Blender package version to `5.0.1+dfsg-1ubuntu1`, and checks the installed Blender version.

The runtime command requires the resulting image to be referenced by its own immutable SHA-256 digest. It uses `--pull=never`; the image must already exist locally. Runtime execution requests no network, a read-only root filesystem, dropped capabilities, no-new-privileges, a non-root UID/GID, resource limits, read-only project mount, and isolated output mount.

## Current status and limitations

The code and tests are source-level preparation only. CI's existing Blender smoke render validates the general Blender installation, not this container image. No image has been built, no Docker daemon has been invoked, and no untrusted project has been opened. A dedicated disposable runner and verified base/image digests are still required before any real inspection.

The Docker daemon is a privileged host boundary. Do not run this on a machine with production credentials or production mounts. The command builder's arguments are not a substitute for host-level isolation and runner attestation.
