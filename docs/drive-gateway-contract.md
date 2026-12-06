# ARENA Drive Gateway — protocol proposal

**Status: legacy design proposal; superseded for the current Gateway transfer path.** The supplied `Code.gs` + `TransferV1.gs` V1.2.3 sources were reconciled in `docs/drive-gateway-reconciled-contract-v1.2.3.md`. This proposal's `drive_stat` / `drive_read_chunk` / resumable-upload action names are not implemented by that source pair and must not be used as the current protocol. Deployment identity and live behavior remain unverified.

## Compatibility rule

The existing Command Center actions remain unchanged:

- `ping`
- `status`
- `enqueue`
- `next`
- `heartbeat`
- `get_mission`
- `complete`

The existing authentication field is `token`. New gateway operations are additive only. The worker must not receive a Google OAuth access token.

## Authentication and request envelope

Every request is HTTPS POST JSON to the existing Apps Script web-app endpoint. The request includes:

- `action`: exact allowlisted action name;
- `token`: the existing shared worker secret, held only in GitHub Actions Secrets;
- operation-specific fields.

The token must never be placed in a URL, response body, exception message, or log. The server compares it in constant-time where practical and returns generic authentication errors.

## Proposed actions

### 1. `drive_stat`

Request fields:
- `file_id`

Response fields:
- `file_id`
- `name`
- `mime_type`
- `size_bytes`
- `md5_checksum` when available
- `parents`
- `can_download`
- `modified_time`

The server verifies that the file belongs to an approved ARENA Drive root before returning metadata.

### 2. `drive_read_chunk`

Request fields:
- `file_id`
- `offset`
- `length` (maximum 1 MiB per request)

Response fields:
- `file_id`
- `offset`
- `total_bytes`
- `chunk_bytes`
- `chunk_sha256`
- `data_base64`

The server performs a Drive API partial download using an HTTP byte-range request. The worker checks the returned offset, length, chunk hash, total file length, and final full-file SHA-256.

Google Drive supports partial downloads for binary files using the HTTP `Range` header. Workspace-document exports are not supported by this mechanism.

### 3. `drive_upload_init`

Request fields:
- `name`
- `mime_type`
- `size_bytes`
- `sha256`
- `destination_key` (server-side allowlisted key, never a caller-supplied folder ID)
- `idempotency_key`

The server:
- validates the filename, MIME type, size, destination key, and mission authorization;
- creates a new file only in the configured output/staging folder;
- initiates a Drive resumable upload;
- stores the resumable session URI and created file ID server-side;
- returns an opaque `upload_id`.

It must never overwrite an existing source file.

### 4. `drive_upload_session`

Request fields:
- `upload_id`

Response fields:
- `upload_id`
- `session_uri`
- `expected_size_bytes`
- `received_state`

The session URI is a bearer capability. Return it only to the authenticated worker, keep it in memory where possible, and redact it from all logs. The Apps Script server retains the session URI so a restarted worker can retrieve it using the opaque upload ID.

### 5. `drive_upload_finalize`

Request fields:
- `upload_id`
- `sha256`
- `size_bytes`

The server confirms the created file ID, exact parent folder, file size, and completed resumable-upload state. It records the worker-provided SHA-256 in private metadata after checking the upload receipt. The worker independently verifies the uploaded file by downloading it again when the mission's validation level requires byte-for-byte confirmation.

### 6. `drive_upload_abort`

Request fields:
- `upload_id`
- `reason_code`

The server may mark the upload as abandoned and remove only the incomplete file created by that upload session. It must never delete an arbitrary file ID supplied by the worker.

## Transfer rules

- Download chunks: 1 MiB maximum.
- Resumable upload chunks: multiples of 256 KiB; initial target 8 MiB, except the final chunk.
- Upload progress is determined from Drive's returned `Range` header, never assumed from bytes sent.
- On a lost response, query the upload session state before retrying.
- Use SHA-256 for the complete file and a per-chunk SHA-256 for downloads.
- Verify the final Drive file's size and parent before mission completion.

Google recommends resumable uploads for large files and unreliable connections. Chunk sizes must be multiples of 256 KiB (except the final chunk), and the server's received range is authoritative when resuming.

## Authorization boundaries

- Reads are restricted to the ARENA root and approved subfolders.
- Writes are restricted to a server-configured staging/output folder.
- Caller-supplied folder IDs are not trusted.
- Only mission-authorized file IDs can be read.
- The worker cannot delete, rename, move, or overwrite original assets.
- No public repository file may contain a real endpoint, token, Drive ID, filename, or private mission data.

## Implementation prerequisites

Before adding these actions, inspect the current Apps Script source and confirm:
- the exact `doPost` request parser and response shape;
- the current token comparison;
- existing queue/lease state transitions;
- Apps Script OAuth scopes already granted;
- current Drive root and output folder configuration;
- Script Properties usage and quota headroom.

Do not deploy this proposal directly. It is a compatibility and security contract for the next implementation step.
