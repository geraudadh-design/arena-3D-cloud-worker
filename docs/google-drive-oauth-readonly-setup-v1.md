# Google Drive OAuth — read-only TEST connection

## Security boundary

ARENA's initial Google Drive adapter is read-only and TEST-only. It accepts one
explicit file ID; it does not list a Drive, upload, update, rename, trash, or
delete files. Google Drive remains the canonical permanent library. GitHub
Actions is temporary compute, not a storage destination.

The OAuth grant used by the owner must contain only this Drive scope:

`https://www.googleapis.com/auth/drive.readonly`

Do not grant `drive`, `drive.file`, or any write-capable scope for this
integration. The refresh-token provider caches access tokens in process memory
only. It does not write tokens to files, logs, workflow artifacts, or the
repository.

## Google Cloud setup (owner action required)

1. Use a Google Cloud project controlled by the Drive owner.
2. Enable the Google Drive API.
3. Configure the OAuth consent screen for the intended account and complete
   any required test-user verification.
4. Create an OAuth client suitable for an installed/desktop authorization
   flow. Keep its client secret private.
5. Complete the authorization flow while requesting exactly the readonly
   scope above, offline access, and explicit consent so Google can issue a
   refresh token. Use a trusted OAuth client/flow; never paste credentials or
   authorization codes into a public issue, source file, or chat.
6. Confirm the pilot file is accessible to the account that authorized the
   grant. For the first real test, use a non-production copy of the asset.

Google refresh responses do not always repeat the granted scope. The scope is
therefore a property of the original consent grant and must be verified during
authorization setup; ARENA cannot infer or elevate it from the refresh token.

## GitHub Actions secrets

Add these repository secrets manually in GitHub Settings → Secrets and
variables → Actions:

- `ARENA_GOOGLE_OAUTH_CLIENT_ID`
- `ARENA_GOOGLE_OAUTH_CLIENT_SECRET`
- `ARENA_GOOGLE_OAUTH_REFRESH_TOKEN`

Never put their values in Git, workflow YAML, issue comments, logs, artifacts,
or a command-line argument. Rotate/revoke the grant if a secret is exposed.
Do not create a production secret or authorize writes as part of this TEST
setup.

The CI tests use fake OAuth/Drive responses and do not need real secrets.
A missing secret must fail closed. Do not use the legacy Apps Script Gateway
for this connector.

## Runtime use

Construct `GoogleOAuthRefreshTokenProvider()`, then pass it as
`token_provider` to `GoogleDriveReadOnly(environment="test", ...)`. The
provider refreshes an access token as needed and keeps it in memory. The
Drive adapter then downloads the explicitly supplied file ID in bounded
chunks and returns its byte count and SHA-256.

The caller must independently compare the receipt against an approved
expected size and SHA-256 before handing the staged file to the TEST importer.
Unknown rights remain unknown and do not authorize commercial use.

## What this does not prove

- No real Google account has been authorized by this code change.
- No GitHub secret has been created or read.
- No Drive file has been accessed or changed.
- No permanent write-back to Drive, Cloudflare deployment, or production
  import has been enabled.
