"""Tests for read-only lifecycle readiness evaluation."""
import copy
import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from arena_worker.library_blender_acceptance import validate_blender_inspection_acceptance
from arena_worker.library_blender_attestation import create_blender_inspection_attestation
from arena_worker.library_lifecycle_eligibility import evaluate_library_lifecycle_readiness
from arena_worker.library_registry import LibraryRegistry
from arena_worker.library_validation_dispatch import validate_library_resource

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "schemas/library-entry-v1.schema.json").read_text(encoding="utf-8"))
EXAMPLE = json.loads((ROOT / "examples/library-entry-example.json").read_text(encoding="utf-8"))
IMAGE = "sha256:" + "b" * 64
INSPECTOR = "1.0.0"
RUN_ID = "ci-lifecycle:1"
KEY = b"ARENA_LIFECYCLE_TEST_KEY_32_BYTES!!"


def report_for(source):
    return {
        "report_schema": "arena.blender-inspection.v1",
        "source": {"size_bytes": len(source), "sha256": hashlib.sha256(source).hexdigest()},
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


class LifecycleReadinessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.asset_path = root / "material.blend"
        self.report_path = root / "report.json"
        self.attestation_path = root / "attestation.json"
        self.source = bytes.fromhex("28b52ffd") + b"lifecycle synthetic fixture"
        self.asset_path.write_bytes(self.source)

        self.manifest = copy.deepcopy(EXAMPLE)
        self.manifest["asset"]["size_bytes"] = len(self.source)
        self.manifest["asset"]["sha256"] = hashlib.sha256(self.source).hexdigest()
        self.manifest["compatibility"] = [
            {"application": "Blender", "version_range": "5.0.x"}
        ]
        self.registry = LibraryRegistry(root / "registry.sqlite")
        identity = self.registry.allocate("material", self.manifest["name"])
        self.manifest["id"] = identity.resource_id
        self.report_path.write_text(json.dumps(report_for(self.source)), encoding="utf-8")
        self._create_attestation()

    def _create_attestation(self):
        self.attestation_path.write_bytes(create_blender_inspection_attestation(
            self.report_path,
            self.asset_path,
            image_digest=IMAGE,
            inspector_version=INSPECTOR,
            run_id=RUN_ID,
            signing_key=KEY,
        ))

    def _acceptance(self):
        return validate_blender_inspection_acceptance(
            self.manifest,
            self.asset_path,
            self.report_path,
            self.attestation_path,
            SCHEMA,
            image_digest=IMAGE,
            inspector_version=INSPECTOR,
            run_id=RUN_ID,
            signing_key=KEY,
        )

    def test_draft_resource_becomes_readiness_candidate_only(self):
        resource = validate_library_resource(self.manifest, self.asset_path, SCHEMA)
        acceptance = self._acceptance()
        result = evaluate_library_lifecycle_readiness(
            self.manifest, resource, registry=self.registry, inspection_acceptance=acceptance
        )
        self.assertEqual(result.result, "ready")
        self.assertTrue(result.eligible)
        self.assertEqual(result.proposed_status, "validated")
        self.assertEqual(self.manifest["status"], "draft")
        self.assertFalse(result.as_dict()["mutation_performed"])

    def test_rejects_acceptance_reused_for_another_resource_or_domain(self):
        acceptance = self._acceptance()
        other_id = self.registry.allocate("scene", self.manifest["name"]).resource_id
        other_manifest = copy.deepcopy(self.manifest)
        other_manifest["id"] = other_id
        other_manifest["domain"] = "scene"
        resource = validate_library_resource(other_manifest, self.asset_path, SCHEMA)
        result = evaluate_library_lifecycle_readiness(
            other_manifest, resource, registry=self.registry,
            inspection_acceptance=acceptance,
        )
        self.assertFalse(result.eligible)
        self.assertIn("inspection_acceptance_identity", result.errors)
        self.assertIn("inspection_acceptance_domain", result.errors)

    def test_compressed_blend_without_signed_acceptance_is_blocked(self):
        resource = validate_library_resource(self.manifest, self.asset_path, SCHEMA)
        result = evaluate_library_lifecycle_readiness(self.manifest, resource, registry=self.registry)
        self.assertEqual(result.result, "blocked")
        self.assertFalse(result.eligible)
        self.assertIn("signed_structure_inspection", result.errors)

    def test_quarantined_resource_cannot_be_proposed(self):
        self.manifest["status"] = "quarantined"
        resource = validate_library_resource(self.manifest, self.asset_path, SCHEMA)
        result = evaluate_library_lifecycle_readiness(
            self.manifest, resource, registry=self.registry, inspection_acceptance=self._acceptance()
        )
        self.assertFalse(result.eligible)
        self.assertIn("draft_status", result.errors)

    def test_rig_without_armature_is_not_ready(self):
        self.manifest["domain"] = "rig"
        identity = self.registry.allocate("rig", self.manifest["name"])
        self.manifest["id"] = identity.resource_id
        resource = validate_library_resource(self.manifest, self.asset_path, SCHEMA)
        acceptance = self._acceptance()
        self.assertEqual(acceptance.status, "STRUCTURE_INSPECTED")
        result = evaluate_library_lifecycle_readiness(
            self.manifest, resource, registry=self.registry, inspection_acceptance=acceptance
        )
        self.assertFalse(result.eligible)
        self.assertIn("domain_structure", result.errors)

    def test_missing_registry_entry_is_blocked(self):
        resource = validate_library_resource(self.manifest, self.asset_path, SCHEMA)
        empty_registry = LibraryRegistry(Path(self.temp.name) / "empty.sqlite")
        result = evaluate_library_lifecycle_readiness(
            self.manifest, resource, registry=empty_registry,
            inspection_acceptance=self._acceptance(),
        )
        self.assertFalse(result.eligible)
        self.assertIn("registry_identity", result.errors)

    def test_registry_status_mismatch_is_blocked(self):
        resource = validate_library_resource(self.manifest, self.asset_path, SCHEMA)
        with sqlite3.connect(self.registry.database_path) as connection:
            connection.execute(
                "UPDATE library_resources SET status = 'quarantined' WHERE resource_id = ?",
                (self.manifest["id"],),
            )
        result = evaluate_library_lifecycle_readiness(
            self.manifest, resource, registry=self.registry,
            inspection_acceptance=self._acceptance(),
        )
        self.assertFalse(result.eligible)
        self.assertIn("registry_status", result.errors)
        self.assertIn("registry_draft", result.errors)

    def test_mismatched_resource_identity_is_blocked(self):
        resource = validate_library_resource(self.manifest, self.asset_path, SCHEMA)
        other_manifest = copy.deepcopy(self.manifest)
        other_manifest["id"] = "MAT-000043"
        result = evaluate_library_lifecycle_readiness(
            other_manifest, resource, registry=self.registry, inspection_acceptance=self._acceptance()
        )
        self.assertFalse(result.eligible)
        self.assertIn("resource_identity", result.errors)


if __name__ == "__main__":
    unittest.main()
