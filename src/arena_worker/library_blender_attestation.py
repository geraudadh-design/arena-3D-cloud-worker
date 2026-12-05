"""HMAC-authenticated binding for isolated Blender inspection evidence.

The signing key must be held by the trusted host-side launcher and must never
be mounted into or passed to the Blender container. CI currently uses an
ephemeral key to test the protocol; persistent deployments need managed keys.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .library_blender_limits import MAX_BLEND_INPUT_BYTES
from .library_blender_report import (
    MAX_BLENDER_REPORT_BYTES,
    _DuplicateKeyError,
    _reject_constant,
    _unique_object,
    validate_blender_inspection_report,
)

ATTESTATION_SCHEMA = "arena.blender-inspection-attestation.v2"
MAX_ATTESTATION_BYTES = 16 * 1024
MIN_SIGNING_KEY_BYTES = 32
_IMAGE_DIGEST = re.compile(r"sha256:[a-f0-9]{64}")
_SHA256 = re.compile(r"[a-f0-9]{64}")
_KEY_ID = re.compile(r"[a-f0-9]{16}")
_RUN_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}")


@dataclass(frozen=True)
class BlenderAttestationValidation:
    result: str
    eligible: bool
    attestation_sha256: str | None
    errors: tuple[str, ...]
    key_id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "format": ATTESTATION_SCHEMA,
            "result": self.result,
            "eligible": self.eligible,
            "attestation_sha256": self.attestation_sha256,
            "key_id": self.key_id,
            "errors": list(self.errors),
        }


def _read_regular_file(path: str | Path, *, limit: int) -> bytes:
    target = Path(path)
    if target.is_symlink() or not target.is_file():
        raise ValueError("file_invalid")
    with target.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("file_size_limit_exceeded")
    return raw


def _file_identity(path: str | Path, *, limit: int) -> tuple[int, str]:
    target = Path(path)
    if target.is_symlink() or not target.is_file():
        raise ValueError("file_invalid")
    size = target.stat().st_size
    if size > limit:
        raise ValueError("file_size_limit_exceeded")
    digest = hashlib.sha256()
    bytes_read = 0
    with target.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            bytes_read += len(chunk)
            if bytes_read > limit:
                raise ValueError("file_size_limit_exceeded")
            digest.update(chunk)
    if bytes_read != size:
        raise ValueError("file_changed_during_read")
    return size, digest.hexdigest()


def _report_source_identity(report_path: str | Path) -> dict[str, Any]:
    raw = _read_regular_file(report_path, limit=MAX_BLENDER_REPORT_BYTES)
    data = json.loads(
        raw.decode("utf-8", errors="strict"),
        object_pairs_hook=_unique_object,
        parse_constant=_reject_constant,
    )
    source = data.get("source") if isinstance(data, dict) else None
    if not isinstance(source, dict):
        raise ValueError("report_source_identity_invalid")
    return source


def _canonical_json(value: dict[str, Any]) -> bytes:
    return json.dumps(
        value, ensure_ascii=True, allow_nan=False, sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _validate_key(signing_key: bytes) -> None:
    if not isinstance(signing_key, bytes) or len(signing_key) < MIN_SIGNING_KEY_BYTES:
        raise ValueError("signing_key_invalid")


def create_blender_inspection_attestation(
    report_path: str | Path,
    source_path: str | Path,
    *,
    image_digest: str,
    inspector_version: str,
    run_id: str,
    signing_key: bytes,
) -> bytes:
    """Create a signed sidecar binding report, source, image, inspector and run.

    Call this only in the trusted host process after the isolated container
    exits. The key is never part of the container command or its mounts.
    """
    _validate_key(signing_key)
    if not isinstance(image_digest, str) or _IMAGE_DIGEST.fullmatch(image_digest) is None:
        raise ValueError("image_digest_invalid")
    if not isinstance(inspector_version, str) or not 1 <= len(inspector_version) <= 128:
        raise ValueError("inspector_version_invalid")
    if not isinstance(run_id, str) or _RUN_ID.fullmatch(run_id) is None:
        raise ValueError("run_id_invalid")

    report_validation = validate_blender_inspection_report(report_path)
    if not report_validation.eligible:
        raise ValueError("report_invalid")
    source_size, source_sha256 = _file_identity(source_path, limit=MAX_BLEND_INPUT_BYTES)
    embedded_source = _report_source_identity(report_path)
    if embedded_source != {"size_bytes": source_size, "sha256": source_sha256}:
        raise ValueError("report_source_identity_mismatch")
    report_size, report_sha256 = _file_identity(
        report_path, limit=MAX_BLENDER_REPORT_BYTES
    )
    key_id = hashlib.sha256(signing_key).hexdigest()[:16]
    payload = {
        "schema": ATTESTATION_SCHEMA,
        "key_id": key_id,
        "source": {"size_bytes": source_size, "sha256": source_sha256},
        "report": {"size_bytes": report_size, "sha256": report_sha256},
        "inspector": {
            "image_digest": image_digest,
            "version": inspector_version,
        },
        "run_id": run_id,
    }
    signature = hmac.new(signing_key, _canonical_json(payload), hashlib.sha256).hexdigest()
    envelope = {
        "algorithm": "HMAC-SHA256",
        "payload": payload,
        "signature": signature,
    }
    encoded = _canonical_json(envelope) + b"\n"
    if len(encoded) > MAX_ATTESTATION_BYTES:
        raise ValueError("attestation_size_limit_exceeded")
    return encoded


def validate_blender_inspection_attestation(
    attestation_path: str | Path,
    report_path: str | Path,
    source_path: str | Path,
    *,
    image_digest: str,
    inspector_version: str,
    run_id: str,
    signing_key: bytes,
) -> BlenderAttestationValidation:
    """Verify HMAC and independently recompute all bound identities."""
    try:
        _validate_key(signing_key)
        raw = _read_regular_file(attestation_path, limit=MAX_ATTESTATION_BYTES)
        data = json.loads(
            raw.decode("utf-8", errors="strict"),
            object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )
    except (OSError, UnicodeError, json.JSONDecodeError, _DuplicateKeyError, ValueError) as exc:
        reason = str(exc) if str(exc) in {
            "signing_key_invalid", "file_invalid", "file_size_limit_exceeded"
        } else "attestation_json_invalid"
        return BlenderAttestationValidation("failed", False, None, (reason,))

    errors: list[str] = []
    if not isinstance(data, dict) or set(data) != {"algorithm", "payload", "signature"}:
        return BlenderAttestationValidation(
            "failed", False, hashlib.sha256(raw).hexdigest(),
            ("attestation_fields_invalid",),
        )
    payload = data.get("payload")
    if data.get("algorithm") != "HMAC-SHA256" or not isinstance(payload, dict):
        errors.append("attestation_algorithm_or_payload_invalid")
        payload = {}

    expected_payload_keys = {"schema", "key_id", "source", "report", "inspector", "run_id"}
    if set(payload) != expected_payload_keys:
        errors.append("attestation_payload_fields_invalid")
    if payload.get("schema") != ATTESTATION_SCHEMA:
        errors.append("attestation_schema_invalid")
    key_id = payload.get("key_id")
    if not isinstance(key_id, str) or _KEY_ID.fullmatch(key_id) is None:
        errors.append("attestation_key_id_invalid")
    elif key_id != hashlib.sha256(signing_key).hexdigest()[:16]:
        errors.append("key_id_mismatch")

    source = payload.get("source")
    report = payload.get("report")
    inspector = payload.get("inspector")
    if not isinstance(source, dict) or set(source) != {"size_bytes", "sha256"}:
        errors.append("attestation_source_invalid")
        source = {}
    if not isinstance(report, dict) or set(report) != {"size_bytes", "sha256"}:
        errors.append("attestation_report_invalid")
        report = {}
    if not isinstance(inspector, dict) or set(inspector) != {"image_digest", "version"}:
        errors.append("attestation_inspector_invalid")
        inspector = {}

    try:
        source_size, source_sha256 = _file_identity(source_path, limit=MAX_BLEND_INPUT_BYTES)
        report_validation = validate_blender_inspection_report(report_path)
        report_size, report_sha256 = _file_identity(
            report_path, limit=MAX_BLENDER_REPORT_BYTES
        )
        if not report_validation.eligible:
            errors.append("report_invalid")
        embedded_source = _report_source_identity(report_path)
        if embedded_source != {"size_bytes": source_size, "sha256": source_sha256}:
            errors.append("report_source_identity_mismatch")
        if source.get("size_bytes") != source_size or source.get("sha256") != source_sha256:
            errors.append("source_identity_mismatch")
        if report.get("size_bytes") != report_size or report.get("sha256") != report_sha256:
            errors.append("report_identity_mismatch")
    except (OSError, ValueError):
        errors.append("bound_file_invalid")

    if inspector.get("image_digest") != image_digest:
        errors.append("image_digest_mismatch")
    if inspector.get("version") != inspector_version:
        errors.append("inspector_version_mismatch")
    if payload.get("run_id") != run_id:
        errors.append("run_id_mismatch")

    signature = data.get("signature")
    if not isinstance(signature, str) or _SHA256.fullmatch(signature) is None:
        errors.append("signature_invalid")
    else:
        expected_signature = hmac.new(
            signing_key, _canonical_json(payload), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(signature, expected_signature):
            errors.append("signature_mismatch")

    digest = hashlib.sha256(raw).hexdigest()
    return BlenderAttestationValidation(
        "passed" if not errors else "failed",
        not errors,
        digest,
        tuple(errors),
        key_id if isinstance(key_id, str) else None,
    )
