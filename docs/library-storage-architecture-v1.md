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

Google Drive integration is not enabled by this design. It requires reconciliation with the exact deployed Apps Script Command Center source and its real request/response contract.

## 2. Existing repository facts and constraints

The current CORE manifest schema permits the providers `google_drive`, `local_artifact_store`, and `other`. Its `storage.locator` is an opaque private string. The manifest loader validates that field but deliberately never resolves or opens it.

The current `LibraryCatalog` reads manifests and checks their identity/status against SQLite. It does not fetch binary assets. The SQLite `LibraryRegistry` allocates permanent identities and stores lifecycle metadata; it is not a binary storage system.

A `DriveGatewayClient` already exists, but it is not yet a safe library storage adapter:
- its current transfer calls are `upload_start`, `upload_chunk`, `upload_finish`, `download_info`, and `download_chunk`;
- its client-side file limit is 5 MiB and its default chunk size is 12 KiB;
- upload and download materialize the complete file in memory;
- its methods are not expressed through a provider-neutral storage interface;
- the separate Gateway proposal document describes different action names and a different transfer protocol.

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

The existing Gateway client and the proposal document are not yet a reconciled protocol. Before implementing a Drive adapter, inspect the exact deployed Apps Script source and verify:
- the actual `doPost` parser and accepted action names;
- request and response field names and error shapes;
- token validation and redaction;
- approved root and staging folder checks;
- file authorization rules;
- actual chunk size, maximum file size, and Apps Script execution limits;
- upload idempotency, resumability, and abort semantics;
- whether the worker can verify the final file by an independent read-back.

The current repository proposal is not proof of deployed behavior. No production endpoint, credential, folder ID, or real asset is to be tested as part of this stage without explicit authorization.

## 9. Stage 10 implementation sequence

1. Freeze this provider-neutral contract and add contract tests.
2. Implement a local TEST-only adapter with a confined root and no overwrite semantics.
3. Implement a verified streaming resolver that checks manifest size and SHA-256 before returning a staged file.
4. Add negative tests for missing, moved, modified, oversized, symlinked, and inaccessible objects.
5. Add tests proving TEST/PRODUCTION locator and configuration separation.
6. Reconcile the deployed Apps Script protocol before implementing any Drive adapter.
7. Run the normal repository CI and inspect the exact branch/PR state.

## 10. Explicit non-goals

This stage does not:
- connect to production Google Drive;
- deploy or modify Apps Script;
- create folders or move existing assets;
- upload, rename, overwrite, delete, or publish assets;
- populate the library with real resources;
- make the catalogue download binaries during search;
- authorize the import workflow (Stage 11) or library population (Stage 12).
