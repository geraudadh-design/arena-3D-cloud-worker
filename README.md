# ARENA 3D Cloud Worker

Secure foundation for the remote CPU worker used by ARENA 3D STUDIO.

## Current status

The repository now contains:
- environment-based configuration validation;
- authenticated clients for Command Center V2.3.1 and Drive Gateway V1;
- a single-lease mission runner;
- a first read-only handler for `inventory_readonly`, limited to checking the Gateway V1 listing response;
- Python unit tests and a Blender synthetic-scene smoke test.

The first handler is **not** a full inventory of character assets. It does not download, edit, render, overwrite, or publish any character file. Other mission actions are not implemented yet and are rejected rather than interpreted as executable instructions.

## Manual execution

The workflow **ARENA Worker — One Read-Only Mission** is manual-only (`workflow_dispatch`). It claims at most one mission. Run it only when the next PENDING mission is known to be `inventory_readonly`. If the queue is empty, it exits without processing a mission.

The workflow requires these GitHub Actions Secrets:
- `ARENA_URL`
- `ARENA_SECRET`
- `ARENA_GATEWAY_URL`
- `ARENA_GATEWAY_TOKEN`

Never put their values in the repository, workflow source, mission payload, or logs.

## Security boundaries

- Google Drive remains the private source of truth.
- Inputs are read-only; existing source files are never overwritten.
- The public repository contains no user assets, private URLs, Drive IDs, or credentials.
- The worker does not publish or externally deliver anything.
- Final production approval remains with the user.

## Local checks

Requires Python 3.11 or newer.

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```

## Remaining engineering gates

1. Extend read-only handlers to validate actual character asset metadata.
2. Confirm the real Gateway V1 folder listing and permitted file-read contract.
3. Implement verified file downloads and SHA-256 checks for approved source assets.
4. Add Blender character diagnostics on temporary copies.
5. Test one complete synthetic mission and Drive round-trip before any real character file is processed.
6. Enable controlled production only after explicit review.
