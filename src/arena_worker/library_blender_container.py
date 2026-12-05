"""Build a hardened Docker command for a future Blender inspection.

This module only validates inputs and builds argv. It does not invoke Docker,
prove the host is isolated, or open a Blender project.
"""
from __future__ import annotations

import hashlib
import re
import stat
from pathlib import Path


class BlenderContainerConfigError(ValueError):
    """Raised when a container inspection configuration is unsafe or invalid."""


_IMAGE_RE = re.compile(r"^[A-Za-z0-9._/:+-]+@sha256:[a-f0-9]{64}$")
_SHA256_RE = re.compile(r"^[a-f0-9]{64}$")


def _resolved_regular_file(path: str | Path) -> Path:
    candidate = Path(path)
    if candidate.is_symlink():
        raise BlenderContainerConfigError("Input must not be a symbolic link.")
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise BlenderContainerConfigError("Input file is not accessible.") from exc
    if not resolved.is_file():
        raise BlenderContainerConfigError("Input must be a regular file.")
    return resolved


def _resolved_output_directory(path: str | Path) -> Path:
    candidate = Path(path)
    if candidate.is_symlink():
        raise BlenderContainerConfigError("Output directory must not be a symbolic link.")
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise BlenderContainerConfigError("Output directory must already exist.") from exc
    if not resolved.is_dir():
        raise BlenderContainerConfigError("Output path must be a directory.")
    if any(resolved.iterdir()):
        raise BlenderContainerConfigError("Output directory must be empty.")
    return resolved


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_blender_container_command(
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
    """Return a Docker argv tuple; no shell and no process is started."""
    if not _SHA256_RE.fullmatch(expected_sha256):
        raise BlenderContainerConfigError("Expected SHA-256 must be 64 lowercase hex characters.")
    if not _IMAGE_RE.fullmatch(image_digest):
        raise BlenderContainerConfigError("Container image must be pinned by sha256 digest.")
    if not isinstance(uid, int) or isinstance(uid, bool) or uid <= 0:
        raise BlenderContainerConfigError("Container UID must be a positive integer.")
    if not isinstance(gid, int) or isinstance(gid, bool) or gid <= 0:
        raise BlenderContainerConfigError("Container GID must be a positive integer.")
    if not isinstance(pids_limit, int) or isinstance(pids_limit, bool) or not 16 <= pids_limit <= 1024:
        raise BlenderContainerConfigError("PID limit must be between 16 and 1024.")
    if not re.fullmatch(r"[1-9][0-9]*(?:m|g)", memory_limit):
        raise BlenderContainerConfigError("Memory limit must be a positive integer followed by m or g.")
    if not re.fullmatch(r"[1-9][0-9]*(?:\.[0-9]+)?", cpu_limit):
        raise BlenderContainerConfigError("CPU limit must be a positive numeric value.")

    source = _resolved_regular_file(input_path)
    output = _resolved_output_directory(output_directory)
    source_stat = source.stat()
    output_stat = output.stat()
    if (source_stat.st_uid, source_stat.st_gid) != (uid, gid):
        raise BlenderContainerConfigError("Input must be owned by the configured container UID/GID.")
    if not source_stat.st_mode & stat.S_IRUSR:
        raise BlenderContainerConfigError("Input must be readable by the configured container user.")
    if (output_stat.st_uid, output_stat.st_gid) != (uid, gid):
        raise BlenderContainerConfigError("Output directory must be owned by the configured container UID/GID.")
    if output_stat.st_mode & (stat.S_IWUSR | stat.S_IXUSR) != (stat.S_IWUSR | stat.S_IXUSR):
        raise BlenderContainerConfigError("Output directory must be writable and searchable by the container user.")
    if source == output or output in source.parents:
        raise BlenderContainerConfigError("Output directory must not contain the input file.")
    if "," in str(source) or "," in str(output):
        raise BlenderContainerConfigError("Docker mount paths must not contain commas.")
    if _sha256(source) != expected_sha256:
        raise BlenderContainerConfigError("Input SHA-256 does not match the expected digest.")

    argv = (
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
        "--disable-autoexec",
        "--python", "/opt/arena/inspect_blend.py",
        "--",
        "/input/project.blend",
        "/output/report.json",
    )
    return argv
