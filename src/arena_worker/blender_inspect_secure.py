"""Bounded, allowlisted Blender metadata inspector for the isolated runtime.

Blender 5 defaults to Zstandard-compressed .blend files. This script accepts
raw Blender, Zstandard, and legacy gzip signatures, then lets the pinned
Blender runtime parse the project inside the disposable container.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

INPUT_PATH = Path("/input/project.blend")
OUTPUT_PATH = Path("/output/report.json")
BLENDER_MAGIC = b"BLENDER"
ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
GZIP_MAGIC = b"\x1f\x8b"
MAX_REPORT_BYTES = 1024 * 1024
MAX_INPUT_BYTES = 2 * 1024 * 1024 * 1024
MAX_ITEMS_PER_GROUP = 5000
MAX_NAME_LENGTH = 256


def _safe_name(value: Any) -> str:
    return str(value)[:MAX_NAME_LENGTH]


def _bounded_names(items: Any) -> tuple[list[str], int]:
    names: list[str] = []
    count = 0
    for item in items:
        count += 1
        if len(names) < MAX_ITEMS_PER_GROUP:
            names.append(_safe_name(getattr(item, "name", "")))
    names.sort()
    return names, count


def build_allowlisted_report(
    bpy_module: Any, *, source_size_bytes: int, source_sha256: str
) -> dict[str, Any]:
    scenes, scene_count = _bounded_names(bpy_module.data.scenes)
    collections, collection_count = _bounded_names(bpy_module.data.collections)
    materials, material_count = _bounded_names(bpy_module.data.materials)

    armatures: list[dict[str, Any]] = []
    armature_count = 0
    for item in bpy_module.data.armatures:
        armature_count += 1
        if len(armatures) < MAX_ITEMS_PER_GROUP:
            armatures.append({
                "name": _safe_name(item.name),
                "bone_count": len(item.bones),
            })
    armatures.sort(key=lambda item: item["name"])

    object_names: list[str] = []
    object_count = 0
    object_type_counts: dict[str, int] = {}
    for item in bpy_module.data.objects:
        object_count += 1
        kind = _safe_name(item.type)
        object_type_counts[kind] = object_type_counts.get(kind, 0) + 1
        if len(object_names) < MAX_ITEMS_PER_GROUP:
            object_names.append(_safe_name(item.name))
    object_names.sort()

    return {
        "report_schema": "arena.blender-inspection.v1",
        "source": {"size_bytes": source_size_bytes, "sha256": source_sha256},
        "blender_version": _safe_name(bpy_module.app.version_string),
        "counts": {
            "scenes": scene_count,
            "collections": collection_count,
            "objects": object_count,
            "materials": material_count,
            "armatures": armature_count,
            "images": len(bpy_module.data.images),
            "linked_libraries": len(bpy_module.data.libraries),
        },
        "scene_names": scenes,
        "collection_names": collections,
        "object_names": object_names,
        "object_type_counts": dict(sorted(object_type_counts.items())),
        "material_names": materials,
        "armatures": armatures,
        "truncated": {
            "scenes": scene_count > MAX_ITEMS_PER_GROUP,
            "collections": collection_count > MAX_ITEMS_PER_GROUP,
            "objects": object_count > MAX_ITEMS_PER_GROUP,
            "materials": material_count > MAX_ITEMS_PER_GROUP,
            "armatures": armature_count > MAX_ITEMS_PER_GROUP,
        },
    }


def _parse_paths(argv: list[str]) -> tuple[Path, Path]:
    if len(argv) != 2:
        raise ValueError("ARGUMENT_COUNT")
    input_path, output_path = map(Path, argv)
    if input_path != INPUT_PATH or output_path != OUTPUT_PATH:
        raise ValueError("PATHS_NOT_FIXED")
    if input_path.is_symlink() or output_path.is_symlink():
        raise ValueError("SYMLINK")
    if not input_path.is_file():
        raise ValueError("INPUT_MISSING")
    input_size = input_path.stat().st_size
    if input_size < 12:
        raise ValueError("INPUT_TOO_SMALL")
    if input_size > MAX_INPUT_BYTES:
        raise ValueError("INPUT_TOO_LARGE")
    if output_path.exists() or not output_path.parent.is_dir():
        raise ValueError("OUTPUT_INVALID")
    with input_path.open("rb") as stream:
        signature = stream.read(12)
    if not (
        signature.startswith(BLENDER_MAGIC)
        or signature.startswith(ZSTD_MAGIC)
        or signature.startswith(GZIP_MAGIC)
    ):
        raise ValueError("BLEND_SIGNATURE_INVALID")
    return input_path, output_path


def main() -> int:
    stage = "arguments"
    try:
        stage = "argument_validation"
        if sys.argv.count("--") != 1:
            raise ValueError("ARGUMENT_SEPARATOR_INVALID")
        separator = sys.argv.index("--")
        stage = "path_validation"
        input_path, output_path = _parse_paths(sys.argv[separator + 1 :])

        stage = "source_identity"
        source_size_bytes = input_path.stat().st_size
        if source_size_bytes > MAX_INPUT_BYTES:
            raise ValueError("INPUT_TOO_LARGE")
        source_digest = hashlib.sha256()
        source_bytes_read = 0
        with input_path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                source_bytes_read += len(chunk)
                if source_bytes_read > MAX_INPUT_BYTES:
                    raise ValueError("INPUT_TOO_LARGE")
                source_digest.update(chunk)
        if source_bytes_read != source_size_bytes:
            raise ValueError("INPUT_CHANGED_DURING_HASH")
        source_sha256 = source_digest.hexdigest()

        stage = "open_project"
        import bpy
        result = bpy.ops.wm.open_mainfile(
            filepath=str(input_path),
            load_ui=False,
            use_scripts=False,
        )
        if "FINISHED" not in result:
            raise RuntimeError("OPEN_NOT_FINISHED")

        stage = "extract_metadata"
        report = build_allowlisted_report(
            bpy,
            source_size_bytes=source_size_bytes,
            source_sha256=source_sha256,
        )
        encoded = (
            json.dumps(report, ensure_ascii=True, allow_nan=False, sort_keys=True)
            + "\n"
        ).encode("utf-8")
        if len(encoded) > MAX_REPORT_BYTES:
            raise ValueError("REPORT_TOO_LARGE")

        stage = "write_report"
        with output_path.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(encoded.decode("utf-8"))
        return 0
    except Exception as exc:
        reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        print(f"ARENA_INSPECTOR_ERROR:{stage}:{reason}", file=sys.stderr)
        return 17


if __name__ == "__main__":
    raise SystemExit(main())
