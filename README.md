# ARENA 3D Cloud Worker

Secure foundation for the remote CPU worker used by ARENA 3D STUDIO.

## Current status

The repository contains:
- environment-based configuration validation;
- authenticated clients for Command Center V2.3.1 and Drive Gateway V1;
- a single-lease mission runner;
- a bounded metadata-only `inventory_readonly` handler;
- a separate `gateway_test_diagnostics` command that contacts only the pinned Apps Script TEST Web App;
- Python unit tests and a Blender synthetic-scene smoke test.

The `gateway_test_diagnostics` command is deliberately independent of the Command Center. It validates the TEST Gateway ping, legacy INBOX/OUTBOX listing, and a shallow metadata inventory. It does not download file contents, create files, upload files, modify folders, or contact the Command Center. The worker refuses to run this command unless the dedicated TEST Gateway URL exactly matches the pinned TEST deployment URL in `worker_cli.py`. The workflow maps the TEST-only secrets into the worker's Gateway environment only for this diagnostic action; production secrets remain untouched.

The `inventory_readonly` handler is a bounded metadata-only inventory of the configured ARENA Drive root. It does not download, edit, render, overwrite, or publish character files. Other mission actions are rejected rather than interpreted as executable instructions.

## Command bridge

The workflow **ARENA Command Bridge — Scheduled Read-Only Poller** checks for one authorized GitHub issue titled `[ARENA-MISSION]`. It is triggered by issue creation/reopening and by a five-minute schedule. Only issues created by the repository owner are eligible. The worker validates a strict JSON schema; issue text is never evaluated as code.

To request the TEST Gateway diagnostics, create an issue with this exact title:

```text
[ARENA-MISSION]
```

And this exact body:

```json
{
  "action": "gateway_test_diagnostics",
  "authorization": "READ_ONLY",
  "target": "TEST"
}
```

The workflow requires these dedicated GitHub Actions Secrets for this command:
- `ARENA_GATEWAY_TEST_URL` — the pinned TEST Web App URL; the worker rejects any other URL.
- `ARENA_GATEWAY_TEST_TOKEN` — the TEST project's 128-character gateway token.

The existing production secrets remain unchanged and are used only by the older `inventory_readonly` command:
- `ARENA_GATEWAY_URL`
- `ARENA_GATEWAY_TOKEN`
- `ARENA_URL`
- `ARENA_SECRET`

Never put secret values in the repository, workflow source, issue body, or logs. The workflow selects TEST credentials only for `gateway_test_diagnostics`; it does not overwrite or reuse production credentials for that action.

## Security boundaries

- The TEST diagnostics command is pinned to the TEST Apps Script deployment.
- Google Drive remains the private source of truth.
- Diagnostic inputs are read-only; existing source files are never overwritten.
- The public repository contains no user assets, authentication tokens, or Drive file contents.
- The worker does not publish or externally deliver anything.
- Production access and any write operation remain disabled until separately reviewed and explicitly approved.

## Local checks

Requires Python 3.11 or newer.

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```

## Remaining engineering gates

1. Verify the TEST-only Gateway diagnostics through the scheduled command bridge.
2. Confirm the real Gateway V1 folder listing and permitted file-read contract.
3. Implement verified file downloads and SHA-256 checks for explicitly approved TEST assets.
4. Add Blender character diagnostics on temporary copies.
5. Test one complete synthetic mission and Drive round-trip before any real character file is processed.
6. Enable controlled production only after explicit review.
