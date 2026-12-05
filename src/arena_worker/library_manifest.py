"""Read-only, strict ARENA CORE manifest loader (standard library only)."""

from __future__ import annotations

import json
import os
import re
import stat
from datetime import datetime
from pathlib import Path
from typing import Any

MAX_MANIFEST_BYTES = 1024 * 1024
MAX_SCHEMA_BYTES = 512 * 1024
_DATE_TIME_PATTERN = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]+)?(?:Z|[+-][0-9]{2}:[0-9]{2})$"
)


class ManifestValidationError(ValueError):
    """Raised when a manifest cannot be parsed or fails CORE validation."""


class _DuplicateKeyError(ValueError):
    """Raised when a JSON object contains the same key more than once."""


DOMAIN_PREFIXES = {
    "asset": "AST", "material": "MAT", "rig": "RIG",
    "scene": "SCN", "template": "TPL", "preset": "PRE",
    "audio": "AUD", "image": "IMG", "video": "VID",
}


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKeyError(f"duplicate JSON object key: {key}")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError(f"Non-standard JSON constant: {value}")


def _read_json_object(path: str | Path, *, limit: int, label: str) -> dict[str, Any]:
    """Read one bounded regular file without following a symlink."""
    source = Path(path)
    try:
        before = source.lstat()
        if stat.S_ISLNK(before.st_mode) or not stat.S_ISREG(before.st_mode):
            raise ManifestValidationError(f"{label}: file must be regular and not a symlink")
        if before.st_size > limit:
            raise ManifestValidationError(f"{label}: size limit exceeded")

        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(source, flags)
        with os.fdopen(descriptor, "rb") as stream:
            opened = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(opened.st_mode)
                or (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino)
            ):
                raise ManifestValidationError(f"{label}: file changed before read")
            raw = stream.read(limit + 1)
            after = os.fstat(stream.fileno())

        if len(raw) > limit:
            raise ManifestValidationError(f"{label}: size limit exceeded")
        if (
            len(raw) != after.st_size
            or before.st_size != after.st_size
            or (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino)
        ):
            raise ManifestValidationError(f"{label}: file changed during read")

        decoded = raw.decode("utf-8", errors="strict")
        value = json.loads(
            decoded,
            object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )
        if not isinstance(value, dict):
            raise ManifestValidationError(f"{label}: JSON root must be an object")
        return value
    except ManifestValidationError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError, _DuplicateKeyError, ValueError) as exc:
        raise ManifestValidationError(f"Unable to read {label}: {exc}") from exc


def _matches_type(value: Any, expected: str) -> bool:
    checks = {
        "object": lambda v: isinstance(v, dict),
        "array": lambda v: isinstance(v, list),
        "string": lambda v: isinstance(v, str),
        "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
        "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
        "boolean": lambda v: isinstance(v, bool),
    }
    return expected not in checks or checks[expected](value)


def _validate(value: Any, schema: dict[str, Any], path: str = "$") -> None:
    expected = schema.get("type")
    if expected and not _matches_type(value, expected):
        raise ManifestValidationError(f"{path}: expected {expected}")

    if "const" in schema and value != schema["const"]:
        raise ManifestValidationError(f"{path}: value does not match required constant")
    if "enum" in schema and value not in schema["enum"]:
        raise ManifestValidationError(f"{path}: value is not in the allowed set")

    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            raise ManifestValidationError(f"{path}: string is too short")
        if len(value) > schema.get("maxLength", float("inf")):
            raise ManifestValidationError(f"{path}: string is too long")
        pattern = schema.get("pattern")
        if pattern and re.fullmatch(pattern, value) is None:
            raise ManifestValidationError(f"{path}: string format is invalid")
        if schema.get("format") == "date-time":
            if _DATE_TIME_PATTERN.fullmatch(value) is None:
                raise ManifestValidationError(f"{path}: invalid date-time")
            try:
                parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError as exc:
                raise ManifestValidationError(f"{path}: invalid date-time") from exc
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise ManifestValidationError(f"{path}: date-time timezone is required")

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value < schema.get("minimum", float("-inf")):
            raise ManifestValidationError(f"{path}: value is below minimum")
        if value > schema.get("maximum", float("inf")):
            raise ManifestValidationError(f"{path}: value is above maximum")

    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            raise ManifestValidationError(f"{path}: array has too few items")
        if len(value) > schema.get("maxItems", float("inf")):
            raise ManifestValidationError(f"{path}: array has too many items")
        if schema.get("uniqueItems") and len(value) != len({json.dumps(v, sort_keys=True) for v in value}):
            raise ManifestValidationError(f"{path}: duplicate array items")
        item_schema = schema.get("items")
        if item_schema:
            for index, item in enumerate(value):
                _validate(item, item_schema, f"{path}[{index}]")

    if isinstance(value, dict):
        required = schema.get("required", [])
        for key in required:
            if key not in value:
                raise ManifestValidationError(f"{path}: missing required field '{key}'")
        properties = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            extras = set(value) - set(properties)
            if extras:
                raise ManifestValidationError(f"{path}: unexpected fields {sorted(extras)}")
        for key, item in value.items():
            if key in properties:
                _validate(item, properties[key], f"{path}.{key}")


def validate_manifest(manifest: Any, schema: dict[str, Any]) -> dict[str, Any]:
    """Validate a decoded manifest against the supported CORE V1 schema subset."""
    if not isinstance(schema, dict) or schema.get("$schema") != "https://json-schema.org/draft/2020-12/schema":
        raise ManifestValidationError("Unsupported or invalid CORE schema.")
    if not isinstance(manifest, dict):
        raise ManifestValidationError("$: manifest root must be an object")
    _validate(manifest, schema)
    domain = manifest["domain"]
    prefix = DOMAIN_PREFIXES.get(domain)
    if prefix is None or not manifest["id"].startswith(prefix + "-"):
        raise ManifestValidationError("$.id: identifier prefix does not match domain")
    return manifest


def load_manifest(manifest_path: str | Path, schema_path: str | Path) -> dict[str, Any]:
    """Load and validate a bounded JSON manifest; never resolves its asset locator."""
    manifest = _read_json_object(
        manifest_path, limit=MAX_MANIFEST_BYTES, label="manifest"
    )
    schema = _read_json_object(
        schema_path, limit=MAX_SCHEMA_BYTES, label="schema"
    )
    return validate_manifest(manifest, schema)
