-- Optional operational job ledger. Not the canonical ARENA asset catalogue.
-- Google Drive remains the durable source of truth for assets.
-- Apply only if/when a demonstrated need for cross-run job state exists.

CREATE TABLE IF NOT EXISTS staging_jobs (
  job_id TEXT PRIMARY KEY,
  state TEXT NOT NULL CHECK (state IN ('requested', 'staging', 'processing', 'completed', 'failed', 'expired')),
  object_key TEXT,
  source_drive_file_id TEXT,
  expected_sha256 TEXT,
  actual_sha256 TEXT,
  size_bytes INTEGER CHECK (size_bytes IS NULL OR size_bytes >= 0),
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_staging_jobs_state_expiry
  ON staging_jobs(state, expires_at);
