"""Tests for minimum Blender domain structure rules."""
import copy
import unittest

from arena_worker.library_blender_domain_validation import validate_blender_domain_metadata


def report():
    return {
        "report_schema": "arena.blender-inspection.v1",
        "counts": {
            "scenes": 1, "collections": 1, "objects": 1, "materials": 1,
            "armatures": 1, "images": 0, "linked_libraries": 0,
        },
        "scene_names": ["Scene"],
        "collection_names": ["Collection"],
        "object_names": ["Cube"],
        "object_type_counts": {"MESH": 1},
        "material_names": ["Material"],
        "armatures": [{"name": "Rig", "bone_count": 2}],
        "truncated": {
            "scenes": False, "collections": False, "objects": False,
            "materials": False, "armatures": False,
        },
    }


class BlenderDomainMetadataTests(unittest.TestCase):
    def test_material_domain_requires_material_datablock(self):
        data = report()
        result = validate_blender_domain_metadata({"domain": "material"}, data)
        self.assertEqual(result.result, "passed")
        data["counts"]["materials"] = 0
        result = validate_blender_domain_metadata({"domain": "material"}, data)
        self.assertEqual(result.result, "failed")

    def test_rig_domain_requires_armature_with_bones(self):
        data = report()
        result = validate_blender_domain_metadata({"domain": "rig"}, data)
        self.assertEqual(result.result, "passed")
        data["armatures"] = [{"name": "EmptyRig", "bone_count": 0}]
        result = validate_blender_domain_metadata({"domain": "rig"}, data)
        self.assertEqual(result.result, "failed")

    def test_rig_domain_defers_when_truncated_armatures_hide_possible_bones(self):
        data = report()
        data["armatures"] = []
        data["counts"]["armatures"] = 5001
        data["truncated"]["armatures"] = True
        result = validate_blender_domain_metadata({"domain": "rig"}, data)
        self.assertEqual(result.result, "deferred")
        self.assertFalse(result.eligible)

    def test_rig_domain_rejects_missing_armature(self):
        data = report()
        data["counts"]["armatures"] = 0
        data["armatures"] = []
        result = validate_blender_domain_metadata({"domain": "rig"}, data)
        self.assertEqual(result.result, "failed")

    def test_scene_domain_requires_scene(self):
        data = report()
        result = validate_blender_domain_metadata({"domain": "scene"}, data)
        self.assertEqual(result.result, "passed")
        data["counts"]["scenes"] = 0
        result = validate_blender_domain_metadata({"domain": "scene"}, data)
        self.assertEqual(result.result, "failed")

    def test_template_domain_requires_collection(self):
        data = report()
        result = validate_blender_domain_metadata({"domain": "template"}, data)
        self.assertEqual(result.result, "passed")
        data["counts"]["collections"] = 0
        result = validate_blender_domain_metadata({"domain": "template"}, data)
        self.assertEqual(result.result, "failed")

    def test_unprofiled_domain_is_not_applicable(self):
        result = validate_blender_domain_metadata({"domain": "asset"}, report())
        self.assertEqual(result.result, "not_applicable")
        self.assertFalse(result.eligible)

    def test_missing_counts_fails_closed(self):
        result = validate_blender_domain_metadata({"domain": "material"}, {})
        self.assertEqual(result.result, "failed")


if __name__ == "__main__":
    unittest.main()
