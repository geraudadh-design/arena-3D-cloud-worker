"""Read-only structural checks for Blender .blend file headers.

This validator reads only the fixed 12-byte header. It does not launch Blender,
load scenes, execute embedded scripts, or modify the source file.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


@dataclass(frozen=True)
class BlendHeaderReport:
    result: str
    blender_version: str | None
    pointer_bits: int | None
    byte_order: str | None
    checks: tuple[tuple[str, str, str], ...]
    compression: str | None = None

    @property
    def inspection_required(self) -> bool:
        return self.result == "deferred"

    @property
    def eligible(self) -> bool:
        return self.result == "passed"

    def as_dict(self) -> dict[str, object]:
        return {
            "result": self.result,
            "eligible": self.eligible,
            "blender_version": self.blender_version,
            "pointer_bits": self.pointer_bits,
            "byte_order": self.byte_order,
            "compression": self.compression,
            "inspection_required": self.inspection_required,
            "checks": [
                {"name": name, "result": result, "detail": detail}
                for name, result, detail in self.checks
            ],
        }


def _version_tuple(value: str) -> tuple[int, int, int] | None:
    if not isinstance(value, str) or re.fullmatch(
        r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", value
    ) is None:
        return None
    return tuple(int(part) for part in value.split("."))


def _matches_range(version: tuple[int, int, int], expression: str) -> bool:
    """Support X.Y.x, exact X.Y.Z, or comma-separated SemVer comparisons."""
    if not isinstance(expression, str) or not expression.strip():
        return False
    expression = expression.strip()
    wildcard = re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.x", expression)
    if wildcard:
        return version[:2] == (int(wildcard.group(1)), int(wildcard.group(2)))
    exact = _version_tuple(expression)
    if exact is not None:
        return version == exact

    for clause in expression.split(","):
        clause = clause.strip()
        match = re.fullmatch(r"(>=|<=|>|<|=)(.+)", clause)
        if not match:
            return False
        target = _version_tuple(match.group(2).strip())
        if target is None:
            return False
        operator = match.group(1)
        valid = {
            ">=": version >= target,
            "<=": version <= target,
            ">": version > target,
            "<": version < target,
            "=": version == target,
        }[operator]
        if not valid:
            return False
    return True


def validate_blend_header(
    asset_path: str | Path,
    *,
    compatibility_ranges: Iterable[str] = (),
    expected_pointer_bits: int | None = None,
) -> BlendHeaderReport:
    """Validate the .blend magic header and declared Blender compatibility."""
    path = Path(asset_path)
    checks: list[tuple[str, str, str]] = []

    def record(name: str, passed: bool, detail: str) -> None:
        checks.append((name, "passed" if passed else "failed", detail))

    if not path.is_file() or path.is_symlink():
        record("file_presence", False, "Regular non-symlink file not found.")
        return BlendHeaderReport("failed", None, None, None, tuple(checks))

    with path.open("rb") as stream:
        header = stream.read(12)

    if len(header) != 12:
        record("header_length", False, f"Expected 12 header bytes; found {len(header)}.")
        return BlendHeaderReport("failed", None, None, None, tuple(checks))

    if header.startswith(b"\\x28\\xb5\\x2f\\xfd") or header.startswith(b"\\x1f\\x8b"):
        compression = "zstandard" if header.startswith(b"\\x28\\xb5\\x2f\\xfd") else "gzip"
        record(
            "compressed_blend_signature",
            True,
            f"Recognized {compression}-compressed Blender signature; header-only version compatibility is deferred to isolated inspection.",
        )
        return BlendHeaderReport(
            "deferred", None, None, None, tuple(checks), compression
        )

    magic_ok = header[:7] == b"BLENDER"
    record("blend_magic", magic_ok, "Blender signature found." if magic_ok else "Invalid Blender signature.")
    if not magic_ok:
        return BlendHeaderReport("failed", None, None, None, tuple(checks))

    pointer_marker = header[7:8]
    pointer_bits = {b"_": 32, b"-": 64}.get(pointer_marker)
    record("pointer_size", pointer_bits is not None, f"Pointer size: {pointer_bits or 'unknown'}.")
    if expected_pointer_bits is not None:
        pointer_ok = pointer_bits == expected_pointer_bits
        record("expected_pointer_size", pointer_ok, f"Expected {expected_pointer_bits}-bit; found {pointer_bits or 'unknown'}-bit.")

    endian_marker = header[8:9]
    byte_order = {b"v": "little", b"V": "big"}.get(endian_marker)
    record("byte_order", byte_order is not None, f"Byte order: {byte_order or 'unknown'}.")

    version_bytes = header[9:12]
    version_ok = len(version_bytes) == 3 and version_bytes.isdigit()
    version = None
    version_parts = None
    if version_ok:
        major = int(version_bytes[:1])
        minor = int(version_bytes[1:])
        version_parts = (major, minor, 0)
        version = f"{major}.{minor:02d}.0"
    record("blender_version_header", version_ok, f"Blender file version: {version or 'invalid'}.")

    ranges = tuple(compatibility_ranges)
    if ranges:
        range_ok = version_parts is not None and any(
            _matches_range(version_parts, expression) for expression in ranges
        )
        record("blender_compatibility", range_ok, f"Detected {version or 'unknown'}; accepted ranges: {', '.join(ranges)}.")
    else:
        record("blender_compatibility", False, "No Blender compatibility range was declared.")

    passed = all(result == "passed" for _, result, _ in checks)
    return BlendHeaderReport(
        "passed" if passed else "failed",
        version,
        pointer_bits,
        byte_order,
        tuple(checks),
    )
