import json
import unittest
from unittest.mock import patch

from arena_worker.command_center import (
    CommandCenterClient,
    CommandCenterError,
)
from arena_worker.config import WorkerConfig


class CommandCenterClientTests(unittest.TestCase):
    def setUp(self):
        self.client = CommandCenterClient(
            WorkerConfig("https://example.invalid/exec", "private-test-secret")
        )

    @staticmethod
    def response(body):
        class Response:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return json.dumps(body).encode("utf-8")
        return Response()

    @patch("arena_worker.command_center.urlopen")
    def test_ping_checks_v231_protocol(self, mocked):
        mocked.return_value = self.response({
            "status": "SERVER_ONLINE", "version": "2.3.1",
            "protocol": "POST_PRIMARY",
        })
        self.assertEqual(self.client.ping()["version"], "2.3.1")
        payload = json.loads(mocked.call_args.args[0].data.decode())
        self.assertEqual(payload["action"], "ping")
        self.assertEqual(payload["token"], "private-test-secret")

    @patch("arena_worker.command_center.urlopen")
    def test_claim_next_accepts_empty_queue(self, mocked):
        mocked.return_value = self.response({"status": "EMPTY"})
        self.assertEqual(self.client.claim_next(), {"status": "EMPTY"})

    @patch("arena_worker.command_center.urlopen")
    def test_claim_next_validates_lease_and_read_only_mission(self, mocked):
        lease = {
            "status": "MISSION_READY", "file_id": "drive-file",
            "mission_id": "MISSION_001",
            "mission": {"mission_id": "MISSION_001",
                        "authorization": "READ_ONLY",
                        "action": "inventory_readonly"},
            "attempt": 1, "claim_generation": 1,
            "lease_until": "2030-01-01T00:30:00.000Z",
            "lease_token": "lease-secret",
        }
        mocked.return_value = self.response(lease)
        self.assertEqual(self.client.claim_next()["mission_id"], "MISSION_001")

    @patch("arena_worker.command_center.urlopen")
    def test_claim_next_rejects_non_read_only_mission(self, mocked):
        lease = {
            "status": "MISSION_READY", "file_id": "f",
            "mission_id": "M01", "mission": {"authorization": "WRITE"},
            "attempt": 1, "claim_generation": 1,
            "lease_until": "2030-01-01T00:30:00Z", "lease_token": "x",
        }
        mocked.return_value = self.response(lease)
        with self.assertRaisesRegex(CommandCenterError, "non_READ_ONLY"):
            self.client.claim_next()

    @patch("arena_worker.command_center.urlopen")
    def test_heartbeat_sends_exact_lease_fields(self, mocked):
        mocked.return_value = self.response({"status": "HEARTBEAT_OK"})
        lease = {"file_id": "f", "mission_id": "M01", "lease_token": "lease"}
        self.client.heartbeat(lease)
        payload = json.loads(mocked.call_args.args[0].data.decode())
        self.assertEqual(payload["action"], "heartbeat")
        self.assertEqual(payload["file_id"], "f")
        self.assertEqual(payload["mission_id"], "M01")
        self.assertEqual(payload["lease_token"], "lease")

    @patch("arena_worker.command_center.urlopen")
    def test_server_errors_are_reported_without_token(self, mocked):
        mocked.return_value = self.response({
            "status": "ERROR", "message": "AUTHORIZATION_FAILED"
        })
        with self.assertRaisesRegex(CommandCenterError, "AUTHORIZATION_FAILED"):
            self.client.ping()
        with self.assertRaises(Exception) as caught:
            self.client.ping()
        self.assertNotIn("private-test-secret", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
