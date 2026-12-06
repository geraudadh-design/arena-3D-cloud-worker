# ARENA Drive Gateway — reconciled protocol V1.2.3

**Status:** Source-level reconciliation completed on 2026-12-06. This document describes the supplied `Code.gs` and archived `TransferV1.gs` V1.2.3 sources. It does **not** prove that the public `/exec` deployment is running these exact sources.

## 1. Source boundary

The Apps Script project contains two cooperating files:

- `Code.gs`: request parsing, token authentication, top-level action routing, Drive folder configuration, inventory and JSON response wrapper.
- `TransferV1.gs`: transfer action router and upload/download implementation.

The request path is:

1. `doPost(e)` parses JSON using `parseBody_(e)`.
2. `authorizeGateway_(body.token)` validates the 128-character Script Property token.
3. `ping`, `list`, and `inventory` are handled in `Code.gs`.
4. Other actions are passed to `handleTransferAction_(body)`.
5. Transfer results are wrapped by `jsonOutput_()`.

The transfer router allowlists exactly:

- `upload_start`
- `upload_chunk`
- `upload_finish`
- `download_info`
- `download_chunk`

Unknown actions fail with `ACTION_NOT_ALLOWED`.

## 2. Request envelope and limits

All operations use HTTPS POST with JSON:

- `action`: action name;
- `token`: Gateway token;
- action-specific fields.

The supplied `Code.gs` rejects request bodies whose JavaScript string length exceeds 20,000 characters. Transfer constants are:

- chunk size: 12 KiB (12,288 bytes);
- maximum file size: 5 MiB (5,242,880 bytes);
- upload session TTL: 24 hours;
- idempotency receipt retention: 7 days.

A full 12 KiB chunk becomes 16,384 Base64 characters. With the JSON envelope and other fields, this remains below the 20,000-character request limit. The final chunk may be shorter.

## 3. Upload protocol

### `upload_start`

Request fields:

- `fileName`
- `fileSize`
- `sha256`
- `mimeType`
- optional `idempotencyKey` (exactly 32 lowercase hexadecimal characters)

New or active-session response:

- `ok: true`
- `status: "UPLOAD_STARTED"`
- `sessionId`
- `chunkSize`
- `totalChunks`

An idempotency replay for a completed upload is different: it returns `status: "UPLOAD_COMPLETED"`, `fileId`, `fileName`, `fileSize`, `sha256`, and `idempotentReplay: true`, **without** a `sessionId`. The Worker must recognize this terminal receipt rather than treating it as a malformed new session.

The idempotency key is also the session ID. Reusing it with a different filename, size, hash, or MIME type fails with `IDEMPOTENCY_KEY_PAYLOAD_MISMATCH`.

### `upload_chunk`

Request fields:

- `sessionId`
- `index` (zero-based)
- `data` (Base64)

The server validates the exact encoded and decoded chunk length. Re-sending an index replaces the existing temporary chunk, so the Worker may retry a chunk for the same active session. Chunks are stored in the configured `TEMP` folder.

### `upload_finish`

Request fields:

- `sessionId`

The server checks every chunk, reconstructs the complete file in Apps Script memory, verifies total size and SHA-256, creates or recovers a deterministic pending file in `INBOX`, verifies the created file again, renames it, stores an idempotent receipt when a key was supplied, and removes temporary chunks.

A completed replay returns the stored receipt and does not create a second file. The implementation uses Drive description/name recovery markers to handle lost responses around file creation/finalization.

**Memory constraint:** `upload_finish` materializes the full file and chunk list in Apps Script memory. This is bounded by the 5 MiB limit but is not streaming.

## 4. Download protocol

### `download_info`

Request: `fileId`.

The server accepts only a non-trashed file whose parent is the configured `OUTBOX` folder. Response fields include:

- `fileId`, `fileName`, `fileSize`, `mimeType`;
- full-file `sha256`;
- `chunkSize`, `totalChunks`;
- `ok: true`, `status: "DOWNLOAD_READY"`.

### `download_chunk`

Request fields:

- `fileId`
- `index` (zero-based)

Response fields:

- `ok: true`, `status: "CHUNK_SENT"`;
- `fileId`, `index`;
- `data` (Base64).

The Worker must validate the returned index, exact decoded chunk length, total byte count, and full-file SHA-256. It must stage bytes privately and expose the staged file to validators only after final integrity verification.

**Memory constraint:** both download actions call `getBlob().getBytes()` on the full file. Downloading is chunked over HTTP but not streaming inside Apps Script. Each chunk request currently reloads the full file.

## 5. Worker compatibility requirements

The Python client must:

1. Send the exact action names and camelCase fields listed above.
2. Send a stable 32-character lowercase hexadecimal `idempotencyKey` for an upload whose retries must survive process restarts.
3. Handle `UPLOAD_COMPLETED` directly in the `upload_start` response.
4. Treat a lost response as an unknown outcome until the same idempotency key is queried again; never mint a new key for the same logical upload retry.
5. For downloads, write chunks to a private staging file while calculating size and SHA-256 incrementally.
6. Return success to the storage resolver only after the complete file matches the declared size and hash.

A convenience API may still return `bytes` for small legacy callers, but the storage adapter must use a bounded-memory file-writing API.

## 6. Security and operational boundaries

- Token validation occurs before any action routing.
- The token is read from Apps Script Script Properties; neither source logs its value.
- Transfer upload writes only to configured `TEMP` and `INBOX`.
- Transfer download reads only from configured `OUTBOX` after parent verification.
- No caller-supplied folder ID is used for upload destinations.
- Cleanup is manual; the transfer source explicitly says not to schedule automatic cleanup.
- The `setupArenaDriveGatewayV1`, token-repair, cleanup, endpoint diagnostics, and authenticated test functions are operational functions, not CI tests. Do not execute them as part of source reconciliation.

## 7. Verified facts versus deployment unknowns

**Verified from supplied source files:**

- exact routing and action names;
- request/response field names described above;
- token length and Script Property name;
- folder property names;
- size and chunk limits;
- upload idempotency behavior and terminal replay response;
- OUTBOX parent check;
- in-memory full-file behavior in Apps Script.

**Not established by source inspection:**

- whether the currently deployed `/exec` version matches these source files;
- actual deployed Script Properties and folder IDs;
- granted OAuth scopes and runtime quotas;
- live endpoint availability or production behavior.

No live endpoint was called, no Apps Script was changed or deployed, and no Drive files or folders were read or modified during this reconciliation.
