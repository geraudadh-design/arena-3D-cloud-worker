import unittest
from unittest.mock import Mock

from arena_worker.command_center import CommandCenterError
from arena_worker.worker_cli import build_mission_request, require_idle_queue


class CommandBridgeTests(unittest.TestCase):
    def test_builds_read_only_inventory_mission(self):
        mission = build_mission_request(
            '{"action":"inventory_readonly","authorization":"READ_ONLY"}'
        )
        self.assertRegex(mission["mission_id"], r"^ARENA_GH_[0-9]{8}_[0-9]{6}_[0-9]{6}$")
        self.assertEqual(mission["action"], "inventory_readonly")
        self.assertEqual(mission["authorization"], "READ_ONLY")

    def test_rejects_empty_command(self):
        with self.assertRaisesRegex(ValueError, "MISSION_JSON_INVALID"):
            build_mission_request("")

    def test_rejects_non_json(self):
        with self.assertRaisesRegex(ValueError, "MISSION_JSON_INVALID"):
            build_mission_request("not-json")

    def test_rejects_extra_fields(self):
        with self.assertRaisesRegex(ValueError, "MISSION_SCHEMA_INVALID"):
            build_mission_request(
                '{"action":"inventory_readonly","authorization":"READ_ONLY","command":"rm -rf"}'
            )

    def test_rejects_unimplemented_action(self):
        with self.assertRaisesRegex(ValueError, "MISSION_ACTION_NOT_ENABLED"):
            build_mission_request(
                '{"action":"diagnose_character","authorization":"READ_ONLY"}'
            )

    def test_rejects_non_read_only_authorization(self):
        with self.assertRaisesRegex(ValueError, "MISSION_AUTHORIZATION_INVALID"):
            build_mission_request(
                '{"action":"inventory_readonly","authorization":"WRITE"}'
            )

    def test_requires_idle_queue(self):
        client = Mock()
        client.status.return_value = {
            "status": "SERVER_ONLINE",
            "version": "2.3.1",
            "queues": {
                "PENDING": 0, "RUNNING": 0, "COMPLETED": 6,
                "FAILED": 0, "QUARANTINE": 0
            },
        }
        require_idle_queue(client)

    def test_refuses_nonempty_queue(self):
        client = Mock()
        client.status.return_value = {
            "status": "SERVER_ONLINE",
            "version": "2.3.1",
            "queues": {"PENDING": 1, "RUNNING": 0},
        }
        with self.assertRaisesRegex(CommandCenterError, "QUEUE_NOT_IDLE"):
            require_idle_queue(client)


if __name__ == "__main__":
    unittest.main()
