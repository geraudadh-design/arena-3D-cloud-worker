"""Allowlisted Blender metadata inspector; intended only inside the isolated image.

The script opens one staged project with automatic scripts disabled by the
launcher, extracts bounded metadata, and writes one new JSON report.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

INPUT_PATH = Path("/input/project.blend")
OUTPUT_PATH = Path("/output/report.json")
MAX_REPORT_BYTES = 1024 * 1024
MAX_ITEMS_PER_GROUP = 5000
MAX_NAME_LENGTH = 256


def _safe_name(value: Any) -> str:
    text = str(value)
    return text[:MAX_NAME_LENGTH]


def _bounded_names(items: Any) -> tuple[list[str], int]:
    names = sorted(_safe_name(getattr(item, "name", "")) for item in items)
    return names[:MAX_ITEMS_PER_GROUP], len(names)


def build_allowlisted_report(bpy_module: Any) -> dict[str, Any]:
    """Extract only named/count metadata; never read arbitrary custom properties."""
    scenes, scene_count = _bounded_names(bpy_module.data.scenes)
    collections, collection_count = _bounded_names(bpy_module.data.collections)
    materials, material_count = _bounded_names(bpy_module.data.materials)
    armatures = []
    for item in bpy_module.data.armatures:
        armatures.append({
            "name": _safe_name(item.name),
            "bone_count": len(item.bones),
        })
    armatures.sort(key=lambda item: item["name"])
    armature_count = len(armatures)
    objects = list(bpy_module.data.objects)
    object_type_counts: dict[str, int] = {}
    for item in objects:
        kind = _safe_name(item.type)
        object_type_counts[kind] = object_type_counts.get(kind, 0) + 1
    object_names, object_count = _bounded_names(objects)

    return {
        "report_schema": "arena.blender-inspection.v1",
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
        "armatures": armatures[:MAX_ITEMS_PER_GROUP],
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
        raise ValueError("Expected exactly an input project and output report path.")
    input_path = Path(argv[0])
    output_path = Path(argv[1])
    if input_path != INPUT_PATH or output_path != OUTPUT_PATH:
        raise ValueError("Only the fixed isolated input and output paths are permitted.")
    if input_path.is_symlink() or output_path.is_symlink():
        raise ValueError("Symbolic links are not permitted.")
    if not input_path.is_file() or input_path.stat().st_size < 12:
        raise ValueError("Input project is missing or too small.")
    if output_path.exists():
        raise ValueError("Report output already exists.")
    if output_path.parent != Path("/output") or not output_path.parent.is_dir():
        raise ValueError("Report directory is unavailable.")
    with input_path.open("rb") as stream:
        header = stream.read(12)
    if len(header) != 12 or header[:7] != b"BLENDER":
        raise ValueError("Input does not have a recognized Blender header.")
    return input_path, output_path


def main() -> int:
    try:
        input_path, output_path = _parse_paths(sys.argv[sys.argv.index("--") + 1 :])
        import bpy  # Imported only in the Blender runtime.
        bpy.ops.wm.open_mainfile(
            filepath=str(input_path),
            load_ui=False,
            use_scripts=False,
        )
        report = build_allowlisted_report(bpy)
        encoded = (
            json.dumps(report, ensure_ascii=True, allow_nan=False, sort_keys=True)
            + "\n"
        ).encode("utf-8")
        if len(encoded) > MAX_REPORT_BYTES:
            raise ValueError("Inspection report exceeds the configured size limit.")
        with output_path.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(encoded.decode("utf-8"))
        return 0
    except Exception as exc:
        # Do not expose file contents, arbitrary exception payloads, or paths.
        print(f"ARENA_INSPECTOR_ERROR:{type(exc).__name__}", file=sys.stderr)
        return 17


if __name__ == "__main__":
    raise SystemExit(main())
