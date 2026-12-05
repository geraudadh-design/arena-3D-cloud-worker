"""Read-only, schema-driven ARENA manifest loader (standard library only)."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any


class ManifestValidationError(ValueError):
    """Raised when a manifest cannot be parsed or fails CORE validation."""


DOMAIN_PREFIXES = {
    "asset": "AST", "material": "MAT", "rig": "RIG",
    "scene": "SCN", "template": "TPL", "preset": "PRE",
    "audio": "AUD", "image": "IMG", "video": "VID",
}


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
            try:
                datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError as exc:
                raise ManifestValidationError(f"{path}: invalid date-time") from exc

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value < schema.get("minimum", float("-inf")):
            raise ManifestValidationError(f"{path}: value is below minimum")

    if isinstance(value, list):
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
    """Validate a decoded manifest against the CORE schema subset used by V1."""
    if not isinstance(schema, dict) or schema.get("$schema") != "https://json-schema.org/draft/2020-12/schema":
        raise ManifestValidationError("Unsupported or invalid CORE schema.")
    _validate(manifest, schema)
    domain = manifest["domain"]
    prefix = DOMAIN_PREFIXES.get(domain)
    if prefix is None or not manifest["id"].startswith(prefix + "-"):
        raise ManifestValidationError("$.id: identifier prefix does not match domain")
    return manifest


def load_manifest(manifest_path: str | Path, schema_path: str | Path) -> dict[str, Any]:
    """Load and validate a JSON manifest; never resolves or opens its asset locator."""
    try:
        manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
        schema = json.loads(Path(schema_path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ManifestValidationError(f"Unable to read manifest or schema: {exc}") from exc
    return validate_manifest(manifest, schema)
