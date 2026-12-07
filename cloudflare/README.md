# ARENA Cloudflare staging foundation

This directory contains the TEST-only control-plane foundation. It is not a deployed service and it does not replace Google Drive.

## Ownership boundaries

- Google Drive remains the canonical, durable home for ARENA libraries and assets.
- GitHub stores source code and runs ephemeral CI jobs.
- Cloudflare R2 is reserved for short-lived transfer/staging objects only.
- The Worker is a control-plane entry point. It does not execute Blender or act as a permanent asset catalogue.
- D1 is optional operational job state only; the SQL schema is not required for the first R2 proof.

## Current implementation status

- `GET /health`: implemented; reports configuration and whether the R2 binding exists.
- Upload/download endpoints: intentionally not implemented yet.
- D1: schema proposal only; no database binding or deployment.
- Drive API: not connected.
- No production endpoint, Drive folder, token, or secret is referenced.

## Local validation

From this directory:

```sh
npm install
npm run check
npm test
npx wrangler deploy --dry-run
```

The health route can be exercised with Wrangler local development after the R2 binding is configured. A missing R2 bucket is not a reason to create or select a production bucket.

## Cloudflare setup gate

Before any deployment:
1. Create a dedicated TEST Cloudflare account/project context.
2. Create a private R2 bucket named `arena-staging-test`.
3. Confirm no production data or bucket is attached.
4. Add a short-lived lifecycle rule for the staging prefix in the Cloudflare dashboard.
5. Configure a separate preview bucket for local preview only.
6. Store any future API secrets in the Cloudflare/GitHub secret stores, never in Git.
7. Verify the free quota and configure fail-closed quota handling.

R2 lifecycle expiration is the safety net, not the only cleanup mechanism. The application must also clean up after jobs and tolerate missing/expired objects.

## Why transfer endpoints are absent

The next implementation must settle the exact authentication model, one-job/one-object key derivation, maximum size, content hash verification, expiry, replay prevention, and direct-to-R2 transfer strategy. Enabling a generic unauthenticated PUT/GET route would expose staging data and is deliberately avoided.
