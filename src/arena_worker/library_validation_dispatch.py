"""Read-only dispatcher for generic and format-specific ARENA validation."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .library_blend_validation import BlendHeaderReport, validate_blend_header
from .library_domain_validation import DomainPolicyReport, validate_domain_declaration
from .library_json_validation import JsonPresetReport, validate_json_preset
from .library_validation import ValidationReport, validate_local_asset


@dataclass(frozen=True)
class LibraryResourceReport:
    """Combined validation evidence; never mutates files or manifest lifecycle."""

    core: ValidationReport
    domain_policy: DomainPolicyReport
    specialized: BlendHeaderReport | JsonPresetReport | None
    result: str
    eligible: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "resource_id": self.core.resource_id,
            "result": self.result,
            "eligible": self.eligible,
            "core": self.core.as_dict(),
            "domain_policy": self.domain_policy.as_dict(),
            "specialized": self.specialized.as_dict() if self.specialized else None,
        }


def validate_library_resource(
    manifest: dict[str, Any],
    asset_path: str | Path,
    schema: dict[str, Any],
    *,
    dependency_manifests: Iterable[dict[str, Any]] = (),
    expected_pointer_bits: int | None = None,
) -> LibraryResourceReport:
    """Run CORE checks, then a known format validator when one is available.

    Blender compatibility ranges are taken only from manifest compatibility
    entries whose application is Blender (case-insensitive). Unknown formats
    receive CORE checks only; no format-specific safety is implied.
    """
    core = validate_local_asset(
        manifest, asset_path, schema, dependency_manifests=dependency_manifests
    )
    domain_policy = validate_domain_declaration(manifest)
    specialized: BlendHeaderReport | None = None

    asset_format = manifest["asset"]["format"].casefold()
    if asset_format == "blend":
        ranges = [
            item["version_range"]
            for item in manifest["compatibility"]
            if item["application"].casefold() == "blender"
        ]
        specialized = validate_blend_header(
            asset_path,
            compatibility_ranges=ranges,
            expected_pointer_bits=expected_pointer_bits,
        )
    elif asset_format == "json" and manifest["domain"] == "preset":
        specialized = validate_json_preset(asset_path)

    eligible = core.eligible and domain_policy.eligible and (
        specialized is None or specialized.eligible
    )
    return LibraryResourceReport(
        core=core,
        domain_policy=domain_policy,
        specialized=specialized,
        result="passed" if eligible else "failed",
        eligible=eligible,
    )
