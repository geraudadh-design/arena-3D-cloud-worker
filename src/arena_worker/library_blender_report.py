"""Strict, bounded validation for allowlisted Blender inspection reports."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MAX_BLENDER_REPORT_BYTES = 1024 * 1024
MAX_REPORT_ITEMS = 5000
MAX_REPORT_NAME_LENGTH = 256

_TOP_LEVEL_KEYS = {
    "report_schema", "source", "blender_version", "counts", "scene_names",
    "collection_names", "object_names", "object_type_counts",
    "material_names", "armatures", "truncated",
}
_COUNT_KEYS = {
    "scenes", "collections", "objects", "materials", "armatures",
    "images", "linked_libraries",
}
_LIST_COUNT_KEYS = {
    "scene_names": "scenes",
    "collection_names": "collections",
    "object_names": "objects",
    "material_names": "materials",
}
_TRUNCATED_KEYS = {"scenes", "collections", "objects", "materials", "armatures"}


@dataclass(frozen=True)
class BlenderReportValidation:
    result: str
    byte_size: int | None
    errors: tuple[str, ...]

    @property
    def eligible(self) -> bool:
        return self.result == "passed"

    def as_dict(self) -> dict[str, Any]:
        return {
            "format": "arena.blender-inspection.v1",
            "result": self.result,
            "eligible": self.eligible,
            "byte_size": self.byte_size,
            "errors": list(self.errors),
        }


class _DuplicateKeyError(ValueError):
    pass


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKeyError
        result[key] = value
    return result


def _reject_constant(_value: str) -> None:
    raise ValueError("Non-standard JSON constant")


def _is_count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _validate_report(data: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["root_must_be_object"]
    if set(data) != _TOP_LEVEL_KEYS:
        errors.append("top_level_fields_invalid")
    if data.get("report_schema") != "arena.blender-inspection.v1":
        errors.append("report_schema_invalid")
    source = data.get("source")
    if not isinstance(source, dict) or set(source) != {"size_bytes", "sha256"}:
        errors.append("source_fields_invalid")
    else:
        if not _is_count(source.get("size_bytes")) or source["size_bytes"] < 12:
            errors.append("source_size_invalid")
        if not isinstance(source.get("sha256"), str) or re.fullmatch(r"[a-f0-9]{64}", source["sha256"]) is None:
            errors.append("source_sha256_invalid")
    version = data.get("blender_version")
    if not isinstance(version, str) or not 1 <= len(version) <= MAX_REPORT_NAME_LENGTH:
        errors.append("blender_version_invalid")

    counts = data.get("counts")
    if not isinstance(counts, dict) or set(counts) != _COUNT_KEYS:
        errors.append("counts_fields_invalid")
        counts = {}
    for key in _COUNT_KEYS:
        if not _is_count(counts.get(key)):
            errors.append(f"count_invalid:{key}")

    for field, count_key in _LIST_COUNT_KEYS.items():
        values = data.get(field)
        if not isinstance(values, list) or len(values) > MAX_REPORT_ITEMS:
            errors.append(f"list_invalid:{field}")
            continue
        if any(
            not isinstance(value, str) or len(value) > MAX_REPORT_NAME_LENGTH
            for value in values
        ):
            errors.append(f"list_item_invalid:{field}")
        expected_count = counts.get(count_key)
        if _is_count(expected_count) and len(values) > expected_count:
            errors.append(f"list_exceeds_count:{field}")

    object_types = data.get("object_type_counts")
    if not isinstance(object_types, dict) or len(object_types) > 64:
        errors.append("object_type_counts_invalid")
        object_types = {}
    type_counts_valid = True
    for name, count in object_types.items():
        if (
            not isinstance(name, str)
            or not 1 <= len(name) <= MAX_REPORT_NAME_LENGTH
            or not _is_count(count)
        ):
            type_counts_valid = False
            break
    if not type_counts_valid:
        errors.append("object_type_entry_invalid")
    elif _is_count(counts.get("objects")) and sum(object_types.values()) != counts["objects"]:
        errors.append("object_type_total_mismatch")

    armatures = data.get("armatures")
    if not isinstance(armatures, list) or len(armatures) > MAX_REPORT_ITEMS:
        errors.append("list_invalid:armatures")
    else:
        if _is_count(counts.get("armatures")) and len(armatures) > counts["armatures"]:
            errors.append("list_exceeds_count:armatures")
        for item in armatures:
            if (
                not isinstance(item, dict)
                or set(item) != {"name", "bone_count"}
                or not isinstance(item.get("name"), str)
                or len(item["name"]) > MAX_REPORT_NAME_LENGTH
                or not _is_count(item.get("bone_count"))
            ):
                errors.append("armature_entry_invalid")
                break

    truncated = data.get("truncated")
    if not isinstance(truncated, dict) or set(truncated) != _TRUNCATED_KEYS:
        errors.append("truncated_fields_invalid")
    else:
        truncation_lists = dict(_LIST_COUNT_KEYS)
        truncation_lists["armatures"] = "armatures"
        for field, count_key in truncation_lists.items():
            values = data.get(field)
            total = counts.get(count_key)
            if (
                isinstance(values, list)
                and _is_count(total)
                and truncated.get(count_key) is not (total > len(values))
            ):
                errors.append(f"truncation_flag_mismatch:{count_key}")

    return errors


def validate_blender_inspection_report(
    report_path: str | Path,
) -> BlenderReportValidation:
    """Validate one bounded report file; never follows symlinks or executes content."""
    path = Path(report_path)
    try:
        if path.is_symlink() or not path.is_file():
            return BlenderReportValidation("failed", None, ("report_file_invalid",))
        # Read at most limit + 1 bytes. A prior stat() followed by read_bytes()
        # would allow a file-growth race to bypass the memory bound.
        with path.open("rb") as stream:
            raw = stream.read(MAX_BLENDER_REPORT_BYTES + 1)
        size = len(raw)
        if size > MAX_BLENDER_REPORT_BYTES:
            return BlenderReportValidation("failed", size, ("report_size_limit_exceeded",))
        text = raw.decode("utf-8", errors="strict")
        data = json.loads(
            text,
            object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )
    except (OSError, UnicodeError, json.JSONDecodeError, _DuplicateKeyError, ValueError):
        return BlenderReportValidation("failed", None, ("report_json_invalid",))

    errors = tuple(_validate_report(data))
    return BlenderReportValidation(
        "passed" if not errors else "failed",
        size,
        errors,
    )
