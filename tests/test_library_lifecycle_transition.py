"""Crash-recovery and compare-and-swap tests for lifecycle transitions."""
import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from arena_worker.library_blender_acceptance import validate_blender_inspection_acceptance
from arena_worker.library_blender_attestation import create_blender_inspection_attestation
from arena_worker.library_lifecycle_eligibility import evaluate_library_lifecycle_readiness
from arena_worker.library_lifecycle_transition import (
    LibraryLifecycleTransitions,
    LifecycleTransitionError,
)
from arena_worker.library_manifest import load_manifest
from arena_worker.library_registry import LibraryRegistry
from arena_worker.library_validation_dispatch import validate_library_resource

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "schemas/library-entry-v1.schema.json"
SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
EXAMPLE = json.loads((ROOT / "examples/library-entry-example.json").read_text(encoding="utf-8"))
IMAGE = "sha256:" + "b" * 64
INSPECTOR = "1.0.0"
RUN_ID = "ci-lifecycle-transition:1"
KEY = b"ARENA_LIFECYCLE_TEST_KEY_32_BYTES!!"


def inspection_report(source):
    return {
        "report_schema": "arena.blender-inspection.v1",
        "source": {"size_bytes": len(source), "sha256": hashlib.sha256(source).hexdigest()},
        "blender_version": "5.0.1",
        "counts": {"scenes": 1, "collections": 1, "objects": 2, "materials": 1,
                   "armatures": 0, "images": 0, "linked_libraries": 0},
        "scene_names": ["Scene"], "collection_names": ["Collection"],
        "object_names": ["Camera", "Cube"], "object_type_counts": {"CAMERA": 1, "MESH": 1},
        "material_names": ["Material"], "armatures": [],
        "truncated": {"scenes": False, "collections": False, "objects": False,
                      "materials": False, "armatures": False},
    }


class LifecycleTransitionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.manifest_path = root / "manifest.json"
        self.asset_path = root / "material.blend"
        self.report_path = root / "report.json"
        self.attestation_path = root / "attestation.json"
        self.source = bytes.fromhex("28b52ffd") + b"transition synthetic fixture"
        self.asset_path.write_bytes(self.source)
        self.manifest = copy.deepcopy(EXAMPLE)
        self.manifest["asset"]["size_bytes"] = len(self.source)
        self.manifest["asset"]["sha256"] = hashlib.sha256(self.source).hexdigest()
        self.manifest["compatibility"] = [{"application": "Blender", "version_range": "5.0.x"}]
        self.registry = LibraryRegistry(root / "registry.sqlite")
        identity = self.registry.allocate("material", self.manifest["name"])
        self.manifest["id"] = identity.resource_id
        self.manifest["status"] = "draft"
        self.manifest_path.write_text(json.dumps(self.manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self.report_path.write_text(json.dumps(inspection_report(self.source)), encoding="utf-8")
        self.attestation_path.write_bytes(create_blender_inspection_attestation(
            self.report_path, self.asset_path, image_digest=IMAGE,
            inspector_version=INSPECTOR, run_id=RUN_ID, signing_key=KEY,
        ))
        self.transitions = LibraryLifecycleTransitions(self.registry)

    def readiness(self):
        current = load_manifest(self.manifest_path, SCHEMA_PATH)
        resource = validate_library_resource(current, self.asset_path, SCHEMA)
        acceptance = validate_blender_inspection_acceptance(
            current, self.asset_path, self.report_path, self.attestation_path, SCHEMA,
            image_digest=IMAGE, inspector_version=INSPECTOR, run_id=RUN_ID, signing_key=KEY,
        )
        return evaluate_library_lifecycle_readiness(
            current, resource, registry=self.registry, inspection_acceptance=acceptance,
        )

    def promote(self):
        readiness = self.readiness()
        digest = hashlib.sha256(self.manifest_path.read_bytes()).hexdigest()
        return self.transitions.transition_to_validated(
            self.manifest_path, SCHEMA_PATH, readiness,
            expected_manifest_sha256=digest,
        )

    def test_success_updates_manifest_registry_and_audit(self):
        operation_id = self.promote()
        self.assertEqual(load_manifest(self.manifest_path, SCHEMA_PATH)["status"], "validated")
        self.assertEqual(self.registry.get(self.manifest["id"]).status, "validated")
        with self.registry._connect() as connection:
            row = connection.execute(
                "SELECT state, old_sha256, new_sha256 FROM library_lifecycle_journal WHERE operation_id = ?",
                (operation_id,),
            ).fetchone()
        self.assertEqual(row["state"], "completed")
        self.assertNotEqual(row["old_sha256"], row["new_sha256"])
        self.assertEqual(self.transitions.recover_pending(), ())

    def test_stale_manifest_hash_is_rejected_before_journaling(self):
        readiness = self.readiness()
        with self.assertRaisesRegex(LifecycleTransitionError, "changed since readiness"):
            self.transitions.transition_to_validated(
                self.manifest_path, SCHEMA_PATH, readiness, expected_manifest_sha256="0" * 64,
            )
        self.assertEqual(self.registry.get(self.manifest["id"]).status, "draft")

    def test_crash_before_manifest_replace_recovers_from_old_hash(self):
        with patch(
            "arena_worker.library_lifecycle_transition._atomic_replace_manifest",
            side_effect=RuntimeError("simulated pre-replace crash"),
        ):
            with self.assertRaisesRegex(RuntimeError, "pre-replace crash"):
                self.promote()
        self.assertEqual(load_manifest(self.manifest_path, SCHEMA_PATH)["status"], "draft")
        self.assertEqual(self.registry.get(self.manifest["id"]).status, "draft")
        recovered = self.transitions.recover_pending()
        self.assertEqual(len(recovered), 1)
        self.assertEqual(load_manifest(self.manifest_path, SCHEMA_PATH)["status"], "validated")
        self.assertEqual(self.registry.get(self.manifest["id"]).status, "validated")

    def test_crash_after_manifest_replace_is_recovered_idempotently(self):
        with patch.object(self.transitions, "_finalize", side_effect=RuntimeError("simulated crash")):
            with self.assertRaisesRegex(RuntimeError, "simulated crash"):
                self.promote()
        self.assertEqual(load_manifest(self.manifest_path, SCHEMA_PATH)["status"], "validated")
        self.assertEqual(self.registry.get(self.manifest["id"]).status, "draft")
        recovered = self.transitions.recover_pending()
        self.assertEqual(len(recovered), 1)
        self.assertEqual(self.registry.get(self.manifest["id"]).status, "validated")
        self.assertEqual(load_manifest(self.manifest_path, SCHEMA_PATH)["status"], "validated")
        self.assertEqual(self.transitions.recover_pending(), ())

    def test_unknown_manifest_state_is_blocked_not_overwritten(self):
        with patch.object(self.transitions, "_finalize", side_effect=RuntimeError("simulated crash")):
            with self.assertRaises(RuntimeError):
                self.promote()
        self.manifest_path.write_text(
            json.dumps({**self.manifest, "name": "unexpected external edit"}, indent=2) + "\n",
            encoding="utf-8",
        )
        self.assertEqual(self.transitions.recover_pending(), ())
        with self.registry._connect() as connection:
            row = connection.execute(
                "SELECT state, error FROM library_lifecycle_journal ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
        self.assertEqual(row["state"], "blocked")
        self.assertIn("neither", row["error"])
        self.assertEqual(self.registry.get(self.manifest["id"]).status, "draft")

    def test_unready_report_cannot_mutate_either_store(self):
        readiness = self.readiness()
        blocked = type(readiness)(
            readiness.resource_id, "quarantined", "blocked", False, None,
            readiness.checks, ("draft_status",),
        )
        digest = hashlib.sha256(self.manifest_path.read_bytes()).hexdigest()
        with self.assertRaises(LifecycleTransitionError):
            self.transitions.transition_to_validated(
                self.manifest_path, SCHEMA_PATH, blocked, expected_manifest_sha256=digest,
            )
        self.assertEqual(load_manifest(self.manifest_path, SCHEMA_PATH)["status"], "draft")
        self.assertEqual(self.registry.get(self.manifest["id"]).status, "draft")


if __name__ == "__main__":
    unittest.main()
