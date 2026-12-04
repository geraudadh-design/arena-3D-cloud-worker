# Resumable upload — checkpoint and idempotency contract

**Status: client-side checkpointing implemented in PR #18; durable backend and server-side idempotency are not implemented. Do not use this as a production-ready transfer path yet.**

## What the current client guarantees

The `DriveGatewayClient.upload_bytes_resumable` method:

- hashes the exact payload and binds a checkpoint to filename, size, MIME type, and SHA-256;
- generates and durably checkpoints a stable 128-bit idempotency key before calling `upload_start`;
- retries a pending start with the same key after a lost response, and accepts a verified already-completed receipt;
- records the Gateway session ID and chunk geometry before sending chunks;
- advances `nextChunkIndex` only after a chunk acknowledgement and a successful checkpoint callback;
- re-sends the last unconfirmed chunk after interruption;
- persists `finalizationStarted` before calling `upload_finish`;
- refuses to replay an ambiguous finish on a Gateway that may not be idempotent;
- returns the stored receipt without network activity when a checkpoint is already marked completed.

The caller owns checkpoint durability. The callback must commit the checkpoint to durable storage before it returns. An in-memory list or process-local variable is not durable across a process restart.

## Known gap: lost upload-start response

The client now retains the operation key before `upload_start` and reuses it on retry. However, the current saved Gateway V1.2.3 `upload_start` implementation still ignores `idempotencyKey` and generates a fresh random session ID on every call. Therefore the end-to-end lost-start guarantee remains unavailable until the Gateway-side patch is applied and tested. Do not use this new client path for real transfers against the unpatched Gateway.

## Required server-side protocol

Before production use, add an additive, authenticated Gateway protocol:

1. **Stable idempotency key** — client generates a cryptographically random transfer key before `upload_start`; the server binds it to one session and immutable metadata (name, size, MIME type, SHA-256, destination). The proposed Apps Script implementation uses the 32-hex key as the session ID, so the session record itself is the durable key-to-session binding.
2. **Idempotent start** — repeated `upload_start` with the same key and identical metadata returns the same session. Reuse with different metadata is rejected.
3. **Session lookup** — client can retrieve session state using the idempotency key after a lost start response or worker restart.
4. **Idempotent chunk write** — writing the same chunk index with identical bytes succeeds as a no-op; writing different bytes to an already acknowledged index is rejected.
5. **Atomic finalization** — one server-side state transition claims finalization. Repeated finish calls return the same final file receipt and never create another Drive file.
6. **Durable receipt** — server stores the final file ID, byte size, SHA-256, destination, and terminal state before acknowledging completion.
7. **Checkpoint persistence** — worker writes checkpoint updates to an authenticated durable store, keyed by transfer ID. The store must support compare-and-set or generation checks to prevent stale workers overwriting newer progress.

## State machine

```text
NEW
  | create/retrieve by idempotency key
  v
SESSION_CREATED
  | acknowledged chunks + durable checkpoint
  v
UPLOADING
  | all chunks acknowledged
  v
READY_TO_FINALIZE
  | atomic finalize claim
  v
FINALIZING
  | server verifies and creates at most one file
  v
COMPLETED (stable receipt)

Any transient interruption before FINALIZING:
  -> reload checkpoint + query server session + resume

Interruption during FINALIZING:
  -> query server by idempotency key
  -> return stable receipt if COMPLETED
  -> retry only if server proves finalization did not commit
  -> never blindly create a second file
```

## Security and storage requirements

- Never store Gateway tokens, OAuth credentials, or resumable-session bearer URLs in the checkpoint.
- A checkpoint contains only opaque transfer/session identifiers, immutable payload metadata, progress, and state.
- Restrict checkpoint reads/writes to the authenticated worker and the matching mission authorization.
- Keep source files immutable; create outputs only in an explicitly configured staging/output destination.
- A checkpoint store must not be a Git-tracked file, public issue, or workflow log.
- A local JSON checkpoint is acceptable for local development only when written atomically; it is not durable on an ephemeral GitHub-hosted runner.
- Do not claim cross-run resume until a real durable store and the server-side idempotency contract are deployed and tested.

## Acceptance tests before production

- Lost `upload_start` response followed by retry returns the original session, including same-key/different-payload rejection and completed-operation replay.
- Worker termination after any acknowledged chunk resumes at the first unacknowledged chunk.
- Lost chunk response can be retried without corrupting or duplicating chunk data.
- Two concurrent workers cannot advance one transfer with conflicting checkpoints.
- Lost `upload_finish` response followed by status lookup returns one stable file receipt.
- Repeated finish never creates a second Drive file.
- Same idempotency key with different payload metadata is rejected.
- Final file size, SHA-256, parent folder, and file ID are independently verified.
- All tests run against an isolated staging Gateway before any production deployment.
