import unittest
from unittest.mock import Mock

from arena_worker.command_center import CommandCenterError
from arena_worker.gateway import GatewayError
from arena_worker.worker_cli import (
    TEST_GATEWAY_URL,
    build_mission_request,
    require_idle_queue,
    run_gateway_test_diagnostics,
    run_gateway_test_fixture_readback,
    run_gateway_test_transfer_roundtrip,
)


class CommandBridgeTests(unittest.TestCase):
    def test_builds_read_only_inventory_mission(self):
        mission = build_mission_request(
            '{"action":"inventory_readonly","authorization":"READ_ONLY"}'
        )
        self.assertRegex(mission["mission_id"], r"^ARENA_GH_[0-9]{8}_[0-9]{6}_[0-9]{6}$")
        self.assertEqual(mission["action"], "inventory_readonly")
        self.assertEqual(mission["authorization"], "READ_ONLY")

    def test_builds_pinned_test_gateway_diagnostics_mission(self):
        mission = build_mission_request(
            '{"action":"gateway_test_diagnostics","authorization":"READ_ONLY","target":"TEST"}'
        )
        self.assertEqual(mission["action"], "gateway_test_diagnostics")
        self.assertEqual(mission["target"], "TEST")
        self.assertEqual(mission["authorization"], "READ_ONLY")
        self.assertIn("/macros/s/", TEST_GATEWAY_URL)

    def test_builds_pinned_test_gateway_transfer_mission(self):
        mission = build_mission_request(
            '{"action":"gateway_test_transfer_roundtrip","authorization":"TEST_TRANSFER","target":"TEST"}'
        )
        self.assertEqual(mission["action"], "gateway_test_transfer_roundtrip")
        self.assertEqual(mission["target"], "TEST")
        self.assertEqual(mission["authorization"], "TEST_TRANSFER")

    def test_rejects_read_only_authorization_for_test_transfer(self):
        with self.assertRaisesRegex(ValueError, "MISSION_AUTHORIZATION_INVALID"):
            build_mission_request(
                '{"action":"gateway_test_transfer_roundtrip","authorization":"READ_ONLY","target":"TEST"}'
            )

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

    def test_rejects_non_test_gateway_target(self):
        with self.assertRaisesRegex(ValueError, "MISSION_TARGET_NOT_ALLOWED"):
            build_mission_request(
                '{"action":"gateway_test_diagnostics","authorization":"READ_ONLY","target":"PRODUCTION"}'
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


class GatewayTestDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.gateway = Mock()
        self.gateway.ping.return_value = {
            "ok": True,
            "service": "ARENA_DRIVE_GATEWAY",
            "version": "1.2.3",
            "status": "ONLINE",
        }
        self.gateway.list_files.return_value = {
            "ok": True,
            "inbox": {"totalFiles": 0, "returnedFiles": 0, "truncated": False},
            "outbox": {"totalFiles": 0, "returnedFiles": 0, "truncated": False},
        }
        self.gateway.inventory.return_value = {
            "ok": True,
            "entries": [
                {"type": "folder", "name": "INBOX"},
                {"type": "folder", "name": "OUTBOX"},
                {"type": "folder", "name": "TEMP"},
                {
                    "type": "file",
                    "name": "ARENA_TEST_GATEWAY_ROUNDTRIP.txt",
                    "id": "known-test-file-id",
                    "size": 151,
                    "mimeType": "text/plain",
                    "modifiedTime": "2026-12-05T01:00:00.000Z",
                },
                {"type": "file", "name": "unrelated-private-file.txt", "id": "do-not-return"},
            ],
            "truncated": False,
        }

    def test_runs_only_read_only_gateway_checks(self):
        result = run_gateway_test_diagnostics(self.gateway)
        self.gateway.ping.assert_called_once_with()
        self.gateway.list_files.assert_called_once_with()
        self.gateway.inventory.assert_called_once_with(max_depth=2, max_items=100)
        self.gateway.upload_bytes.assert_not_called()
        self.gateway.download_bytes.assert_not_called()
        self.assertEqual(result["status"], "COMPLETED")
        self.assertEqual(result["target"], "TEST")
        self.assertEqual(result["inventory"]["folder_count"], 3)
        self.assertEqual(result["inventory"]["file_count"], 2)
        self.assertEqual(result["known_fixture"]["match_count"], 1)
        self.assertEqual(
            result["known_fixture"]["metadata"],
            [{
                "name": "ARENA_TEST_GATEWAY_ROUNDTRIP.txt",
                "file_id": "known-test-file-id",
                "file_size": 151,
                "mime_type": "text/plain",
                "modified_time": "2026-12-05T01:00:00.000Z",
            }],
        )
        self.assertNotIn("unrelated-private-file.txt", str(result))
        self.assertNotIn("do-not-return", str(result))
        self.assertTrue(result["safety"]["read_only"])
        self.assertFalse(result["safety"]["file_contents_downloaded"])
        self.assertFalse(result["safety"]["files_created_or_modified"])
        self.assertFalse(result["safety"]["command_center_contacted"])

    def test_rejects_unexpected_gateway_version(self):
        self.gateway.ping.return_value["version"] = "9.9.9"
        with self.assertRaisesRegex(GatewayError, "TEST_GATEWAY_PING_UNEXPECTED"):
            run_gateway_test_diagnostics(self.gateway)
        self.gateway.list_files.assert_not_called()

    def test_rejects_invalid_folder_listing(self):
        self.gateway.list_files.return_value = {"ok": True, "inbox": {}}
        with self.assertRaisesRegex(GatewayError, "TEST_GATEWAY_LIST_RESPONSE_INVALID"):
            run_gateway_test_diagnostics(self.gateway)
        self.gateway.inventory.assert_not_called()


class GatewayTestFixtureReadbackTests(unittest.TestCase):
    def setUp(self):
        self.gateway = Mock()
        self.content = (
            b"ARENA TEST GATEWAY ROUNDTRIP\\n"
            b"Purpose: validate TEST-only upload and download integrity.\\n"
            b"This harmless fixture contains no personal or production data.\\n"
        )
        self.gateway.ping.return_value = {
            "ok": True, "service": "ARENA_DRIVE_GATEWAY",
            "version": "1.2.3", "status": "ONLINE",
        }
        self.gateway.inventory.return_value = {
            "ok": True,
            "entries": [{
                "type": "file",
                "name": "ARENA_TEST_GATEWAY_ROUNDTRIP.txt",
                "id": "known-test-file-id",
                "size": 151,
            }],
            "truncated": False,
        }
        self.gateway.download_bytes.return_value = self.content

    def test_verifies_existing_fixture_without_uploading(self):
        result = run_gateway_test_fixture_readback(self.gateway)
        self.gateway.ping.assert_called_once_with()
        self.gateway.inventory.assert_called_once_with(max_depth=2, max_items=100)
        self.gateway.download_bytes.assert_called_once_with("known-test-file-id")
        self.gateway.upload_bytes.assert_not_called()
        self.assertEqual(result["status"], "COMPLETED")
        self.assertTrue(result["verification"]["byte_for_byte_match"])
        self.assertTrue(result["safety"]["read_only"])
        self.assertFalse(result["safety"]["files_created_or_modified"])

    def test_rejects_missing_or_duplicate_fixture(self):
        self.gateway.inventory.return_value["entries"] = []
        with self.assertRaisesRegex(
            GatewayError, "FAILED_AT_INVENTORY_GatewayError"
        ):
            run_gateway_test_fixture_readback(self.gateway)
        self.gateway.download_bytes.assert_not_called()
        self.gateway.upload_bytes.assert_not_called()

    def test_rejects_content_mismatch(self):
        self.gateway.download_bytes.return_value = b"unexpected content"
        with self.assertRaisesRegex(
            GatewayError, "FAILED_AT_READBACK_INTEGRITY_GatewayError"
        ):
            run_gateway_test_fixture_readback(self.gateway)
        self.gateway.upload_bytes.assert_not_called()


class GatewayTestTransferRoundtripTests(unittest.TestCase):
    def setUp(self):
        self.gateway = Mock()
        self.content = (
            b"ARENA TEST GATEWAY ROUNDTRIP\n"
            b"Purpose: validate TEST-only upload and download integrity.\n"
            b"This harmless fixture contains no personal or production data.\n"
        )
        import hashlib
        self.digest = hashlib.sha256(self.content).hexdigest()
        self.gateway.ping.return_value = {
            "ok": True, "service": "ARENA_DRIVE_GATEWAY",
            "version": "1.2.3", "status": "ONLINE",
        }
        self.gateway.upload_bytes.return_value = {
            "fileId": "test-drive-file-id",
            "fileSize": len(self.content),
            "sha256": self.digest,
        }
        self.gateway.download_bytes.return_value = self.content

    def test_uploads_then_reads_back_and_verifies_fixture(self):
        result = run_gateway_test_transfer_roundtrip(self.gateway)
        self.gateway.ping.assert_called_once_with()
        self.gateway.upload_bytes.assert_called_once_with(
            "ARENA_TEST_GATEWAY_ROUNDTRIP.txt", self.content, "text/plain"
        )
        self.gateway.download_bytes.assert_called_once_with("test-drive-file-id")
        self.assertEqual(result["status"], "COMPLETED")
        self.assertTrue(result["verification"]["byte_for_byte_match"])
        self.assertFalse(result["safety"]["production_accessed"])

    def test_rejects_bad_upload_receipt_without_downloading(self):
        self.gateway.upload_bytes.return_value["sha256"] = "0" * 64
        with self.assertRaisesRegex(GatewayError, "FAILED_AT_UPLOAD_RECEIPT_GatewayError"):
            run_gateway_test_transfer_roundtrip(self.gateway)
        self.gateway.download_bytes.assert_not_called()

    def test_rejects_readback_mismatch(self):
        self.gateway.download_bytes.return_value = b"corrupted"
        with self.assertRaisesRegex(GatewayError, "FAILED_AT_READBACK_INTEGRITY_GatewayError"):
            run_gateway_test_transfer_roundtrip(self.gateway)

    def test_rejects_unexpected_gateway_version_before_upload(self):
        self.gateway.ping.return_value["version"] = "9.9.9"
        with self.assertRaisesRegex(GatewayError, "FAILED_AT_PING_GatewayError"):
            run_gateway_test_transfer_roundtrip(self.gateway)
        self.gateway.upload_bytes.assert_not_called()

    def test_reports_failed_stage_without_exposing_exception_text(self):
        self.gateway.upload_bytes.side_effect = RuntimeError("sensitive response content")
        with self.assertRaisesRegex(
            GatewayError,
            "TEST_GATEWAY_ROUNDTRIP_FAILED_AT_UPLOAD_RuntimeError",
        ) as raised:
            run_gateway_test_transfer_roundtrip(self.gateway)
        self.assertNotIn("sensitive response content", str(raised.exception))
        self.gateway.download_bytes.assert_not_called()


if __name__ == "__main__":
    unittest.main()
