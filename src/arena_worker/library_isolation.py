"""Fail-closed policy gate for future isolated Blender inspection.

This module evaluates evidence supplied by a trusted external launcher. It does
not create an OS sandbox, disable networking, or launch Blender itself.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


class IsolationPolicyError(ValueError):
    """Raised when the supplied isolation evidence is incomplete or unsafe."""


@dataclass(frozen=True)
class IsolationEvidence:
    """Attestation emitted by the trusted runner after enforcing its boundary."""

    source: str
    network_disabled: bool
    secrets_absent: bool
    production_mounts_absent: bool
    input_read_only: bool
    unprivileged_identity: bool
    disposable_worker: bool
    resource_limits_enforced: bool
    pinned_runtime_verified: bool
    autoexec_disabled: bool
    output_directory_isolated: bool


@dataclass(frozen=True)
class IsolationCheck:
    name: str
    passed: bool
    detail: str


@dataclass(frozen=True)
class IsolationPolicyReport:
    eligible_to_launch: bool
    checks: tuple[IsolationCheck, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "eligible_to_launch": self.eligible_to_launch,
            "checks": [
                {"name": item.name, "passed": item.passed, "detail": item.detail}
                for item in self.checks
            ],
        }


_REQUIRED = (
    "network_disabled",
    "secrets_absent",
    "production_mounts_absent",
    "input_read_only",
    "unprivileged_identity",
    "disposable_worker",
    "resource_limits_enforced",
    "pinned_runtime_verified",
    "autoexec_disabled",
    "output_directory_isolated",
)


def evaluate_blender_isolation(
    evidence: IsolationEvidence,
) -> IsolationPolicyReport:
    """Evaluate launcher attestation; never treat self-reported app flags as proof."""
    checks: list[IsolationCheck] = [
        IsolationCheck(
            "trusted_evidence_source",
            evidence.source == "trusted_launcher",
            "Evidence must originate from the trusted isolation launcher.",
        )
    ]
    checks.extend(
        IsolationCheck(
            name,
            getattr(evidence, name) is True,
            "Required isolation control must be explicitly enforced.",
        )
        for name in _REQUIRED
    )
    return IsolationPolicyReport(
        eligible_to_launch=all(check.passed for check in checks),
        checks=tuple(checks),
    )


def require_blender_isolation(evidence: IsolationEvidence) -> IsolationPolicyReport:
    """Return the report or block launch when any required control is absent."""
    report = evaluate_blender_isolation(evidence)
    if not report.eligible_to_launch:
        failed = [check.name for check in report.checks if not check.passed]
        raise IsolationPolicyError(
            "Blender inspection blocked; isolation requirements failed: "
            + ", ".join(failed)
        )
    return report
