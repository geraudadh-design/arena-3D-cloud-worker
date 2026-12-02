# ARENA 3D Cloud Worker

Secure foundation for the remote CPU worker used by ARENA 3D STUDIO.

## Current status

This repository currently provides:
- a minimal Python project structure;
- environment-based configuration validation;
- automated tests through GitHub Actions.

**It does not yet process ARENA missions or access Google Drive.** The Drive Gateway and matching Command Center protocol must be implemented and tested before any production worker is enabled.

## Security boundaries

- Keep all `.blend` files, characters, textures, reports, and private project data in Google Drive.
- Never commit API tokens, passwords, private URLs, OAuth credentials, or secret values.
- Store runtime credentials only in GitHub Actions Secrets after integration is ready.
- Never print secret values in logs.
- Production operations must work on copies and preserve original assets.
- No automatic publication or external delivery: final approval remains with the user.

## Local checks

Requires Python 3.11 or newer.

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```

## Planned integration stages

1. Confirm this repository's CI checks.
2. Define and test the Drive Gateway contract in the existing Apps Script Command Center.
3. Implement authenticated, chunked Drive transfers.
4. Implement mission claim, heartbeat, checkpoint, recovery, and completion.
5. Test using synthetic Blender scenes only.
6. Enable controlled production on copies after end-to-end validation.

The worker must fail closed when required configuration is missing or invalid.
