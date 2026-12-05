"""Join CORE validation, report compatibility, and signed Blender evidence.

This module is a read-only acceptance gate. It does not launch Blender, stage
assets, mutate lifecycle state, or declare production eligibility.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .library_blend_validation import BlendHeaderReport
from .library_blender_attestation import validate_blender_inspection_attestation
from .library_blender_domain_validation import validate_blender_domain_metadata
from .library_blender_evidence import validate_blender_inspection_evidence
from .library_validation_dispatch import validate_library_resource


@dataclass(frozen=True)
class BlenderInspectionAcceptanceReport:
    status: str
    accepted: bool
    domain_valid: bool
    production_eligible: bool
    core_result: str
    domain_result: str
    domain_metadata_result: str | None
    report_result: str | None
    attestation_result: str | None
    blender_version: str | None
    report_sha256: str | None
    attestation_sha256: str | None
    errors: tuple[str, ...]
    resource_id: str | None = None
    domain: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "format": "arena.blender-inspection-acceptance.v1",
            "status": self.status,
            "accepted": self.accepted,
            "domain_valid": self.domain_valid,
            "production_eligible": self.production_eligible,
            "core_result": self.core_result,
            "domain_result": self.domain_result,
            "domain_metadata_result": self.domain_metadata_result,
            "report_result": self.report_result,
            "attestation_result": self.attestation_result,
            "blender_version": self.blender_version,
            "report_sha256": self.report_sha256,
            "attestation_sha256": self.attestation_sha256,
            "errors": list(self.errors),
            "resource_id": self.resource_id,
            "domain": self.domain,
        }


def validate_blender_inspection_acceptance(
    manifest: dict[str, Any],
    asset_path: str | Path,
    report_path: str | Path,
    attestation_path: str | Path,
    schema: dict[str, Any],
    *,
    image_digest: str,
    inspector_version: str,
    run_id: str,
    signing_key: bytes,
    expected_pointer_bits: int | None = None,
) -> BlenderInspectionAcceptanceReport:
    """Accept a .blend after CORE, header, report, and HMAC checks pass.

    The signing key must be supplied by the trusted host-side verifier. A
    caller-controlled key is not a trust anchor. Acceptance means only that
    structural inspection evidence is valid; domain and production eligibility
    remain separate downstream decisions.
    """
    try:
        resource = validate_library_resource(
            manifest,
            asset_path,
            schema,
            expected_pointer_bits=expected_pointer_bits,
        )
    except (KeyError, TypeError, ValueError):
        return BlenderInspectionAcceptanceReport(
            "BLOCKED", False, False, False, "failed", "failed", None, None, None,
            None, None, None, ("manifest_or_core_validation_invalid",),
        )

    errors: list[str] = []
    core_result = resource.core.result
    domain_result = resource.domain_policy.result

    if not resource.core.eligible:
        errors.append("core_validation_failed")
    if not resource.domain_policy.eligible:
        errors.append("domain_policy_failed")

    if errors:
        return BlenderInspectionAcceptanceReport(
            "BLOCKED", False, False, False, core_result, domain_result, None,
            None, None, None, None, None, tuple(errors),
        )

    if (
        not isinstance(resource.specialized, BlendHeaderReport)
        or not (resource.specialized.eligible or resource.specialized.inspection_required)
        or resource.result not in {"passed", "deferred"}
    ):
        return BlenderInspectionAcceptanceReport(
            "BLOCKED", False, False, False, core_result, domain_result, None,
            None, None, None, None, None, ("inspection_not_deferred",),
        )

    compatibility_ranges = [
        item["version_range"]
        for item in manifest["compatibility"]
        if item["application"].casefold() == "blender"
    ]
    expected_size = manifest["asset"]["size_bytes"]
    expected_sha256 = manifest["asset"]["sha256"]

    evidence = validate_blender_inspection_evidence(
        report_path,
        compatibility_ranges=compatibility_ranges,
        expected_source_size_bytes=expected_size,
        expected_source_sha256=expected_sha256,
    )
    attestation = validate_blender_inspection_attestation(
        attestation_path,
        report_path,
        asset_path,
        image_digest=image_digest,
        inspector_version=inspector_version,
        run_id=run_id,
        signing_key=signing_key,
    )

    if not evidence.eligible:
        errors.extend("report:" + item for item in evidence.errors)
    if not attestation.eligible:
        errors.extend("attestation:" + item for item in attestation.errors)

    if errors:
        return BlenderInspectionAcceptanceReport(
            "BLOCKED", False, False, False, core_result, domain_result, None,
            evidence.result, attestation.result, evidence.blender_version,
            evidence.report_sha256, attestation.attestation_sha256, tuple(errors),
        )

    try:
        raw_report = Path(report_path).read_bytes()
        if hashlib.sha256(raw_report).hexdigest() != evidence.report_sha256:
            raise ValueError("report_changed_after_validation")
        report_data = json.loads(raw_report.decode("utf-8", errors="strict"))
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
        return BlenderInspectionAcceptanceReport(
            "BLOCKED", False, False, False, core_result, domain_result, None,
            evidence.result, attestation.result, evidence.blender_version,
            evidence.report_sha256, attestation.attestation_sha256,
            ("report_changed_after_validation",),
        )

    domain_metadata = validate_blender_domain_metadata(manifest, report_data)
    if domain_metadata.result == "failed":
        errors.extend(
            "domain_metadata:" + name
            for name, result, _detail in domain_metadata.checks
            if result == "failed"
        )
    elif domain_metadata.result == "deferred":
        errors.append("domain_metadata:inspection_deferred")

    domain_valid = domain_metadata.eligible
    status = "DOMAIN_VALID" if domain_valid else "STRUCTURE_INSPECTED"
    return BlenderInspectionAcceptanceReport(
        status,
        True,
        domain_valid,
        False,
        core_result,
        domain_result,
        domain_metadata.result,
        evidence.result,
        attestation.result,
        evidence.blender_version,
        evidence.report_sha256,
        attestation.attestation_sha256,
        tuple(errors),
        resource_id=manifest.get("id") if isinstance(manifest.get("id"), str) else None,
        domain=manifest.get("domain") if isinstance(manifest.get("domain"), str) else None,
    )
