"""Tests for the fail-closed Blender isolation policy gate."""
import unittest
from dataclasses import replace

from arena_worker.library_isolation import (
    IsolationEvidence,
    IsolationPolicyError,
    evaluate_blender_isolation,
    require_blender_isolation,
)


def safe_evidence() -> IsolationEvidence:
    return IsolationEvidence(
        source="trusted_launcher",
        network_disabled=True,
        secrets_absent=True,
        production_mounts_absent=True,
        input_read_only=True,
        unprivileged_identity=True,
        disposable_worker=True,
        resource_limits_enforced=True,
        pinned_runtime_verified=True,
        autoexec_disabled=True,
        output_directory_isolated=True,
    )


class BlenderIsolationPolicyTests(unittest.TestCase):
    def test_complete_trusted_evidence_is_eligible(self):
        report = evaluate_blender_isolation(safe_evidence())
        self.assertTrue(report.eligible_to_launch)
        self.assertTrue(all(item.passed for item in report.checks))

    def test_each_missing_control_blocks_launch(self):
        fields = (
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
        for field in fields:
            with self.subTest(field=field):
                evidence = replace(safe_evidence(), **{field: False})
                with self.assertRaises(IsolationPolicyError):
                    require_blender_isolation(evidence)

    def test_untrusted_evidence_source_blocks_launch(self):
        evidence = replace(safe_evidence(), source="caller")
        with self.assertRaises(IsolationPolicyError):
            require_blender_isolation(evidence)

    def test_report_names_failed_controls(self):
        evidence = replace(safe_evidence(), network_disabled=False)
        report = evaluate_blender_isolation(evidence)
        self.assertFalse(report.eligible_to_launch)
        failed = [item.name for item in report.checks if not item.passed]
        self.assertEqual(failed, ["network_disabled"])


if __name__ == "__main__":
    unittest.main()
