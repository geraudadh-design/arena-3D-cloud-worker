"""Run synthetic Blender inspection and authenticate its host-side evidence."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import secrets
import subprocess
import tempfile
from pathlib import Path

from arena_worker.library_blender_acceptance import validate_blender_inspection_acceptance
from arena_worker.library_blender_attestation import (
    create_blender_inspection_attestation,
    validate_blender_inspection_attestation,
)
from arena_worker.library_blender_container_secure_v2 import (
    build_secure_blender_command,
    validate_secure_blender_command_argv,
)
from arena_worker.library_blender_evidence import validate_blender_inspection_evidence
from arena_worker.library_lifecycle_eligibility import evaluate_library_lifecycle_readiness
from arena_worker.library_registry import LibraryRegistry
from arena_worker.library_validation_dispatch import validate_library_resource

def required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"Missing required CI variable: {name}")
    return value


input_path = Path(required("ARENA_INSPECTOR_INPUT_PATH"))
expected_sha256 = required("ARENA_INSPECTOR_INPUT_SHA256")
output_directory = Path(required("ARENA_INSPECTOR_OUTPUT_DIR"))
image_ref = required("ARENA_INSPECTOR_IMAGE_ID")
inspector_version = required("ARENA_INSPECTOR_VERSION")
run_id = required("GITHUB_RUN_ID") + ":" + required("GITHUB_RUN_ATTEMPT")
uid = int(required("ARENA_INSPECTOR_UID"))
gid = int(required("ARENA_INSPECTOR_GID"))

source_size = input_path.stat().st_size
source_digest = hashlib.sha256()
with input_path.open("rb") as stream:
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        source_digest.update(chunk)
if source_digest.hexdigest() != expected_sha256:
    raise SystemExit("Host-staged source SHA-256 differs from the workflow identity.")

with input_path.open("rb") as stream:
    header = stream.read(12)
print("ARENA_STAGED_INPUT_BYTES=" + str(source_size))
print("ARENA_STAGED_INPUT_HEADER_HEX=" + header.hex())
if not (
    header.startswith(b"BLENDER")
    or header.startswith(b"\x28\xb5\x2f\xfd")
    or header.startswith(bytes.fromhex("1f8b"))
):
    raise SystemExit("Host-staged fixture has an unsupported Blender signature.")

argv = list(build_secure_blender_command(
    input_path=input_path,
    expected_sha256=expected_sha256,
    output_directory=str(output_directory),
    image_ref=image_ref,
    uid=uid,
    gid=gid,
))
command_profile_sha256 = validate_secure_blender_command_argv(
    argv,
    input_path=input_path,
    output_directory=output_directory,
    image_ref=image_ref,
)
print("ARENA_CONTAINER_COMMAND_PROFILE_SHA256=" + command_profile_sha256)

image_index = argv.index(image_ref)
probe = argv[: image_index + 1]
probe[probe.index("--entrypoint") + 1] = "/usr/bin/sha256sum"
probe.append("/input/project.blend")
probe_result = subprocess.run(
    probe, capture_output=True, text=True, timeout=60, check=False
)
if probe_result.returncode != 0:
    print((probe_result.stdout + "\n" + probe_result.stderr)[-2000:])
    raise SystemExit("In-container input integrity preflight failed.")
container_sha256 = probe_result.stdout.split()[0] if probe_result.stdout.split() else ""
if container_sha256 != expected_sha256:
    raise SystemExit("In-container input SHA-256 differs from the staged file.")
print("ARENA_CONTAINER_MOUNT_SHA256=VERIFIED")

result = subprocess.run(argv, capture_output=True, text=True, timeout=180, check=False)
if result.returncode != 0:
    print("BLENDER_CONTAINER_EXIT", result.returncode)
    print((result.stdout + "\n" + result.stderr)[-4000:])
    raise SystemExit("Isolated synthetic Blender inspection failed.")

# The container writes as UID 10001. Once it has exited, return ownership of
# this dedicated temporary output directory to the host-side CI user.
subprocess.run(
    ["sudo", "chown", f"{os.getuid()}:{os.getgid()}", str(output_directory)],
    check=True,
)

report_path = output_directory / "report.json"
if not report_path.is_file() or report_path.is_symlink():
    raise SystemExit("Inspector did not create the expected report.")
if {item.name for item in output_directory.iterdir()} != {"report.json"}:
    raise SystemExit("Inspector created unexpected output files.")
validation = validate_blender_inspection_evidence(
    report_path,
    compatibility_ranges=("5.0.x",),
    expected_source_size_bytes=source_size,
    expected_source_sha256=expected_sha256,
)
if not validation.eligible:
    raise SystemExit("Inspector report failed evidence validation: " + ",".join(validation.errors))
if validation.blender_version != "5.0.1":
    raise SystemExit("Inspector runtime version differs from the pinned Blender 5.0.1 image.")
report = json.loads(report_path.read_text(encoding="utf-8"))
expected_names = {"ARENA_SMOKE_CUBE", "ARENA_SMOKE_CAMERA", "ARENA_SMOKE_LIGHT"}
if not expected_names.issubset(set(report.get("object_names", []))):
    raise SystemExit("Inspector report is missing expected synthetic objects.")
expected_collections = {"ARENA_SMOKE_TEMPLATE"}
if not expected_collections.issubset(set(report.get("collection_names", []))):
    raise SystemExit("Inspector report is missing the expected synthetic collection.")

# This key exists only in the trusted host process, after the container exits.
# It is never placed in the container environment, command, or mounted files.
ephemeral_signing_key = secrets.token_bytes(32)
attestation_path = output_directory / "attestation.json"
attestation_bytes = create_blender_inspection_attestation(
    report_path,
    input_path,
    image_digest=image_ref,
    inspector_version=inspector_version,
    run_id=run_id,
    signing_key=ephemeral_signing_key,
)
with attestation_path.open("xb") as stream:
    stream.write(attestation_bytes)

attestation = validate_blender_inspection_attestation(
    attestation_path,
    report_path,
    input_path,
    image_digest=image_ref,
    inspector_version=inspector_version,
    run_id=run_id,
    signing_key=ephemeral_signing_key,
)
if not attestation.eligible:
    raise SystemExit("Host-side attestation failed: " + ",".join(attestation.errors))

print("ARENA_BLENDER_CONTAINER_INSPECTION=PASS")
print("ARENA_BLENDER_CONTAINER_REPORT_BYTES=" + str(report_path.stat().st_size))
print("ARENA_BLENDER_ATTESTATION=HMAC_VERIFIED")
print("ARENA_BLENDER_ATTESTATION_BYTES=" + str(attestation_path.stat().st_size))

# End-to-end read-only lifecycle matrix using only this synthetic CI fixture.
repository_root = Path(__file__).resolve().parents[1]
schema = json.loads((repository_root / "schemas/library-entry-v1.schema.json").read_text(encoding="utf-8"))
example_manifest = json.loads((repository_root / "examples/library-entry-example.json").read_text(encoding="utf-8"))

with tempfile.TemporaryDirectory(prefix="arena-readiness-ci-") as temporary_directory:
    registry = LibraryRegistry(Path(temporary_directory) / "registry.sqlite")
    for domain in ("material", "rig", "scene", "template"):
        manifest = copy.deepcopy(example_manifest)
        manifest["domain"] = domain
        manifest["asset"]["size_bytes"] = source_size
        manifest["asset"]["sha256"] = expected_sha256
        manifest["compatibility"] = [{"application": "Blender", "version_range": "5.0.x"}]
        manifest["status"] = "draft"
        manifest["name"] = manifest["name"] + " CI fixture"
        identity = registry.allocate(domain, manifest["name"])
        manifest["id"] = identity.resource_id

        resource_report = validate_library_resource(manifest, input_path, schema)
        if resource_report.result != "deferred":
            raise SystemExit("Compressed synthetic Blender resource was not safely deferred for " + domain)

        acceptance = validate_blender_inspection_acceptance(
            manifest, input_path, report_path, attestation_path, schema,
            image_digest=image_ref, inspector_version=inspector_version,
            run_id=run_id, signing_key=ephemeral_signing_key,
        )
        if acceptance.status != "DOMAIN_VALID" or not acceptance.accepted:
            raise SystemExit("Synthetic Blender domain inspection failed for " + domain + ": " + ",".join(acceptance.errors))

        readiness = evaluate_library_lifecycle_readiness(
            manifest, resource_report, registry=registry, inspection_acceptance=acceptance,
        )
        if not readiness.eligible or readiness.proposed_status != "validated":
            raise SystemExit("Synthetic lifecycle readiness failed for " + domain + ": " + ",".join(readiness.errors))

        stored = registry.get(manifest["id"])
        if stored is None or stored.status != "draft":
            raise SystemExit("Read-only lifecycle evaluation changed SQLite status for " + domain)
        print("ARENA_DOMAIN_" + domain.upper() + "=PASS")

print("ARENA_LIFECYCLE_READINESS=READY")
print("ARENA_LIFECYCLE_PROPOSED_STATUS=validated")
print("ARENA_LIFECYCLE_REGISTRY_STATUS_AFTER_CHECK=draft")
