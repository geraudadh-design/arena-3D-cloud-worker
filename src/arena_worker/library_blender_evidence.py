"""Validate Blender inspection report schema, compatibility, and source binding.

This does not launch Blender, stage assets, or prove the identity of the runner.
When expected source values are supplied, it checks that the report names those
exact bytes by size and SHA-256.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .library_blend_validation import _matches_range, _version_tuple
from .library_blender_report import (
    MAX_BLENDER_REPORT_BYTES,
    _DuplicateKeyError,
    _reject_constant,
    _unique_object,
    _validate_report,
)


@dataclass(frozen=True)
class BlenderInspectionEvidenceReport:
    result: str
    eligible: bool
    blender_version: str | None
    report_sha256: str | None
    byte_size: int | None
    errors: tuple[str, ...]
    source_size_bytes: int | None = None
    source_sha256: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "format": "arena.blender-inspection-evidence.v1",
            "result": self.result,
            "eligible": self.eligible,
            "blender_version": self.blender_version,
            "report_sha256": self.report_sha256,
            "byte_size": self.byte_size,
            "source_size_bytes": self.source_size_bytes,
            "source_sha256": self.source_sha256,
            "errors": list(self.errors),
        }


def validate_blender_inspection_evidence(
    report_path: str | Path,
    *,
    compatibility_ranges: Iterable[str],
    expected_source_size_bytes: int | None = None,
    expected_source_sha256: str | None = None,
) -> BlenderInspectionEvidenceReport:
    """Validate report schema/version and optionally bind it to exact source bytes."""
    path = Path(report_path)
    if path.is_symlink() or not path.is_file():
        return BlenderInspectionEvidenceReport(
            "failed", False, None, None, None, ("report_file_invalid",)
        )

    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_BLENDER_REPORT_BYTES + 1)
    except OSError:
        return BlenderInspectionEvidenceReport(
            "failed", False, None, None, None, ("report_read_failed",)
        )

    size = len(raw)
    if size > MAX_BLENDER_REPORT_BYTES:
        return BlenderInspectionEvidenceReport(
            "failed", False, None, hashlib.sha256(raw).hexdigest(), size,
            ("report_size_limit_exceeded",),
        )

    try:
        decoded = raw.decode("utf-8", errors="strict")
        data = json.loads(
            decoded,
            object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )
    except (UnicodeError, json.JSONDecodeError, _DuplicateKeyError, ValueError):
        return BlenderInspectionEvidenceReport(
            "failed", False, None, hashlib.sha256(raw).hexdigest(), size,
            ("report_json_invalid",),
        )

    errors = list(_validate_report(data))
    source = data.get("source") if isinstance(data, dict) else None
    expected_identity_supplied = (
        expected_source_size_bytes is not None or expected_source_sha256 is not None
    )
    if not expected_identity_supplied:
        errors.append("expected_source_identity_required")
    else:
        if expected_source_size_bytes is None or expected_source_sha256 is None:
            errors.append("expected_source_identity_incomplete")
        else:
            if (
                not isinstance(expected_source_size_bytes, int)
                or isinstance(expected_source_size_bytes, bool)
                or expected_source_size_bytes < 12
            ):
                errors.append("expected_source_size_invalid")
            elif isinstance(source, dict) and source.get("size_bytes") != expected_source_size_bytes:
                errors.append("source_size_mismatch")
            if (
                not isinstance(expected_source_sha256, str)
                or re.fullmatch(r"[a-f0-9]{64}", expected_source_sha256) is None
            ):
                errors.append("expected_source_sha256_invalid")
            elif isinstance(source, dict) and source.get("sha256") != expected_source_sha256:
                errors.append("source_sha256_mismatch")

    version_text = data.get("blender_version") if isinstance(data, dict) else None
    version = _version_tuple(version_text) if isinstance(version_text, str) else None
    ranges = tuple(compatibility_ranges)

    if not ranges:
        errors.append("blender_compatibility_not_declared")
    elif version is None or not any(_matches_range(version, item) for item in ranges):
        errors.append("blender_version_outside_declared_ranges")

    digest = hashlib.sha256(raw).hexdigest()
    source_size = source.get("size_bytes") if isinstance(source, dict) else None
    source_sha256 = source.get("sha256") if isinstance(source, dict) else None
    return BlenderInspectionEvidenceReport(
        "passed" if not errors else "failed",
        not errors,
        version_text if isinstance(version_text, str) else None,
        digest,
        size,
        tuple(errors),
        source_size if isinstance(source_size, int) and not isinstance(source_size, bool) else None,
        source_sha256 if isinstance(source_sha256, str) else None,
    )
