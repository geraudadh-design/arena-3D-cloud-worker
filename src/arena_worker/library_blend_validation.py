"""Read-only structural checks for Blender raw and compressed .blend headers."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


BLENDER_MAGIC = b"BLENDER"
ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
GZIP_MAGIC = b"\x1f\x8b"
LEGACY_HEADER_SIZE = 12
BLENDER_5_HEADER_SIZE = 17


@dataclass(frozen=True)
class BlendHeaderReport:
    result: str
    blender_version: str | None
    pointer_bits: int | None
    byte_order: str | None
    checks: tuple[tuple[str, str, str], ...]
    compression: str | None = None
    format_version: str | None = None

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
            "format_version": self.format_version,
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
        match = re.fullmatch(r"(>=|<=|>|<|=)(.+)", clause.strip())
        if not match:
            return False
        target = _version_tuple(match.group(2).strip())
        if target is None:
            return False
        operator = match.group(1)
        if not {
            ">=": version >= target,
            "<=": version <= target,
            ">": version > target,
            "<": version < target,
            "=": version == target,
        }[operator]:
            return False
    return True


def _parse_raw_header(header: bytes) -> tuple[str, int | None, str | None, str | None]:
    """Return normalized version, pointer bits, byte order, and header format."""
    if len(header) < LEGACY_HEADER_SIZE or header[:7] != BLENDER_MAGIC:
        raise ValueError("Invalid or truncated Blender header.")

    # Blender <= 4.x: BLENDER + pointer marker + endian marker + 3-digit version.
    if header[7:8] in (b"_", b"-"):
        pointer_bits = {b"_": 32, b"-": 64}[header[7:8]]
        byte_order = {b"v": "little", b"V": "big"}.get(header[8:9])
        version_bytes = header[9:12]
        if byte_order is None or not version_bytes.isdigit():
            raise ValueError("Invalid legacy Blender header fields.")
        major = int(version_bytes[:1])
        minor = int(version_bytes[1:])
        return f"{major}.{minor:02d}.0", pointer_bits, byte_order, "legacy-12"

    # Blender 5.0+: BLENDER + 2-digit format version + pointer + flags +
    # endian + 4-digit Blender version.
    if len(header) < BLENDER_5_HEADER_SIZE or not header[7:9].isdigit():
        raise ValueError("Unsupported or truncated Blender 5 header.")
    pointer_bits = {b"_": 32, b"-": 64}.get(header[9:10])
    byte_order = {b"v": "little", b"V": "big"}.get(header[12:13])
    version_bytes = header[13:17]
    if pointer_bits is None or byte_order is None or not version_bytes.isdigit():
        raise ValueError("Invalid Blender 5 header fields.")
    major = int(version_bytes[:1])
    minor = int(version_bytes[1:3])
    patch = int(version_bytes[3:4])
    return f"{major}.{minor}.{patch}", pointer_bits, byte_order, header[7:9].decode("ascii")


def validate_blend_header(
    asset_path: str | Path,
    *,
    compatibility_ranges: Iterable[str] = (),
    expected_pointer_bits: int | None = None,
) -> BlendHeaderReport:
    """Validate raw headers; defer compressed files to isolated Blender inspection."""
    path = Path(asset_path)
    checks: list[tuple[str, str, str]] = []

    def record(name: str, passed: bool, detail: str) -> None:
        checks.append((name, "passed" if passed else "failed", detail))

    if not path.is_file() or path.is_symlink():
        record("file_presence", False, "Regular non-symlink file not found.")
        return BlendHeaderReport("failed", None, None, None, tuple(checks))

    with path.open("rb") as stream:
        header = stream.read(BLENDER_5_HEADER_SIZE)

    if header.startswith(ZSTD_MAGIC) or header.startswith(GZIP_MAGIC):
        compression = "zstandard" if header.startswith(ZSTD_MAGIC) else "gzip"
        record(
            "compressed_blend_signature",
            True,
            f"Recognized {compression}-compressed Blender signature; version and compatibility require isolated Blender inspection.",
        )
        return BlendHeaderReport(
            "deferred", None, None, None, tuple(checks), compression
        )

    try:
        version, pointer_bits, byte_order, format_version = _parse_raw_header(header)
    except ValueError as exc:
        record("blend_header", False, str(exc))
        return BlendHeaderReport("failed", None, None, None, tuple(checks))

    record("blend_magic", True, "Blender signature found.")
    record("pointer_size", True, f"Pointer size: {pointer_bits}-bit.")
    record("byte_order", True, f"Byte order: {byte_order}.")
    record("header_format", True, f"Header format: {format_version}.")
    record("blender_version_header", True, f"Blender file version: {version}.")

    if expected_pointer_bits is not None:
        pointer_ok = pointer_bits == expected_pointer_bits
        record(
            "expected_pointer_size",
            pointer_ok,
            f"Expected {expected_pointer_bits}-bit; found {pointer_bits}-bit.",
        )

    ranges = tuple(compatibility_ranges)
    version_parts = _version_tuple(version)
    if ranges:
        range_ok = version_parts is not None and any(
            _matches_range(version_parts, expression) for expression in ranges
        )
        record(
            "blender_compatibility",
            range_ok,
            f"Detected {version}; accepted ranges: {', '.join(ranges)}.",
        )
    else:
        record("blender_compatibility", False, "No Blender compatibility range was declared.")

    passed = all(result == "passed" for _, result, _ in checks)
    return BlendHeaderReport(
        "passed" if passed else "failed",
        version,
        pointer_bits,
        byte_order,
        tuple(checks),
        None,
        format_version,
    )
