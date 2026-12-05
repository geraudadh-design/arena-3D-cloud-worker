

## 13. CORE manifest and lifecycle hardening — Stage 7

The standard-library manifest loader now rejects duplicate JSON object keys and
non-standard numeric constants, requires an object root, and reads manifests
and schemas through bounded regular-file reads. Symlinked inputs, files above
the configured limits (1 MiB for a manifest and 512 KiB for a schema), and
files that change size or identity during the read fail closed. Date-time
fields must use an RFC 3339-style timestamp with an explicit UTC offset.
The V1 schema-subset validator also enforces array item bounds and numeric
maximums when those constraints are declared.

Lifecycle readiness remains deliberately read-only. It verifies manifest and
registry identity/status agreement, validation results, domain declaration,
and signed Blender evidence where required. A ready result is only a
proposal to move a resource from draft to validated; it does not update SQLite
or rewrite a manifest. CORE V1 does not yet provide a cross-store atomic commit
for the manifest and registry, so callers must not treat readiness as a
completed lifecycle transition. Production use remains blocked until a
separately reviewed persistence workflow can update both authoritative
records consistently. Invalid non-object lifecycle input is reported as
blocked rather than causing an attribute error.
