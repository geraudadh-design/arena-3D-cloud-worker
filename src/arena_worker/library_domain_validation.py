"""Read-only domain policy checks for ARENA library resource declarations.

These checks validate declared domain, format and application compatibility.
They do not inspect Blender datablocks or prove that a resource works in a scene.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class DomainPolicyReport:
    domain: str
    result: str
    checks: tuple[tuple[str, str, str], ...]

    @property
    def eligible(self) -> bool:
        return self.result == "passed"

    def as_dict(self) -> dict[str, Any]:
        return {
            "domain": self.domain,
            "result": self.result,
            "eligible": self.eligible,
            "scope": "declaration_only",
            "checks": [
                {"name": name, "result": result, "detail": detail}
                for name, result, detail in self.checks
            ],
        }


# V1 deliberately supports conservative interchange formats only.
DOMAIN_FORMATS = {
    "material": frozenset({"blend"}),
    "rig": frozenset({"blend"}),
    "scene": frozenset({"blend"}),
    "template": frozenset({"blend"}),
    "preset": frozenset({"blend", "json"}),
}


def validate_domain_declaration(manifest: dict[str, Any]) -> DomainPolicyReport:
    """Validate the declared format and application requirements for a domain."""
    domain = manifest.get("domain")
    asset = manifest.get("asset")
    asset_format = asset.get("format", "").casefold() if isinstance(asset, dict) else ""
    compatibility = manifest.get("compatibility", [])
    checks: list[tuple[str, str, str]] = []

    def record(name: str, passed: bool, detail: str) -> None:
        checks.append((name, "passed" if passed else "failed", detail))

    supported = DOMAIN_FORMATS.get(domain)
    if supported is None:
        record("domain_profile", True, "No V1 domain-specific declaration profile; CORE checks remain applicable.")
    else:
        record(
            "domain_format",
            asset_format in supported,
            f"Domain {domain} accepts: {', '.join(sorted(supported))}; declared format: {asset_format or 'missing'}.",
        )

    if asset_format == "blend" and domain in DOMAIN_FORMATS:
        blender_declared = any(
            isinstance(item, dict)
            and isinstance(item.get("application"), str)
            and item["application"].casefold() == "blender"
            and isinstance(item.get("version_range"), str)
            and bool(item["version_range"].strip())
            for item in compatibility
        )
        record(
            "application_compatibility",
            blender_declared,
            "A non-empty Blender compatibility range is declared."
            if blender_declared
            else "A Blender compatibility range is required for this .blend domain resource.",
        )

    passed = bool(checks) and all(result == "passed" for _, result, _ in checks)
    return DomainPolicyReport(
        domain=domain if isinstance(domain, str) else "unknown",
        result="passed" if passed else "failed",
        checks=tuple(checks),
    )
