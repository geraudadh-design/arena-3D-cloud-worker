"""Persistent, collision-safe identifier registry for ARENA libraries.

The registry reserves identities only. It does not create, move, read, or
upload asset files. SQLite is used as a small transactional ledger; a future
storage adapter can preserve this API without changing ID semantics.
"""

from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


DOMAIN_PREFIXES = {
    "asset": "AST",
    "material": "MAT",
    "rig": "RIG",
    "scene": "SCN",
    "template": "TPL",
    "preset": "PRE",
    "audio": "AUD",
    "image": "IMG",
    "video": "VID",
}
VALID_STATUSES = {"draft", "validated", "deprecated", "quarantined"}
_ID_PATTERN = re.compile(r"^(AST|MAT|RIG|SCN|TPL|PRE|AUD|IMG|VID)-[0-9]{6}$")


class RegistryValidationError(ValueError):
    """Raised when a requested registry operation is invalid."""


@dataclass(frozen=True)
class ResourceIdentity:
    resource_id: str
    domain: str
    name: str
    status: str
    created_at: str


class LibraryRegistry:
    """Allocate and query permanent ARENA resource identities.

    The database path is explicit: constructing a registry is the point at
    which its SQLite ledger is initialized. No default path or Drive access
    is assumed.
    """

    def __init__(self, database_path: str | Path):
        self.database_path = str(database_path)
        self._initialize()

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(
            self.database_path,
            timeout=15,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS library_resources (
                    resource_id TEXT PRIMARY KEY,
                    domain TEXT NOT NULL,
                    sequence INTEGER NOT NULL CHECK(sequence > 0),
                    name TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(
                        status IN ('draft', 'validated', 'deprecated', 'quarantined')
                    ),
                    created_at TEXT NOT NULL,
                    UNIQUE(domain, sequence)
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS library_counters (
                    domain TEXT PRIMARY KEY,
                    next_sequence INTEGER NOT NULL CHECK(next_sequence > 0)
                )
                """
            )
            connection.execute(
                """
                CREATE TRIGGER IF NOT EXISTS prevent_library_resource_delete
                BEFORE DELETE ON library_resources
                BEGIN
                    SELECT RAISE(ABORT, 'ARENA resource identities are permanent');
                END
                """
            )
            connection.execute(
                """
                CREATE TRIGGER IF NOT EXISTS prevent_library_identity_rewrite
                BEFORE UPDATE OF resource_id, domain, sequence, created_at
                ON library_resources
                BEGIN
                    SELECT RAISE(ABORT, 'ARENA resource identity fields are immutable');
                END
                """
            )

    @staticmethod
    def _validate_domain(domain: str) -> str:
        if not isinstance(domain, str) or domain not in DOMAIN_PREFIXES:
            raise RegistryValidationError("Unsupported ARENA library domain.")
        return domain

    @staticmethod
    def _validate_name(name: str) -> str:
        if not isinstance(name, str):
            raise RegistryValidationError("Resource name must be text.")
        cleaned = name.strip()
        if not cleaned or len(cleaned) > 160:
            raise RegistryValidationError("Resource name must contain 1 to 160 characters.")
        return cleaned

    def allocate(self, domain: str, name: str) -> ResourceIdentity:
        """Reserve the next never-reused ID for a resource."""
        domain = self._validate_domain(domain)
        name = self._validate_name(name)
        prefix = DOMAIN_PREFIXES[domain]
        created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "INSERT OR IGNORE INTO library_counters(domain, next_sequence) VALUES (?, 1)",
                (domain,),
            )
            row = connection.execute(
                "SELECT next_sequence FROM library_counters WHERE domain = ?",
                (domain,),
            ).fetchone()
            sequence = int(row["next_sequence"])
            if sequence > 999999:
                raise RegistryValidationError("ID sequence limit reached for this domain.")

            resource_id = f"{prefix}-{sequence:06d}"
            connection.execute(
                """
                INSERT INTO library_resources
                    (resource_id, domain, sequence, name, status, created_at)
                VALUES (?, ?, ?, ?, 'draft', ?)
                """,
                (resource_id, domain, sequence, name, created_at),
            )
            connection.execute(
                "UPDATE library_counters SET next_sequence = ? WHERE domain = ?",
                (sequence + 1, domain),
            )
            connection.commit()

        return ResourceIdentity(
            resource_id=resource_id,
            domain=domain,
            name=name,
            status="draft",
            created_at=created_at,
        )

    def get(self, resource_id: str) -> ResourceIdentity | None:
        if not isinstance(resource_id, str) or not _ID_PATTERN.fullmatch(resource_id):
            raise RegistryValidationError("Resource ID format is invalid.")
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT resource_id, domain, name, status, created_at
                FROM library_resources WHERE resource_id = ?
                """,
                (resource_id,),
            ).fetchone()
        if row is None:
            return None
        return ResourceIdentity(
            resource_id=row["resource_id"],
            domain=row["domain"],
            name=row["name"],
            status=row["status"],
            created_at=row["created_at"],
        )

    def list_ids(self, domain: str | None = None) -> tuple[str, ...]:
        if domain is not None:
            domain = self._validate_domain(domain)
        query = "SELECT resource_id FROM library_resources"
        parameters: tuple[str, ...] = ()
        if domain is not None:
            query += " WHERE domain = ?"
            parameters = (domain,)
        query += " ORDER BY domain, sequence"
        with self._connect() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return tuple(row["resource_id"] for row in rows)

    def search(
        self,
        *,
        query: str | None = None,
        domain: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> tuple[ResourceIdentity, ...]:
        """Search the metadata catalogue without touching stored asset files.

        Query matches an exact resource ID or a case-insensitive substring of
        the resource name. SQL wildcard characters in user input are escaped.
        Results are stable-sorted by domain and sequence.
        """
        if domain is not None:
            domain = self._validate_domain(domain)
        if status is not None:
            if not isinstance(status, str) or status not in VALID_STATUSES:
                raise RegistryValidationError("Unsupported resource status.")
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 500:
            raise RegistryValidationError("Search limit must be an integer from 1 to 500.")
        if query is not None:
            if not isinstance(query, str):
                raise RegistryValidationError("Search query must be text.")
            query = query.strip()
            if len(query) > 160:
                raise RegistryValidationError("Search query must not exceed 160 characters.")

        clauses: list[str] = []
        parameters: list[object] = []
        if domain is not None:
            clauses.append("domain = ?")
            parameters.append(domain)
        if status is not None:
            clauses.append("status = ?")
            parameters.append(status)
        if query:
            escaped = (
                query.replace("\\", "\\\\")
                .replace("%", "\\%")
                .replace("_", "\\_")
            )
            clauses.append("(resource_id = ? COLLATE NOCASE OR name LIKE ? ESCAPE '\\\\' COLLATE NOCASE)")
            parameters.extend((query, f"%{escaped}%"))

        sql = (
            "SELECT resource_id, domain, name, status, created_at "
            "FROM library_resources"
        )
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY domain, sequence LIMIT ?"
        parameters.append(limit)

        with self._connect() as connection:
            rows = connection.execute(sql, parameters).fetchall()
        return tuple(
            ResourceIdentity(
                resource_id=row["resource_id"],
                domain=row["domain"],
                name=row["name"],
                status=row["status"],
                created_at=row["created_at"],
            )
            for row in rows
        )
