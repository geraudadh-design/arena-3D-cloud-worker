"""Build Docker argv using either an immutable local image ID or repo digest."""
from __future__ import annotations

import hashlib
import json
import re
import stat
from pathlib import Path

from .library_blender_limits import MAX_BLEND_INPUT_BYTES


class BlenderContainerConfigError(ValueError):
    pass


_IMAGE_REF = re.compile(
    r"^(?:[A-Za-z0-9._/:+-]+@sha256:[a-f0-9]{64}|sha256:[a-f0-9]{64})$"
)
_HASH = re.compile(r"^[a-f0-9]{64}$")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    total = 0
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            total += len(chunk)
            if total > MAX_BLEND_INPUT_BYTES:
                raise BlenderContainerConfigError("Input exceeds the configured Blender inspection size limit.")
            digest.update(chunk)
    return digest.hexdigest()



def validate_secure_blender_command_argv(
    argv: tuple[str, ...] | list[str],
    *,
    input_path: str | Path,
    output_directory: str | Path,
    image_ref: str,
) -> str:
    """Validate the exact restricted command profile and fingerprint its argv."""
    if not isinstance(argv, (tuple, list)) or any(not isinstance(item, str) for item in argv):
        raise BlenderContainerConfigError("Container command argv must be a string sequence.")
    source_arg, output_arg = Path(input_path), Path(output_directory)
    if source_arg.is_symlink() or output_arg.is_symlink():
        raise BlenderContainerConfigError("Attested input and output paths cannot be symbolic links.")
    try:
        source = source_arg.resolve(strict=True)
        output = output_arg.resolve(strict=True)
    except OSError as exc:
        raise BlenderContainerConfigError("Attested input and output paths must exist.") from exc
    if not source.is_file() or not output.is_dir():
        raise BlenderContainerConfigError("Attested input/output types are invalid.")

    values: dict[str, str] = {}
    for flag in ("--network", "--cap-drop", "--security-opt", "--pids-limit", "--memory",
                 "--cpus", "--user", "--ulimit", "--tmpfs", "--workdir", "--entrypoint"):
        if argv.count(flag) != 1:
            raise BlenderContainerConfigError("Secure command is missing or duplicates a required flag.")
        index = argv.index(flag)
        if index + 1 >= len(argv):
            raise BlenderContainerConfigError("Secure command flag has no value.")
        values[flag] = argv[index + 1]
    try:
        uid_text, gid_text = values["--user"].split(":", 1)
        uid, gid = int(uid_text), int(gid_text)
        pids_limit = int(values["--pids-limit"])
    except (ValueError, TypeError):
        raise BlenderContainerConfigError("Secure command identity/resource values are invalid.") from None
    if uid <= 0 or gid <= 0 or not 16 <= pids_limit <= 1024:
        raise BlenderContainerConfigError("Secure command identity/resource values are out of bounds.")
    memory_limit, cpu_limit = values["--memory"], values["--cpus"]
    if not re.fullmatch(r"[1-9][0-9]*(?:m|g)", memory_limit):
        raise BlenderContainerConfigError("Secure command memory value is invalid.")
    memory_value = int(memory_limit[:-1]) * (1024 ** 2 if memory_limit.endswith("m") else 1024 ** 3)
    if not 128 * 1024 ** 2 <= memory_value <= 16 * 1024 ** 3:
        raise BlenderContainerConfigError("Secure command memory value is out of bounds.")
    if not re.fullmatch(r"[1-9][0-9]*(?:\.[0-9]+)?", cpu_limit) or not 0.25 <= float(cpu_limit) <= 8:
        raise BlenderContainerConfigError("Secure command CPU value is out of bounds.")

    expected = (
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
    if tuple(argv) != expected:
        raise BlenderContainerConfigError("Command argv does not match the restricted Blender isolation profile.")
    encoded = json.dumps(list(argv), ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()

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
    if source_stat.st_size > MAX_BLEND_INPUT_BYTES:
        raise BlenderContainerConfigError("Input exceeds the configured Blender inspection size limit.")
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
