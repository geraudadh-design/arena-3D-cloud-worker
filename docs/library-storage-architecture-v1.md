# ARENA Library Storage Architecture V1

**Status:** Stage 10 design baseline. This document defines the storage boundary; it does not deploy a provider, connect to production Drive, or move any asset.

## 1. Purpose and scope

The library catalogue and lifecycle system must remain independent of the physical storage provider. The catalogue owns resource identity, metadata, lifecycle state, and validation evidence. A storage adapter owns byte access only.

Stage 10 establishes:
- a provider-neutral, read-only storage contract;
- a separate, explicitly gated create-only write capability;
- opaque provider locators;
- integrity verification at the worker boundary;
- strict TEST/PRODUCTION separation;
- a local TEST adapter as the first implementation target.

Google Drive integration is not enabled by this design. The supplied Apps Script source pair has been reconciled at source level, but the deployed `/exec` version and its TEST/PRODUCTION identity remain unverified.

## 2. Existing repository facts and constraints

The current CORE manifest schema permits the providers `google_drive`, `local_artifact_store`, and `other`. Its `storage.locator` is an opaque private string. The manifest loader validates that field but deliberately never resolves or opens it.

The current `LibraryCatalog` reads manifests and checks their identity/status against SQLite. It does not fetch binary assets. The SQLite `LibraryRegistry` allocates permanent identities and stores lifecycle metadata; it is not a binary storage system.

A `DriveGatewayClient` already exists, but it is not yet a safe library storage adapter:
- its reconciled transfer calls are `upload_start`, `upload_chunk`, `upload_finish`, `download_info`, and `download_chunk`;
- the source limit is 5 MiB with 12 KiB chunks and a 20,000-character request-body limit;
- Apps Script still materializes complete files in memory during upload finalization and each download action;
- the Worker now sends a stable idempotency key and recognizes completed-upload replay receipts;
- the Worker now supports bounded-memory download to a caller-owned private staging stream, with incremental SHA-256 verification;
- the client is not yet exposed through the provider-neutral storage interface.

The Gateway connection and transfer workflows are manual-dispatch workflows with real credentials. The transfer workflow performs an actual Drive upload when selected. They must not be run as ordinary CI tests or used to infer production readiness.

## 3. Storage boundary

The first contract is intentionally small and read-oriented.

### Required read capability

A storage adapter must provide:
- `stat(locator)`: return bounded metadata for one object without returning its bytes;
- `open_read(locator)`: provide a binary stream for that exact object;
- a provider identifier and an environment identity.

The adapter must not return public URLs, signed URLs, credentials, Drive folder IDs, or provider session capabilities as ordinary metadata.

The worker, not the provider, is authoritative for integrity:
1. obtain expected size and SHA-256 from the validated manifest;
2. stream bytes through a bounded reader;
3. enforce the configured maximum byte count while reading;
4. calculate SHA-256 locally;
5. reject short, oversized, truncated, or hash-mismatched content;
6. expose the verified staged file to downstream validators only after the complete check succeeds.

A provider-supplied checksum is useful as an additional transport check, but never replaces the worker's SHA-256 calculation.

### Separate write capability

Writes are not part of the read interface. A future `CreateOnlyStorage` capability may provide a single create operation with:
- an explicit approved destination key;
- expected byte count and SHA-256;
- create-if-absent semantics;
- an idempotency key;
- a receipt containing opaque locator, stored byte count, and provider receipt metadata.

It must not expose overwrite, arbitrary delete, move, or rename operations. Incomplete uploads may only be aborted through a provider-issued upload-session identity, never an arbitrary caller-supplied object locator.

No write capability is enabled by this design.

## 4. Locator contract

A locator is an opaque, provider-scoped identifier. Callers must never interpret it as a filesystem path or URL.

Rules:
- the provider field selects the adapter;
- the locator is passed unchanged to that adapter;
- the locator is not logged or placed in public error messages;
- the worker must not accept a caller-supplied provider folder ID or destination folder ID;
- provider locators must not contain credentials, bearer tokens, or temporary signed capabilities;
- a locator from one provider or environment must never be accepted by another adapter.

For the local TEST adapter, the eventual locator format will be a normalized relative object key. Absolute paths, parent traversal, empty path components, alternate separators, symlinks, and paths escaping the configured root must be rejected. The root itself must be explicitly configured; there is no default production path.

## 5. Environment isolation

Every storage instance must be constructed with an explicit environment identity: `test` or `production`. There is no implicit fallback.

TEST:
- may use a temporary local artifact root and synthetic fixtures;
- must use test-only metadata and credentials;
- must not discover or inherit production Drive roots, file IDs, tokens, or endpoints;
- must never write to a production location.

PRODUCTION:
- remains unavailable until separately authorized;
- requires a reviewed provider configuration and credential boundary;
- must be read-only by default;
- must reject TEST locators and TEST credentials.

A missing or invalid environment setting is a hard error. The system must never silently switch providers or environments after a connection failure.

## 6. Failure behavior

Storage errors fail closed. The caller must distinguish, without leaking private locators:
- object not found;
- access denied;
- provider unavailable or timed out;
- malformed provider response;
- size limit exceeded;
- content truncated or changed during read;
- SHA-256 mismatch;
- environment/provider mismatch.

Retries may be used only for idempotent reads or provider-documented resumable operations. A retry must not silently restart a write or create a second object. Timeouts and response sizes must be bounded.

## 7. Catalogue and lifecycle interaction

The catalogue remains metadata-only. It must not automatically download an asset during search or listing.

A separate resource-resolution service will:
1. load the manifest through the existing strict loader;
2. check registry/manifest identity and lifecycle consistency;
3. select the adapter from the declared provider and explicit environment;
4. stream the object to a private staging area;
5. verify size and SHA-256;
6. pass the verified local staging path to the existing validation dispatcher.

A successful download does not change lifecycle state. A storage failure does not promote or overwrite a manifest. Lifecycle transitions remain governed by the journaled workflow already implemented.

The catalogue, registry, and storage provider are separate consistency boundaries. SQLite and remote object storage cannot be committed atomically together; an upload receipt and a verified read-back are required before a future ingestion workflow can finalize metadata.

## 8. Google Drive integration gate

The supplied `Code.gs` and `TransferV1.gs` sources are reconciled at source level. The exact action names, request/response fields, 12 KiB chunk size, 5 MiB file limit, 20,000-character request cap, 24-hour active session TTL, seven-day idempotency receipt retention, and OUTBOX parent check are documented in `docs/drive-gateway-reconciled-contract-v1.2.3.md`.

The Worker client has been updated to:
- pass a stable 32-character lowercase hexadecimal idempotency key;
- accept the terminal `UPLOAD_COMPLETED` replay response returned directly by `upload_start`;
- stream downloaded chunks to a caller-owned destination while calculating byte count and SHA-256 incrementally;
- verify each returned chunk index and file identity before accepting its bytes.

Remaining gates before a Drive adapter can be enabled:
- verify that the currently deployed `/exec` is built from these exact source versions;
- verify that this endpoint is a TEST endpoint and is isolated from production credentials and Drive roots;
- verify deployed Script Properties, OAuth scopes, quotas, and runtime behavior;
- keep the adapter read-only and TEST-only; no upload operation may be exposed through the library storage interface;
- ensure the adapter performs a metadata-only stat and streams into private staging, without exposing unverified bytes to validators.

Source inspection is not deployment verification. No live endpoint, credential, folder ID, or real asset is to be tested without explicit authorization.

## 9. Stage 10 implementation sequence

1. Freeze this provider-neutral contract and add contract tests.
2. Implement a local TEST-only adapter with a confined root and no overwrite semantics.
3. Implement a verified streaming resolver that checks manifest size and SHA-256 before returning a staged file.
4. Add negative tests for missing, moved, modified, oversized, symlinked, and inaccessible objects.
5. Add tests proving TEST/PRODUCTION locator and configuration separation.
6. Reconcile the supplied Apps Script source pair (completed; source-level contract documented).
7. Verify the deployed endpoint's exact source version and TEST-only identity before implementing/enabling a Drive adapter.
8. Run the normal repository CI and inspect the exact branch/PR state.

## 10. Explicit non-goals

This stage does not:
- connect to production Google Drive;
- deploy or modify Apps Script;
- create folders or move existing assets;
- upload, rename, overwrite, delete, or publish assets;
- populate the library with real resources;
- make the catalogue download binaries during search;
- authorize the import workflow (Stage 11) or library population (Stage 12).

## 11. Deployment confirmation and current verification record

On 2026-12-06, the project owner confirmed that the deployed Web App is intended to use Gateway V1.2.3. This is an owner-provided confirmation; it is not an independent runtime attestation of the deployed source or Script Properties.

The supplied V1.2.3 source uses one set of Script Property names for the Gateway token and Drive root/folder IDs. It does not define an explicit TEST/PRODUCTION environment selector or separate property namespaces. Apps Script deployments created from the same script project share that project's Script Properties. Therefore, a second deployment/version of the same project is not, by itself, a TEST/PRODUCTION isolation boundary.

Before any Drive adapter can be enabled, the TEST endpoint must be shown to belong to a separately isolated TEST Apps Script project (or an equivalently strong separate credential/property boundary), with:
- a TEST-only Gateway token;
- a TEST-only Drive root and INBOX/OUTBOX/TEMP folders;
- no production Drive IDs or credentials in its Script Properties;
- a distinct TEST Web App URL;
- verified read-only behavior for the intended test folder.

No token, folder ID, or secret value should be copied into the repository or chat. A redacted settings view showing only property names and a clear indication that the TEST project has its own values is sufficient for the next review.

### CI verification on branch head `90cc1e6c9b20f9a55e0eb13a9ef9f5074998918dd972de34ed82d0dc867f0fd3`

Both GitHub Actions workflows completed successfully:
- **ARENA Worker CI** (run 47634971253): Python safety tests passed; pinned Blender 5.0.1 installation and headless synthetic render passed.
- **ARENA Blender Inspector Container** (run 47634971279): fixture generation, digest-pinned image build, restricted mounts, and inspector execution all passed.

This supersedes the earlier cancelled workflow attempts. It does not establish live Apps Script or Drive behavior.

### Owner clarification received 2026-12-06

The owner has confirmed that there is currently **no separate TEST Apps Script project**: the only Gateway project is the one used for production. Accordingly:
- the existing deployed Gateway is classified as PRODUCTION for safety purposes;
- it must not be used by ARENA TEST, including for ping, list, inventory, or download calls;
- no Drive adapter may be configured against its /exec URL;
- the local TEST adapter remains the only enabled storage backend for Stage 10 development and CI.

A future TEST Gateway requires a genuinely separate Apps Script project with its own TEST-only Script Properties and a distinct deployment URL, or another independently reviewed boundary that prevents access to production credentials and Drive roots. Creating another deployment version inside the existing project is insufficient.

### Stage 10 disposition

The provider-neutral storage interface, local TEST adapter, verified staging resolver, and gateway client contract work can continue independently. Drive integration is explicitly deferred until the separate TEST boundary exists and is reviewed. Do not weaken this gate to keep implementation moving.
