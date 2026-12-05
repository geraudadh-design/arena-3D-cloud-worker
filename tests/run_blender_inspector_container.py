"""Run the synthetic inspector fixture inside the disposable CI Docker worker."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from arena_worker.library_blender_container_secure_v2 import build_secure_blender_command


def required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"Missing required CI variable: {name}")
    return value


argv = build_secure_blender_command(
    input_path=required("ARENA_INSPECTOR_INPUT_PATH"),
    expected_sha256=required("ARENA_INSPECTOR_INPUT_SHA256"),
    output_directory=required("ARENA_INSPECTOR_OUTPUT_DIR"),
    image_ref=required("ARENA_INSPECTOR_IMAGE_ID"),
    uid=int(required("ARENA_INSPECTOR_UID")),
    gid=int(required("ARENA_INSPECTOR_GID")),
)
result = subprocess.run(argv, capture_output=True, text=True, timeout=180, check=False)
if result.returncode != 0:
    print("BLENDER_CONTAINER_EXIT", result.returncode)
    print((result.stdout + "\n" + result.stderr)[-4000:])
    raise SystemExit("Isolated synthetic Blender inspection failed.")

report_path = Path(required("ARENA_INSPECTOR_OUTPUT_DIR")) / "report.json"
if not report_path.is_file() or report_path.is_symlink():
    raise SystemExit("Inspector did not create the expected report.")
if report_path.stat().st_size > 1024 * 1024:
    raise SystemExit("Inspector report exceeded the 1 MiB cap.")
report = json.loads(report_path.read_text(encoding="utf-8"))
expected_names = {"ARENA_SMOKE_CUBE", "ARENA_SMOKE_CAMERA", "ARENA_SMOKE_LIGHT"}
if not expected_names.issubset(set(report.get("object_names", []))):
    raise SystemExit("Inspector report is missing expected synthetic objects.")
if report.get("report_schema") != "arena.blender-inspection.v1":
    raise SystemExit("Inspector report schema mismatch.")
print("ARENA_BLENDER_CONTAINER_INSPECTION=PASS")
print("ARENA_BLENDER_CONTAINER_REPORT_BYTES=" + str(report_path.stat().st_size))
