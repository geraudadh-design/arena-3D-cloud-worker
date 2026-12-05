"""Read-only structural rules for Blender library domains.

Call only after the report has passed the strict report and source-evidence
validators. These rules establish minimal domain structure, not production
quality or visual correctness.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class BlenderDomainMetadataReport:
    domain: str
    result: str
    eligible: bool
    checks: tuple[tuple[str, str, str], ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "domain": self.domain,
            "result": self.result,
            "eligible": self.eligible,
            "scope": "minimum_structural_metadata",
            "checks": [
                {"name": name, "result": result, "detail": detail}
                for name, result, detail in self.checks
            ],
        }


def validate_blender_domain_metadata(
    manifest: dict[str, Any],
    report: dict[str, Any],
) -> BlenderDomainMetadataReport:
    """Check only the minimum Blender structure required by a declared domain."""
    domain_value = manifest.get("domain")
    domain = domain_value.casefold() if isinstance(domain_value, str) else "unknown"
    counts = report.get("counts") if isinstance(report, dict) else None
    armatures = report.get("armatures") if isinstance(report, dict) else None
    truncated = report.get("truncated") if isinstance(report, dict) else None

    if not isinstance(counts, dict):
        return BlenderDomainMetadataReport(
            domain, "failed", False,
            (("report_counts", "failed", "Validated report counts are missing."),),
        )

    checks: list[tuple[str, str, str]] = []

    def record(name: str, passed: bool, detail: str) -> None:
        checks.append((name, "passed" if passed else "failed", detail))

    if domain == "material":
        value = counts.get("materials")
        valid = isinstance(value, int) and not isinstance(value, bool) and value > 0
        record(
            "material_presence",
            valid,
            "At least one Blender material is present."
            if valid else "A material resource must contain at least one material datablock.",
        )
    elif domain == "rig":
        armature_count = counts.get("armatures")
        if not isinstance(armature_count, int) or isinstance(armature_count, bool) or armature_count < 1:
            record("armature_presence", False, "A rig resource must contain at least one armature.")
        elif not isinstance(armatures, list):
            record("armature_metadata", False, "Armature metadata is missing.")
        elif any(
            isinstance(item, dict)
            and isinstance(item.get("bone_count"), int)
            and not isinstance(item.get("bone_count"), bool)
            and item["bone_count"] > 0
            for item in armatures
        ):
            record("armature_bones", True, "At least one armature contains one or more bones.")
        elif isinstance(truncated, dict) and truncated.get("armatures") is True:
            checks.append((
                "armature_bones",
                "deferred",
                "The armature list is truncated and no visible armature contains bones; more metadata is required.",
            ))
            return BlenderDomainMetadataReport(domain, "deferred", False, tuple(checks))
        else:
            record("armature_bones", False, "A rig resource must contain an armature with at least one bone.")
    elif domain == "scene":
        value = counts.get("scenes")
        valid = isinstance(value, int) and not isinstance(value, bool) and value > 0
        record(
            "scene_presence",
            valid,
            "At least one Blender scene is present."
            if valid else "A scene resource must contain at least one scene.",
        )
    elif domain == "template":
        value = counts.get("collections")
        valid = isinstance(value, int) and not isinstance(value, bool) and value > 0
        record(
            "collection_presence",
            valid,
            "At least one Blender collection is present."
            if valid else "A template resource must contain at least one collection.",
        )
    else:
        checks.append((
            "domain_profile",
            "not_applicable",
            "No V1 Blender structural rule is defined for this domain.",
        ))
        return BlenderDomainMetadataReport(domain, "not_applicable", False, tuple(checks))

    passed = all(result == "passed" for _, result, _ in checks)
    return BlenderDomainMetadataReport(
        domain,
        "passed" if passed else "failed",
        passed,
        tuple(checks),
    )
