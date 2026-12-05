"""Build a restricted Docker argv for the secure Blender inspector.

No Docker process is invoked by this module.
"""
from __future__ import annotations

import hashlib
import re
import stat
from pathlib import Path


class BlenderContainerConfigError(ValueError):
    pass


_IMAGE_RE = re.compile(r"^[A-Za-z0-9._/:+-]+@sha256:[a-f0-9]{64}$")
_HASH_RE = re.compile(r"^[a-f0-9]{64}$")


def _file(path: str | Path) -> Path:
    candidate = Path(path)
    if candidate.is_symlink():
        raise BlenderContainerConfigError("Input cannot be a symlink.")
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise BlenderContainerConfigError("Input is unavailable.") from exc
    if not resolved.is_file():
        raise BlenderContainerConfigError("Input must be a regular file.")
    return resolved


def _empty_dir(path: str | Path) -> Path:
    candidate = Path(path)
    if candidate.is_symlink():
        raise BlenderContainerConfigError("Output cannot be a symlink.")
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise BlenderContainerConfigError("Output directory must exist.") from exc
    if not resolved.is_dir() or any(resolved.iterdir()):
        raise BlenderContainerConfigError("Output directory must exist and be empty.")
    return resolved


def _digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def build_secure_blender_command(
    *,
    input_path: str | Path,
    expected_sha256: str,
    output_directory: str | Path,
    image_digest: str,
    uid: int,
    gid: int,
    memory_limit: str = "2g",
    cpu_limit: str = "2",
    pids_limit: int = 128,
) -> tuple[str, ...]:
    if not _HASH_RE.fullmatch(expected_sha256):
        raise BlenderContainerConfigError("Expected SHA-256 must be 64 lowercase hex characters.")
    if not _IMAGE_RE.fullmatch(image_digest):
        raise BlenderContainerConfigError("Image must be pinned by SHA-256 digest.")
    if any(not isinstance(v, int) or isinstance(v, bool) or v <= 0 for v in (uid, gid)):
        raise BlenderContainerConfigError("UID and GID must be positive integers.")
    if not isinstance(pids_limit, int) or isinstance(pids_limit, bool) or not 16 <= pids_limit <= 1024:
        raise BlenderContainerConfigError("PID limit must be between 16 and 1024.")
    if not re.fullmatch(r"[1-9][0-9]*(?:m|g)", memory_limit):
        raise BlenderContainerConfigError("Invalid memory limit.")
    if not re.fullmatch(r"[1-9][0-9]*(?:\.[0-9]+)?", cpu_limit):
        raise BlenderContainerConfigError("Invalid CPU limit.")

    source = _file(input_path)
    output = _empty_dir(output_directory)
    source_stat, output_stat = source.stat(), output.stat()
    if (source_stat.st_uid, source_stat.st_gid) != (uid, gid):
        raise BlenderContainerConfigError("Input ownership must match container UID/GID.")
    if not source_stat.st_mode & stat.S_IRUSR:
        raise BlenderContainerConfigError("Input must be owner-readable.")
    if (output_stat.st_uid, output_stat.st_gid) != (uid, gid):
        raise BlenderContainerConfigError("Output ownership must match container UID/GID.")
    if output_stat.st_mode & (stat.S_IWUSR | stat.S_IXUSR) != (stat.S_IWUSR | stat.S_IXUSR):
        raise BlenderContainerConfigError("Output must be owner-writable and searchable.")
    if output in source.parents:
        raise BlenderContainerConfigError("Output directory cannot contain the input.")
    if "," in str(source) or "," in str(output):
        raise BlenderContainerConfigError("Mount paths cannot contain commas.")
    if _digest(source) != expected_sha256:
        raise BlenderContainerConfigError("Input SHA-256 mismatch.")

    return (
        "docker", "run", "--rm", "--pull=never",
        "--network", "none",
        "--read-only",
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges:true",
        "--pids-limit", str(pids_limit),
        "--memory", memory_limit,
        "--cpus", cpu_limit,
        "--user", f"{uid}:{gid}",
        "--ulimit", "nofile=1024:1024",
        "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=256m",
        "--workdir", "/tmp",
        "--env", "HOME=/tmp",
        "--env", "TMPDIR=/tmp",
        "--mount", f"type=bind,source={source},target=/input/project.blend,readonly",
        "--mount", f"type=bind,source={output},target=/output",
        "--entrypoint", "/usr/bin/blender",
        image_digest,
        "--background",
        "--factory-startup",
        "--disable-autoexec",
        "--python-exit-code", "17",
        "--python", "/opt/arena/blender_inspect_secure.py",
        "--",
        "/input/project.blend",
        "/output/report.json",
    )
