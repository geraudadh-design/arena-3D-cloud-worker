"""Build Docker argv using either an immutable local image ID or repo digest."""
from __future__ import annotations

import hashlib
import re
import stat
from pathlib import Path


class BlenderContainerConfigError(ValueError):
    pass


_IMAGE_REF = re.compile(
    r"^(?:[A-Za-z0-9._/:+-]+@sha256:[a-f0-9]{64}|sha256:[a-f0-9]{64})$"
)
_HASH = re.compile(r"^[a-f0-9]{64}$")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_secure_blender_command(
    *,
    input_path: str | Path,
    expected_sha256: str,
    output_directory: str | Path,
    image_ref: str,
    uid: int,
    gid: int,
    memory_limit: str = "2g",
    cpu_limit: str = "2",
    pids_limit: int = 128,
) -> tuple[str, ...]:
    if not _HASH.fullmatch(expected_sha256):
        raise BlenderContainerConfigError("Expected SHA-256 must be 64 lowercase hex characters.")
    if not _IMAGE_REF.fullmatch(image_ref):
        raise BlenderContainerConfigError("Image must be identified by immutable SHA-256.")
    if any(not isinstance(v, int) or isinstance(v, bool) or v <= 0 for v in (uid, gid)):
        raise BlenderContainerConfigError("UID and GID must be positive integers.")
    if not isinstance(pids_limit, int) or isinstance(pids_limit, bool) or not 16 <= pids_limit <= 1024:
        raise BlenderContainerConfigError("PID limit must be between 16 and 1024.")
    if not re.fullmatch(r"[1-9][0-9]*(?:m|g)", memory_limit):
        raise BlenderContainerConfigError("Invalid memory limit.")
    memory_value = int(memory_limit[:-1]) * (1024 ** 2 if memory_limit.endswith("m") else 1024 ** 3)
    if not 128 * 1024 ** 2 <= memory_value <= 16 * 1024 ** 3:
        raise BlenderContainerConfigError("Memory limit must be between 128 MiB and 16 GiB.")
    if not re.fullmatch(r"[1-9][0-9]*(?:\.[0-9]+)?", cpu_limit):
        raise BlenderContainerConfigError("Invalid CPU limit.")
    if not 0.25 <= float(cpu_limit) <= 8:
        raise BlenderContainerConfigError("CPU limit must be between 0.25 and 8.")

    source_arg, output_arg = Path(input_path), Path(output_directory)
    if source_arg.is_symlink() or output_arg.is_symlink():
        raise BlenderContainerConfigError("Input and output cannot be symbolic links.")
    try:
        source = source_arg.resolve(strict=True)
        output = output_arg.resolve(strict=True)
    except OSError as exc:
        raise BlenderContainerConfigError("Input and output paths must exist.") from exc
    if not source.is_file():
        raise BlenderContainerConfigError("Input must be a regular file.")
    if not output.is_dir() or any(output.iterdir()):
        raise BlenderContainerConfigError("Output must be an existing empty directory.")
    source_stat, output_stat = source.stat(), output.stat()
    if (source_stat.st_uid, source_stat.st_gid) != (uid, gid):
        raise BlenderContainerConfigError("Input owner must match container UID/GID.")
    source_mode = stat.S_IMODE(source_stat.st_mode)
    if not source_mode & stat.S_IRUSR:
        raise BlenderContainerConfigError("Input must be owner-readable.")
    if source_stat.st_nlink != 1:
        raise BlenderContainerConfigError("Input must not be a hard-linked file.")
    if source_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH):
        raise BlenderContainerConfigError("Input must be non-writable and non-executable.")
    if (output_stat.st_uid, output_stat.st_gid) != (uid, gid):
        raise BlenderContainerConfigError("Output owner must match container UID/GID.")
    output_mode = stat.S_IMODE(output_stat.st_mode)
    if output_mode & (stat.S_IWUSR | stat.S_IXUSR) != (stat.S_IWUSR | stat.S_IXUSR):
        raise BlenderContainerConfigError("Output must be owner-writable and searchable.")
    if output_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise BlenderContainerConfigError("Output must not be group- or world-writable.")
    if (
        output in source.parents
        or any("," in str(path) or "\n" in str(path) or "\r" in str(path) for path in (source, output))
    ):
        raise BlenderContainerConfigError("Unsafe mount path relationship or delimiter.")
    if _sha256(source) != expected_sha256:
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
        image_ref,
        "--background",
        "--factory-startup",
        "--disable-autoexec",
        "--python-exit-code", "17",
        "--python", "/opt/arena/blender_inspect_secure.py",
        "--",
        "/input/project.blend",
        "/output/report.json",
    )
