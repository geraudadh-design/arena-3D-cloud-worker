"""Read-only strict JSON validation for ARENA preset resources."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


MAX_PRESET_JSON_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True)
class JsonPresetReport:
    result: str
    byte_size: int | None
    checks: tuple[tuple[str, str, str], ...]

    @property
    def eligible(self) -> bool:
        return self.result == "passed"

    def as_dict(self) -> dict[str, Any]:
        return {
            "format": "json",
            "result": self.result,
            "eligible": self.eligible,
            "byte_size": self.byte_size,
            "checks": [
                {"name": name, "result": result, "detail": detail}
                for name, result, detail in self.checks
            ],
        }


class _DuplicateKeyError(ValueError):
    pass


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKeyError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError(f"Non-standard JSON numeric constant: {value}")


def validate_json_preset(asset_path: str | Path) -> JsonPresetReport:
    """Validate a bounded UTF-8 JSON object without executing or modifying it."""
    path = Path(asset_path)
    checks: list[tuple[str, str, str]] = []

    def record(name: str, passed: bool, detail: str) -> None:
        checks.append((name, "passed" if passed else "failed", detail))

    if not path.is_file() or path.is_symlink():
        record("file_presence", False, "Regular non-symlink JSON file not found.")
        return JsonPresetReport("failed", None, tuple(checks))

    size = path.stat().st_size
    record("size_limit", size <= MAX_PRESET_JSON_BYTES, f"JSON size is {size} bytes; limit is {MAX_PRESET_JSON_BYTES}.")
    if size > MAX_PRESET_JSON_BYTES:
        return JsonPresetReport("failed", size, tuple(checks))

    try:
        raw = path.read_bytes()
        text = raw.decode("utf-8", errors="strict")
        parsed = json.loads(
            text,
            object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )
        record("utf8_json_syntax", True, "Valid UTF-8 JSON with no duplicate keys or non-standard constants.")
    except (OSError, UnicodeError, json.JSONDecodeError, _DuplicateKeyError, ValueError) as exc:
        record("utf8_json_syntax", False, f"Invalid strict JSON: {exc}.")
        return JsonPresetReport("failed", size, tuple(checks))

    is_object = isinstance(parsed, dict)
    record("root_object", is_object, "Top-level JSON object found." if is_object else "Top-level JSON value must be an object.")
    passed = all(result == "passed" for _, result, _ in checks)
    return JsonPresetReport("passed" if passed else "failed", size, tuple(checks))
