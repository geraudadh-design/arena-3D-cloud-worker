import json
import unittest
from unittest.mock import Mock

from arena_worker.worker import MissionRunner
from arena_worker.gateway import GatewayError
from arena_worker.worker_cli import build_mission_request


def lease(action="inventory_readonly"):
    return {
        "status": "MISSION_READY",
        "file_id": "drive-file-1",
        "mission_id": "MISSION_TEST_001",
        "lease_token": "private-lease-token",
        "claim_generation": 1,
        "mission": {
            "mission_id": "MISSION_TEST_001",
            "authorization": "READ_ONLY",
            "action": action,
            "max_depth": 8,
        },
    }


class MissionRunnerTests(unittest.TestCase):
    def setUp(self):
        self.cc = Mock()
        self.gateway = Mock()
        self.cc.claim_next.return_value = lease()
        self.cc.get_mission.return_value = {
            "mission_id": "MISSION_TEST_001",
            "file_id": "drive-file-1",
            "state": "RUNNING",
        }
        self.gateway.inventory.return_value = {
            "ok": True, "version": "1.2.3", "rootFolder": "ARENA_3D_STUDIO",
            "entries": [
                {"type": "folder", "name": "01_ASSETS"},
                {"type": "file", "name": "character.blend"},
            ],
            "truncated": False, "maxDepth": 8, "maxItems": 1000,
        }
        self.runner = MissionRunner(self.cc, self.gateway)

    def test_empty_queue_does_not_complete_any_mission(self):
        self.cc.claim_next.return_value = {"status": "EMPTY"}
        self.assertEqual(self.runner.run_once(), {"status": "EMPTY"})
        self.cc.complete.assert_not_called()

    def test_inventory_readonly_uses_bounded_root_inventory(self):
        result = self.runner.run_once()
        self.gateway.inventory.assert_called_once_with(max_depth=8, max_items=1000)
        self.gateway.list_files.assert_not_called()
        self.cc.heartbeat.assert_called()
        self.cc.complete.assert_called_once()
        self.assertEqual(result["status"], "COMPLETED")
        self.assertEqual(result["evidence"]["file_count"], 1)
        self.assertEqual(result["evidence"]["folder_count"], 1)
        self.assertFalse(result["evidence"]["truncated"])
        self.assertEqual(result["evidence"]["entries"], self.gateway.inventory.return_value["entries"])

    def test_inventory_depth_can_be_restricted_to_root_children(self):
        custom_lease = lease()
        custom_lease["mission"]["max_depth"] = 1
        self.cc.claim_next.return_value = custom_lease
        self.runner.run_once()
        self.gateway.inventory.assert_called_once_with(max_depth=1, max_items=1000)

    def test_unsupported_action_is_never_executed(self):
        self.cc.claim_next.return_value = lease("test_character")
        result = self.runner.run_once()
        self.gateway.list_files.assert_not_called()
        self.assertEqual(result["status"], "FAILED")
        self.assertEqual(result["error_code"], "UNSUPPORTED_READ_ONLY_HANDLER")
        self.cc.complete.assert_called_once()

    def test_rejects_non_running_or_changed_lease_before_gateway_access(self):
        self.cc.get_mission.return_value = {
            "mission_id": "MISSION_TEST_001",
            "file_id": "drive-file-1",
            "state": "COMPLETED",
        }
        with self.assertRaises(Exception):
            self.runner.run_once()
        self.gateway.list_files.assert_not_called()
        self.cc.complete.assert_not_called()

    def test_gateway_inventory_failure_is_reported_without_raw_error(self):
        self.gateway.inventory.side_effect = GatewayError("Gateway connection failed.")
        result = self.runner.run_once()
        self.assertEqual(result["status"], "FAILED")
        self.assertEqual(result["error_code"], "GATEWAY_LIST_OPERATION_FAILED")
        self.cc.complete.assert_called_once()


class MissionRequestTests(unittest.TestCase):
    def test_default_depth_is_eight(self):
        mission = build_mission_request('{"action":"inventory_readonly","authorization":"READ_ONLY"}')
        self.assertEqual(mission["max_depth"], 8)

    def test_accepts_restricted_depth(self):
        mission = build_mission_request('{"action":"inventory_readonly","authorization":"READ_ONLY","max_depth":1}')
        self.assertEqual(mission["max_depth"], 1)

    def test_rejects_invalid_depth_and_boolean(self):
        for value in (-1, 9, True, "1"):
            with self.subTest(value=value):
                raw = json.dumps({"action":"inventory_readonly","authorization":"READ_ONLY","max_depth":value})
                with self.assertRaises(ValueError):
                    build_mission_request(raw)


if __name__ == "__main__":
    unittest.main()
