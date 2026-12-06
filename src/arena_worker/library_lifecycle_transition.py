"""Recoverable draft -> validated lifecycle transition for ARENA manifests.

SQLite and the manifest filesystem are separate durability domains. This module
uses a SQLite intent journal plus atomic same-directory manifest replacement;
it does not claim a cross-store atomic transaction.
"""
from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .library_lifecycle_eligibility import LifecycleReadinessReport
from .library_manifest import (
    MAX_MANIFEST_BYTES, MAX_SCHEMA_BYTES, _read_json_object,
    _reject_constant, _unique_object, validate_manifest,
)
from .library_registry import LibraryRegistry


class LifecycleTransitionError(RuntimeError):
    """A lifecycle transition was rejected or could not be safely completed."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read_manifest_bytes(path: Path) -> tuple[bytes, os.stat_result]:
    try:
        before = path.lstat()
        if stat.S_ISLNK(before.st_mode) or not stat.S_ISREG(before.st_mode):
            raise LifecycleTransitionError("Manifest must be a regular non-symlink file.")
        if before.st_size > MAX_MANIFEST_BYTES:
            raise LifecycleTransitionError("Manifest exceeds the CORE size limit.")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as stream:
            opened = os.fstat(stream.fileno())
            if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
                raise LifecycleTransitionError("Manifest changed before it could be read.")
            raw = stream.read(MAX_MANIFEST_BYTES + 1)
            after = os.fstat(stream.fileno())
        if len(raw) > MAX_MANIFEST_BYTES or len(raw) != after.st_size:
            raise LifecycleTransitionError("Manifest changed or exceeded its size limit.")
        if (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino):
            raise LifecycleTransitionError("Manifest identity changed during read.")
        return raw, before
    except LifecycleTransitionError:
        raise
    except OSError as exc:
        raise LifecycleTransitionError(f"Unable to safely read manifest: {exc}") from exc


def _atomic_replace_manifest(path: Path, content: bytes, mode: int) -> None:
    if len(content) > MAX_MANIFEST_BYTES:
        raise LifecycleTransitionError("Updated manifest exceeds the CORE size limit.")
    fd, temporary_name = tempfile.mkstemp(prefix=".arena-lifecycle-", dir=str(path.parent))
    temporary = Path(temporary_name)
    try:
        os.fchmod(fd, stat.S_IMODE(mode))
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory_fd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except Exception:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise


class LibraryLifecycleTransitions:
    """Journaled lifecycle writer; recovery is idempotent and fail-closed."""

    def __init__(self, registry: LibraryRegistry):
        self.registry = registry
        with self.registry._connect() as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS library_lifecycle_journal (
                    operation_id TEXT PRIMARY KEY,
                    resource_id TEXT NOT NULL,
                    manifest_path TEXT NOT NULL,
                    old_sha256 TEXT NOT NULL,
                    new_sha256 TEXT NOT NULL,
                    new_manifest_json TEXT NOT NULL,
                    state TEXT NOT NULL CHECK(state IN ('pending', 'completed', 'blocked')),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    error TEXT
                )
            """)
            connection.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS one_pending_lifecycle_transition
                ON library_lifecycle_journal(resource_id) WHERE state = 'pending'
            """)

    def transition_to_validated(
        self,
        manifest_path: str | Path,
        schema_path: str | Path,
        readiness: LifecycleReadinessReport,
        *,
        expected_manifest_sha256: str,
    ) -> str:
        """Promote one eligible draft manifest and registry row; return operation ID."""
        if not isinstance(readiness, LifecycleReadinessReport) or not (
            readiness.eligible and readiness.result == "ready"
            and readiness.current_status == "draft"
            and readiness.proposed_status == "validated" and readiness.resource_id
        ):
            raise LifecycleTransitionError("A ready draft LifecycleReadinessReport is required.")
        if not isinstance(expected_manifest_sha256, str) or len(expected_manifest_sha256) != 64:
            raise LifecycleTransitionError("A 64-character expected manifest SHA-256 is required.")

        path = Path(manifest_path)
        old_bytes, file_stat = _read_manifest_bytes(path)
        try:
            manifest = json.loads(
                old_bytes.decode("utf-8", errors="strict"),
                object_pairs_hook=_unique_object, parse_constant=_reject_constant,
            )
            schema = _read_json_object(
                schema_path, limit=MAX_SCHEMA_BYTES, label="schema"
            )
            validate_manifest(manifest, schema)
        except Exception as exc:
            raise LifecycleTransitionError(f"Manifest or schema validation failed: {exc}") from exc
        old_hash = hashlib.sha256(old_bytes).hexdigest()
        if old_hash != expected_manifest_sha256:
            raise LifecycleTransitionError("Manifest changed since readiness was evaluated.")
        if manifest.get("id") != readiness.resource_id or manifest.get("status") != "draft":
            raise LifecycleTransitionError("Manifest identity or lifecycle status is stale.")

        registry_entry = self.registry.get(readiness.resource_id)
        if registry_entry is None or (
            registry_entry.status != "draft"
            or registry_entry.domain != manifest.get("domain")
            or registry_entry.name != str(manifest.get("name", "")).strip()
        ):
            raise LifecycleTransitionError("SQLite registry identity/status does not match the draft manifest.")

        updated = dict(manifest)
        updated["status"] = "validated"
        new_bytes = (json.dumps(updated, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
        if len(new_bytes) > MAX_MANIFEST_BYTES:
            raise LifecycleTransitionError("Updated manifest exceeds the CORE size limit.")
        # The status is the only changed field; validate the exact replacement object.
        decoded = json.loads(
            new_bytes.decode("utf-8"), object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )
        validate_manifest(decoded, schema)

        operation_id = str(uuid.uuid4())
        now = _utc_now()
        with self.registry._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current = connection.execute(
                "SELECT status, domain, name FROM library_resources WHERE resource_id = ?",
                (readiness.resource_id,),
            ).fetchone()
            pending = connection.execute(
                "SELECT operation_id FROM library_lifecycle_journal WHERE resource_id = ? AND state = 'pending'",
                (readiness.resource_id,),
            ).fetchone()
            if current is None or current["status"] != "draft" or pending is not None:
                connection.rollback()
                raise LifecycleTransitionError("Concurrent or stale lifecycle transition detected.")
            if current["domain"] != manifest.get("domain") or current["name"] != str(manifest.get("name", "")).strip():
                connection.rollback()
                raise LifecycleTransitionError("Registry identity changed before journal creation.")
            connection.execute("""
                INSERT INTO library_lifecycle_journal
                (operation_id, resource_id, manifest_path, old_sha256, new_sha256,
                 new_manifest_json, state, created_at, updated_at, error)
                VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, NULL)
            """, (
                operation_id, readiness.resource_id, str(path.resolve()),
                old_hash, hashlib.sha256(new_bytes).hexdigest(),
                new_bytes.decode("utf-8"), now, now,
            ))
            connection.commit()

        latest_bytes, latest_stat = _read_manifest_bytes(path)
        if hashlib.sha256(latest_bytes).hexdigest() != old_hash:
            raise LifecycleTransitionError(
                "Manifest changed after the journal was created; pending operation requires recovery."
            )
        _atomic_replace_manifest(path, new_bytes, latest_stat.st_mode)
        self._finalize(operation_id)
        return operation_id

    def _finalize(self, operation_id: str) -> None:
        with self.registry._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT resource_id, state FROM library_lifecycle_journal WHERE operation_id = ?",
                (operation_id,),
            ).fetchone()
            if row is None:
                connection.rollback()
                raise LifecycleTransitionError("Lifecycle journal operation was not found.")
            if row["state"] == "completed":
                connection.commit()
                return
            if row["state"] != "pending":
                connection.rollback()
                raise LifecycleTransitionError("Lifecycle journal operation is not recoverable.")
            cursor = connection.execute(
                "UPDATE library_resources SET status = 'validated' WHERE resource_id = ? AND status = 'draft'",
                (row["resource_id"],),
            )
            if cursor.rowcount == 0:
                current = connection.execute(
                    "SELECT status FROM library_resources WHERE resource_id = ?",
                    (row["resource_id"],),
                ).fetchone()
                if current is None or current["status"] != "validated":
                    connection.rollback()
                    raise LifecycleTransitionError("Registry status changed unexpectedly; transition remains pending.")
            connection.execute(
                "UPDATE library_lifecycle_journal SET state = 'completed', updated_at = ?, error = NULL WHERE operation_id = ?",
                (_utc_now(), operation_id),
            )
            connection.commit()

    @staticmethod
    def _validate_journal_manifest(raw: bytes, resource_id: str, expected_status: str) -> None:
        try:
            manifest = json.loads(
                raw.decode("utf-8", errors="strict"),
                object_pairs_hook=_unique_object,
                parse_constant=_reject_constant,
            )
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            raise LifecycleTransitionError("Journal manifest content is not strict JSON.") from exc
        if not isinstance(manifest, dict):
            raise LifecycleTransitionError("Journal manifest root must be an object.")
        if manifest.get("id") != resource_id or manifest.get("status") != expected_status:
            raise LifecycleTransitionError("Journal manifest identity or lifecycle state is inconsistent.")

    def recover_pending(
        self,
        *,
        allowed_manifest_directory: str | Path | None = None,
    ) -> tuple[str, ...]:
        """Recover pending transitions; optionally confine writes to one manifest directory.

        Catalogue recovery supplies its configured directory. Direct recovery
        callers may omit it only when they already control the journal authority
        and the manifest path boundary.
        """
        allowed_root: Path | None = None
        if allowed_manifest_directory is not None:
            root = Path(allowed_manifest_directory)
            try:
                root_stat = root.lstat()
                if stat.S_ISLNK(root_stat.st_mode) or not stat.S_ISDIR(root_stat.st_mode):
                    raise LifecycleTransitionError(
                        "Allowed manifest directory must be a real, non-symlink directory."
                    )
                allowed_root = root.resolve(strict=True)
            except OSError as exc:
                raise LifecycleTransitionError(
                    f"Allowed manifest directory cannot be resolved: {exc}"
                ) from exc

        with self.registry._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM library_lifecycle_journal WHERE state = 'pending' ORDER BY created_at, operation_id"
            ).fetchall()
        recovered: list[str] = []
        for row in rows:
            operation_id = row["operation_id"]
            path = Path(row["manifest_path"])
            try:
                if allowed_root is not None:
                    resolved_path = path.resolve(strict=True)
                    if resolved_path.parent != allowed_root:
                        raise LifecycleTransitionError(
                            "Journal manifest path is outside the catalogue manifest directory."
                        )

                current_bytes, file_stat = _read_manifest_bytes(path)
                current_hash = hashlib.sha256(current_bytes).hexdigest()
                if current_hash == row["old_sha256"]:
                    self._validate_journal_manifest(
                        current_bytes, row["resource_id"], "draft"
                    )
                    if not isinstance(row["new_manifest_json"], str):
                        raise LifecycleTransitionError("Journal target content is not text.")
                    target = row["new_manifest_json"].encode("utf-8")
                    if hashlib.sha256(target).hexdigest() != row["new_sha256"]:
                        raise LifecycleTransitionError("Journal target content hash is invalid.")
                    self._validate_journal_manifest(
                        target, row["resource_id"], "validated"
                    )
                    _atomic_replace_manifest(path, target, file_stat.st_mode)
                elif current_hash == row["new_sha256"]:
                    if not isinstance(row["new_manifest_json"], str):
                        raise LifecycleTransitionError("Journal target content is not text.")
                    target = row["new_manifest_json"].encode("utf-8")
                    if target != current_bytes:
                        raise LifecycleTransitionError("Journal target bytes do not match the manifest.")
                    self._validate_journal_manifest(
                        current_bytes, row["resource_id"], "validated"
                    )
                else:
                    raise LifecycleTransitionError(
                        "Manifest matches neither journaled before nor after state."
                    )
                self._finalize(operation_id)
                recovered.append(operation_id)
            except Exception as exc:
                with self.registry._connect() as connection:
                    connection.execute(
                        "UPDATE library_lifecycle_journal SET state = 'blocked', updated_at = ?, error = ? WHERE operation_id = ? AND state = 'pending'",
                        (_utc_now(), str(exc)[:500], operation_id),
                    )
        return tuple(recovered)
