"""Read-only gate for proposing a draft resource as validated.

This module evaluates existing validation reports only. It never updates the
SQLite registry or changes manifest lifecycle state.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .library_blender_acceptance import BlenderInspectionAcceptanceReport
from .library_registry import LibraryRegistry, RegistryValidationError
from .library_validation_dispatch import LibraryResourceReport


STRUCTURAL_BLENDER_DOMAINS = frozenset({"material", "rig", "scene", "template"})


@dataclass(frozen=True)
class LifecycleReadinessReport:
    resource_id: str
    current_status: str
    result: str
    eligible: bool
    proposed_status: str | None
    checks: tuple[tuple[str, str, str], ...]
    errors: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "format": "arena.library-lifecycle-readiness.v1",
            "resource_id": self.resource_id,
            "current_status": self.current_status,
            "result": self.result,
            "eligible": self.eligible,
            "proposed_status": self.proposed_status,
            "checks": [
                {"name": name, "result": status, "detail": detail}
                for name, status, detail in self.checks
            ],
            "errors": list(self.errors),
            "mutation_performed": False,
        }


def evaluate_library_lifecycle_readiness(
    manifest: dict[str, Any],
    resource_report: LibraryResourceReport,
    *,
    registry: LibraryRegistry | None = None,
    inspection_acceptance: BlenderInspectionAcceptanceReport | None = None,
) -> LifecycleReadinessReport:
    """Decide whether a resource may be proposed for draft -> validated."""
    if not isinstance(manifest, dict):
        return LifecycleReadinessReport(
            "unknown", "unknown", "blocked", False, None,
            (("manifest", "failed", "A decoded manifest object is required."),),
            ("manifest_invalid",),
        )

    resource_id = manifest.get("id", "unknown")
    current_status = manifest.get("status", "unknown")
    checks: list[tuple[str, str, str]] = []
    errors: list[str] = []

    def record(name: str, passed: bool, detail: str) -> None:
        checks.append((name, "passed" if passed else "failed", detail))
        if not passed:
            errors.append(name)

    if not isinstance(resource_report, LibraryResourceReport):
        return LifecycleReadinessReport(
            resource_id, current_status, "blocked", False, None,
            (("validation_report", "failed", "A LibraryResourceReport is required."),),
            ("validation_report_missing",),
        )

    record(
        "resource_identity",
        resource_report.core.resource_id == resource_id,
        "Validation report resource ID matches the manifest."
        if resource_report.core.resource_id == resource_id
        else "Validation report resource ID does not match the manifest.",
    )
    record(
        "core_validation",
        resource_report.core.eligible,
        "CORE validation passed." if resource_report.core.eligible else "CORE validation failed.",
    )
    record(
        "domain_declaration",
        resource_report.domain_policy.eligible,
        "Domain declaration policy passed."
        if resource_report.domain_policy.eligible else "Domain declaration policy failed.",
    )
    record(
        "draft_status",
        current_status == "draft",
        "Resource is still draft." if current_status == "draft"
        else "Only draft resources can be proposed for validation.",
    )

    registry_entry = None
    if registry is None:
        record(
            "registry_identity",
            False,
            "A read-only LibraryRegistry instance is required for lifecycle readiness.",
        )
    else:
        try:
            registry_entry = registry.get(resource_id)
        except RegistryValidationError:
            registry_entry = None
        if registry_entry is None:
            record(
                "registry_identity",
                False,
                "The resource ID is not present in the SQLite registry.",
            )
        else:
            identity_matches = (
                registry_entry.resource_id == resource_id
                and registry_entry.domain == manifest.get("domain")
                and registry_entry.name == str(manifest.get("name", "")).strip()
            )
            record(
                "registry_identity",
                identity_matches,
                "Registry identity matches manifest ID, domain, and name."
                if identity_matches else "Registry identity does not match manifest metadata.",
            )
            record(
                "registry_status",
                registry_entry.status == current_status,
                "Registry and manifest lifecycle statuses match."
                if registry_entry.status == current_status
                else "Registry and manifest lifecycle statuses differ.",
            )
            record(
                "registry_draft",
                registry_entry.status == "draft",
                "Registry resource is draft."
                if registry_entry.status == "draft"
                else "Only draft registry resources can be proposed for validation.",
            )

    asset = manifest.get("asset")
    format_value = asset.get("format") if isinstance(asset, dict) else None
    asset_format = format_value.casefold() if isinstance(format_value, str) else ""
    domain = manifest.get("domain", "unknown")
    record(
        "domain_identity",
        resource_report.domain_policy.domain == domain,
        "Validation report domain matches the manifest."
        if resource_report.domain_policy.domain == domain
        else "Validation report domain does not match the manifest.",
    )
    record(
        "format_validation",
        resource_report.result in {"passed", "deferred"},
        "Format-specific validation passed or is awaiting isolated inspection."
        if resource_report.result in {"passed", "deferred"}
        else "Format-specific validation failed.",
    )

    if asset_format == "blend":
        acceptance_identity_matches = (
            inspection_acceptance is not None
            and inspection_acceptance.resource_id == resource_id
        )
        acceptance_domain_matches = (
            inspection_acceptance is not None
            and inspection_acceptance.domain == domain
        )
        record(
            "inspection_acceptance_identity",
            acceptance_identity_matches,
            "Inspection acceptance is bound to this manifest resource ID."
            if acceptance_identity_matches else "Inspection acceptance belongs to a different or unidentified resource.",
        )
        record(
            "inspection_acceptance_domain",
            acceptance_domain_matches,
            "Inspection acceptance is bound to this manifest domain."
            if acceptance_domain_matches else "Inspection acceptance belongs to a different or unidentified domain.",
        )
        acceptance_consistent = (
            inspection_acceptance is not None
            and inspection_acceptance.accepted
            and not inspection_acceptance.production_eligible
            and inspection_acceptance.core_result == "passed"
            and inspection_acceptance.domain_result == "passed"
            and inspection_acceptance.report_result == "passed"
            and inspection_acceptance.attestation_result == "passed"
            and (
                (inspection_acceptance.status == "DOMAIN_VALID" and inspection_acceptance.domain_valid)
                or (inspection_acceptance.status == "STRUCTURE_INSPECTED" and not inspection_acceptance.domain_valid)
            )
        )
        record(
            "signed_structure_inspection",
            acceptance_consistent,
            "Signed report, attestation, CORE and domain declaration checks are mutually consistent."
            if acceptance_consistent else "A complete and internally consistent signed Blender acceptance report is required.",
        )
        if domain in STRUCTURAL_BLENDER_DOMAINS:
            domain_valid = bool(
                inspection_acceptance is not None
                and inspection_acceptance.domain_valid
                and inspection_acceptance.status == "DOMAIN_VALID"
            )
            record(
                "domain_structure",
                domain_valid,
                "Minimum domain structure checks passed."
                if domain_valid else "The Blender report has not passed the minimum structure rules for this domain.",
            )
    else:
        record(
            "resource_validation",
            resource_report.result == "passed" and resource_report.eligible,
            "Format-specific validation passed."
            if resource_report.result == "passed" and resource_report.eligible
            else "Format-specific validation must pass before lifecycle promotion.",
        )

    eligible = not errors
    return LifecycleReadinessReport(
        resource_id=resource_id,
        current_status=current_status,
        result="ready" if eligible else "blocked",
        eligible=eligible,
        proposed_status="validated" if eligible else None,
        checks=tuple(checks),
        errors=tuple(errors),
    )
