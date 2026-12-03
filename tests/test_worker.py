import unittest
from unittest.mock import Mock

from arena_worker.worker import MissionRunner
from arena_worker.gateway import GatewayError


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
        self.gateway.list_files.return_value = {
            "ok": True, "status": "ONLINE", "files": []
        }
        self.runner = MissionRunner(self.cc, self.gateway)

    def test_empty_queue_does_not_complete_any_mission(self):
        self.cc.claim_next.return_value = {"status": "EMPTY"}
        self.assertEqual(self.runner.run_once(), {"status": "EMPTY"})
        self.cc.complete.assert_not_called()

    def test_inventory_readonly_uses_gateway_and_completes_with_limits(self):
        result = self.runner.run_once()
        self.gateway.list_files.assert_called_once_with()
        self.cc.heartbeat.assert_called()
        self.cc.complete.assert_called_once()
        self.assertEqual(result["status"], "COMPLETED")
        self.assertIn("not a complete inventory", " ".join(result["limitations"]).lower())
        self.assertEqual(result["evidence"]["gateway_status"], "ONLINE")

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

    def test_gateway_listing_failure_is_reported_without_raw_error(self):
        self.gateway.list_files.side_effect = GatewayError("Gateway connection failed.")
        result = self.runner.run_once()
        self.assertEqual(result["status"], "FAILED")
        self.assertEqual(result["error_code"], "GATEWAY_LIST_OPERATION_FAILED")
        self.cc.complete.assert_called_once()


if __name__ == "__main__":
    unittest.main()
