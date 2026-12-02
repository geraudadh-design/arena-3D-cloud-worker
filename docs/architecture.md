# ARENA 3D STUDIO — Remote worker architecture

## Goal

Run bounded 3D jobs on temporary remote CPU runners while the user's PC is off. Google Drive remains the private source of truth. The Apps Script Command Center remains the mission authority.

## Trust boundaries

1. **Google Drive** — private source assets, checkpoints, reports, and outputs.
2. **Apps Script Command Center** — authenticated mission queue and Drive Gateway. It owns Google OAuth credentials through its own execution identity.
3. **GitHub Actions** — temporary compute only. The public repository contains generic code, never user assets or credentials.
4. **Worker process** — claims one leased mission, downloads only authorized inputs, works in a temporary directory, validates output, and uploads new files to a designated output area.
5. **User** — approves the final production package. The worker never publishes or externally delivers it.

## Mission lifecycle

```text
PENDING
  -> RUNNING (lease + lease token + generation)
  -> RUNNING (heartbeat / checkpoint)
  -> COMPLETED | FAILED | QUARANTINE
```

A worker must never claim a second mission after an uncertain claim response. It must reconcile the first claim using the mission ID and lease data.

## File safety

- Inputs are read-only.
- Existing source files are never overwritten.
- Every production output is a newly created file in a configured output folder.
- Every transfer is checked by byte count and SHA-256.
- Upload retries are idempotent and reconcile remote state before retrying.
- Incomplete uploads are tracked and can be resumed or quarantined.
- No mission field is executed as a shell command.

## Runtime sequence

1. Start from a manually dispatched GitHub Actions run.
2. Download this public repository as an archive (the repository uses SHA-256 Git object IDs; the standard checkout action currently fails with a SHA-1/SHA-256 mismatch).
3. Install the pinned Blender runtime and required CPU rendering libraries.
4. Authenticate to the Apps Script endpoint using GitHub Actions Secrets.
5. Claim one mission and start its lease heartbeat.
6. Fetch mission metadata and approved input files through the Drive Gateway.
7. Verify hashes before opening any .blend file.
8. Work only in a temporary job directory and write versioned output copies.
9. Run structural, file-integrity, and render checks.
10. Upload outputs and reports to the configured Drive output area.
11. Complete the mission with factual status and evidence.
12. Leave final approval and publication to the user.

## Current verified state

- Public repository created and populated.
- Python configuration tests: 6/6 passing in GitHub Actions.
- A synthetic cube scene was created, saved, and rendered headlessly on a GitHub-hosted CPU runner using Blender 5.0.1.
- The first end-to-end mission/Drive transfer is **not yet implemented**.
- The existing Command Center source must be reviewed before adding gateway actions; no existing server action should be replaced or renamed.

## Next engineering gates

1. Pin the remote Blender runtime to the same supported version as the existing ARENA environment (4.2.23 LTS), then repeat the smoke render.
2. Add the additive Drive Gateway actions documented in [drive-gateway-contract.md](drive-gateway-contract.md).
3. Implement and test the Python gateway client.
4. Integrate mission leases and checkpoints without changing the current queue semantics.
5. Run a complete synthetic file round-trip before any real character file is allowed.
