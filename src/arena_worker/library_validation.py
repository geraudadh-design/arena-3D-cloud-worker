"""Local, read-only binary validation for ARENA CORE resources.

This module never resolves storage locators and never changes manifests or files.
Callers must provide an already retrieved local file path explicitly.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .library_manifest import ManifestValidationError, validate_manifest


@dataclass(frozen=True)
class ValidationCheck:
    name: str
    result: str
    detail: str


@dataclass(frozen=True)
class ValidationReport:
    resource_id: str
    result: str
    eligible: bool
    checks: tuple[ValidationCheck, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "resource_id": self.resource_id,
            "result": self.result,
            "eligible": self.eligible,
            "checks": [
                {"name": item.name, "result": item.result, "detail": item.detail}
                for item in self.checks
            ],
        }


def _version_tuple(value: str) -> tuple[int, int, int] | None:
    if not isinstance(value, str) or re.fullmatch(
        r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", value
    ) is None:
        return None
    return tuple(int(part) for part in value.split("."))


def _dependency_satisfies(version: str, constraint: str) -> bool:
    actual = _version_tuple(version)
    if actual is None or not isinstance(constraint, str):
        return False
    if constraint == "*":
        return True
    operator = "="
    expected_text = constraint
    for candidate in (">=", "<=", ">", "<", "="):
        if constraint.startswith(candidate):
            operator = candidate
            expected_text = constraint[len(candidate):]
            break
    expected = _version_tuple(expected_text)
    if expected is None:
        return False
    return {
        "=": actual == expected,
        ">=": actual >= expected,
        "<=": actual <= expected,
        ">": actual > expected,
        "<": actual < expected,
    }[operator]


def validate_local_asset(
    manifest: dict[str, Any],
    asset_path: str | Path,
    schema: dict[str, Any],
    *,
    dependency_manifests: Iterable[dict[str, Any]] = (),
) -> ValidationReport:
    """Check a local binary against CORE metadata without mutating anything.

    Supported dependency constraints: exact SemVer, >=, <=, >, <, or '*'.
    A successful report is evidence only; it does not change manifest lifecycle.
    """
    validate_manifest(manifest, schema)
    checks: list[ValidationCheck] = []

    def record(name: str, passed: bool, detail: str) -> None:
        checks.append(ValidationCheck(name, "passed" if passed else "failed", detail))

    path = Path(asset_path)
    safe_file = path.is_file() and not path.is_symlink()
    record("file_presence", safe_file, "Regular local file found." if safe_file else "File is missing, not regular, or is a symlink.")

    if safe_file:
        expected_size = manifest["asset"]["size_bytes"]
        actual_size = path.stat().st_size
        record("byte_size", actual_size == expected_size, f"Expected {expected_size} bytes; found {actual_size}.")

        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        actual_hash = digest.hexdigest()
        expected_hash = manifest["asset"]["sha256"]
        record("sha256", actual_hash == expected_hash, "SHA-256 matches metadata." if actual_hash == expected_hash else "SHA-256 does not match metadata.")

        expected_format = manifest["asset"]["format"].casefold()
        actual_format = path.suffix.lstrip(".").casefold()
        record("file_format", actual_format == expected_format, f"Expected .{expected_format}; found .{actual_format or '[none]'}.")

    rights = manifest["licensing"]["rights_status"]
    rights_ok = rights in {"owned", "licensed", "public_domain", "user_authorized"}
    record("usage_rights", rights_ok, f"Rights status: {rights}.")

    available: dict[str, dict[str, Any]] = {}
    duplicate_ids: set[str] = set()
    for dependency in dependency_manifests:
        if isinstance(dependency, dict) and isinstance(dependency.get("id"), str):
            if dependency["id"] in available:
                duplicate_ids.add(dependency["id"])
            available[dependency["id"]] = dependency

    for index, dependency in enumerate(manifest["dependencies"]):
        if not dependency["required"]:
            continue
        dependency_id = dependency["resource_id"]
        candidate = available.get(dependency_id)
        if candidate is None or dependency_id in duplicate_ids:
            record(f"dependency_{index}", False, f"Required dependency {dependency_id} is missing or ambiguous.")
            continue
        try:
            validate_manifest(candidate, schema)
            valid_manifest = True
        except ManifestValidationError:
            valid_manifest = False
        version_ok = valid_manifest and _dependency_satisfies(
            candidate.get("version", ""), dependency["version_constraint"]
        )
        dependency_ok = (
            valid_manifest
            and candidate.get("status") == "validated"
            and version_ok
        )
        record(
            f"dependency_{index}",
            dependency_ok,
            f"Required dependency {dependency_id}: status={candidate.get('status', 'invalid')}, version={candidate.get('version', 'unknown')}, constraint={dependency['version_constraint']}.",
        )

    passed = bool(checks) and all(item.result == "passed" for item in checks)
    return ValidationReport(
        resource_id=manifest["id"],
        result="passed" if passed else "failed",
        eligible=passed,
        checks=tuple(checks),
    )
