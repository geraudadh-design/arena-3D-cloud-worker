"""Tests for the read-only Blender inspection acceptance gate."""
import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from arena_worker.library_blender_acceptance import validate_blender_inspection_acceptance
from arena_worker.library_blender_attestation import create_blender_inspection_attestation

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "schemas/library-entry-v1.schema.json").read_text(encoding="utf-8"))
EXAMPLE = json.loads((ROOT / "examples/library-entry-example.json").read_text(encoding="utf-8"))
IMAGE = "sha256:" + "b" * 64
INSPECTOR = "1.0.0"
RUN_ID = "ci-acceptance:1"
KEY = b"ARENA_ACCEPTANCE_TEST_KEY_32_BYTES!!"


def report_for(source):
    return {
        "report_schema": "arena.blender-inspection.v1",
        "source": {
            "size_bytes": len(source),
            "sha256": hashlib.sha256(source).hexdigest(),
        },
        "blender_version": "5.0.1",
        "counts": {
            "scenes": 1, "collections": 1, "objects": 2, "materials": 1,
            "armatures": 0, "images": 0, "linked_libraries": 0,
        },
        "scene_names": ["Scene"],
        "collection_names": ["Collection"],
        "object_names": ["Camera", "Cube"],
        "object_type_counts": {"CAMERA": 1, "MESH": 1},
        "material_names": ["Material"],
        "armatures": [],
        "truncated": {
            "scenes": False, "collections": False, "objects": False,
            "materials": False, "armatures": False,
        },
    }


class BlenderInspectionAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.asset_path = root / "material.blend"
        self.report_path = root / "report.json"
        self.attestation_path = root / "attestation.json"
        self.source = bytes.fromhex("28b52ffd") + b"synthetic zstandard fixture"
        self.asset_path.write_bytes(self.source)

        self.manifest = copy.deepcopy(EXAMPLE)
        self.manifest["asset"]["size_bytes"] = len(self.source)
        self.manifest["asset"]["sha256"] = hashlib.sha256(self.source).hexdigest()
        self.manifest["compatibility"] = [
            {"application": "Blender", "version_range": "5.0.x"}
        ]
        self.report_path.write_text(json.dumps(report_for(self.source)), encoding="utf-8")
        self.attestation_path.write_bytes(create_blender_inspection_attestation(
            self.report_path,
            self.asset_path,
            image_digest=IMAGE,
            inspector_version=INSPECTOR,
            run_id=RUN_ID,
            signing_key=KEY,
        ))

    def validate(self, **overrides):
        args = {
            "image_digest": IMAGE,
            "inspector_version": INSPECTOR,
            "run_id": RUN_ID,
            "signing_key": KEY,
        }
        args.update(overrides)
        return validate_blender_inspection_acceptance(
            self.manifest,
            self.asset_path,
            self.report_path,
            self.attestation_path,
            SCHEMA,
            **args,
        )

    def test_accepts_verified_structure_without_production_eligibility(self):
        result = self.validate()
        self.assertEqual(result.status, "DOMAIN_VALID")
        self.assertTrue(result.accepted)
        self.assertTrue(result.domain_valid)
        self.assertFalse(result.production_eligible)
        self.assertEqual(result.report_result, "passed")
        self.assertEqual(result.attestation_result, "passed")

    def test_rig_without_armature_is_inspected_but_not_domain_valid(self):
        self.manifest["domain"] = "rig"
        self.manifest["id"] = "RIG-000042"
        result = self.validate()
        self.assertEqual(result.status, "STRUCTURE_INSPECTED")
        self.assertTrue(result.accepted)
        self.assertFalse(result.domain_valid)
        self.assertFalse(result.production_eligible)
        self.assertIn("domain_metadata:armature_presence", result.errors)

    def test_rejects_wrong_signing_key(self):
        result = self.validate(signing_key=b"X" * 32)
        self.assertEqual(result.status, "BLOCKED")
        self.assertFalse(result.accepted)
        self.assertIn("attestation:signature_mismatch", result.errors)

    def test_rejects_report_changed_after_attestation(self):
        changed = report_for(self.source)
        changed["source"]["sha256"] = "d" * 64
        self.report_path.write_text(json.dumps(changed), encoding="utf-8")
        result = self.validate()
        self.assertEqual(result.status, "BLOCKED")
        self.assertFalse(result.accepted)
        self.assertTrue(any(error.startswith("report:") for error in result.errors))
        self.assertTrue(any(error.startswith("attestation:") for error in result.errors))

    def test_raw_header_valid_file_still_requires_and_accepts_signed_structure_evidence(self):
        raw = b"BLENDER-v5000" + b"synthetic raw body"
        self.asset_path.write_bytes(raw)
        self.manifest["asset"]["size_bytes"] = len(raw)
        self.manifest["asset"]["sha256"] = hashlib.sha256(raw).hexdigest()
        self.report_path.write_text(json.dumps(report_for(raw)), encoding="utf-8")
        self.attestation_path.write_bytes(create_blender_inspection_attestation(
            self.report_path,
            self.asset_path,
            image_digest=IMAGE,
            inspector_version=INSPECTOR,
            run_id=RUN_ID,
            signing_key=KEY,
        ))
        result = self.validate()
        self.assertEqual(result.status, "DOMAIN_VALID")
        self.assertTrue(result.accepted)
        self.assertTrue(result.domain_valid)
        self.assertFalse(result.production_eligible)

    def test_manifest_compatibility_failure_blocks_acceptance(self):
        self.manifest["compatibility"][0]["version_range"] = "4.2.x"
        result = self.validate()
        self.assertEqual(result.status, "BLOCKED")
        self.assertIn("report:blender_version_outside_declared_ranges", result.errors)


if __name__ == "__main__":
    unittest.main()
