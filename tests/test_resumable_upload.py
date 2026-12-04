import hashlib
import unittest
from unittest.mock import Mock

from arena_worker.gateway import DriveGatewayClient, GatewayConfig, GatewayError


class ResumableUploadTests(unittest.TestCase):
    def setUp(self):
        self.client = DriveGatewayClient(
            GatewayConfig("https://example.invalid/exec", "test-token")
        )
        self.content = b"abcdefghijklmnopqrstuvwxyz"
        self.digest = hashlib.sha256(self.content).hexdigest()

    def test_resumes_from_last_durable_chunk_checkpoint(self):
        checkpoints = []
        calls = []
        failed_once = {"value": False}

        def post(action, **fields):
            calls.append((action, fields))
            if action == "upload_start":
                return {"sessionId": "session-1", "chunkSize": 10, "totalChunks": 3}
            if action == "upload_chunk" and fields["index"] == 1 and not failed_once["value"]:
                failed_once["value"] = True
                raise GatewayError("simulated connection loss")
            if action == "upload_finish":
                return {"fileId": "drive-file-1", "fileSize": 26, "sha256": self.digest}
            return {"status": "CHUNK_RECEIVED"}

        self.client._post = Mock(side_effect=post)
        with self.assertRaisesRegex(GatewayError, "simulated connection loss"):
            self.client.upload_bytes_resumable(
                "resume.bin", self.content, checkpoint_callback=checkpoints.append
            )

        saved = checkpoints[-1]
        self.assertEqual(saved["sessionId"], "session-1")
        self.assertEqual(saved["nextChunkIndex"], 1)
        self.assertFalse(saved["finalizationStarted"])

        calls.clear()
        result = self.client.upload_bytes_resumable(
            "resume.bin",
            self.content,
            checkpoint_callback=checkpoints.append,
            resume_state=saved,
        )
        self.assertEqual(result["fileId"], "drive-file-1")
        self.assertEqual(
            [fields["index"] for action, fields in calls if action == "upload_chunk"],
            [1, 2],
        )
        self.assertNotIn("upload_start", [action for action, _ in calls])
        self.assertEqual(checkpoints[-1]["completed"], True)

    def test_persists_finalization_barrier_and_refuses_ambiguous_replay(self):
        checkpoints = []

        def post(action, **fields):
            if action == "upload_start":
                return {"sessionId": "session-2", "chunkSize": 64, "totalChunks": 1}
            if action == "upload_finish":
                raise GatewayError("simulated lost finish response")
            return {"status": "CHUNK_RECEIVED"}

        self.client._post = Mock(side_effect=post)
        with self.assertRaisesRegex(GatewayError, "lost finish response"):
            self.client.upload_bytes_resumable(
                "finalize.bin", self.content, checkpoint_callback=checkpoints.append
            )

        saved = checkpoints[-1]
        self.assertTrue(saved["finalizationStarted"])
        self.assertEqual(saved["nextChunkIndex"], 1)

        self.client._post.reset_mock()
        with self.assertRaisesRegex(GatewayError, "UPLOAD_FINALIZATION_OUTCOME_UNKNOWN"):
            self.client.upload_bytes_resumable(
                "finalize.bin",
                self.content,
                checkpoint_callback=checkpoints.append,
                resume_state=saved,
            )
        self.client._post.assert_not_called()

    def test_rejects_checkpoint_for_different_payload(self):
        checkpoint = {
            "version": 1,
            "sessionId": "session-3",
            "fileName": "other.bin",
            "fileSize": len(self.content),
            "mimeType": "application/octet-stream",
            "sha256": self.digest,
            "chunkSize": 64,
            "totalChunks": 1,
            "nextChunkIndex": 0,
            "finalizationStarted": False,
        }
        self.client._post = Mock()
        with self.assertRaisesRegex(GatewayError, "does not match"):
            self.client.upload_bytes_resumable(
                "resume.bin",
                self.content,
                checkpoint_callback=lambda state: None,
                resume_state=checkpoint,
            )
        self.client._post.assert_not_called()


    def test_rejects_backslash_in_filename(self):
        self.client._post = Mock()
        with self.assertRaisesRegex(GatewayError, "filename is invalid"):
            self.client.upload_bytes_resumable(
                r"folder\\file.bin",
                self.content,
                checkpoint_callback=lambda state: None,
            )
        self.client._post.assert_not_called()


    def test_completed_checkpoint_returns_receipt_without_network(self):
        checkpoint = {
            "version": 1,
            "sessionId": "session-complete",
            "fileName": "done.bin",
            "fileSize": len(self.content),
            "mimeType": "application/octet-stream",
            "sha256": self.digest,
            "chunkSize": 64,
            "totalChunks": 1,
            "nextChunkIndex": 1,
            "finalizationStarted": True,
            "completed": True,
            "fileId": "drive-file-complete",
        }
        self.client._post = Mock()
        result = self.client.upload_bytes_resumable(
            "done.bin",
            self.content,
            checkpoint_callback=lambda state: None,
            resume_state=checkpoint,
        )
        self.assertEqual(result["fileId"], "drive-file-complete")
        self.assertEqual(result["sha256"], self.digest)
        self.client._post.assert_not_called()

    def test_rejects_boolean_chunk_size_in_checkpoint(self):
        checkpoint = {
            "version": 1,
            "sessionId": "session-bool",
            "fileName": "bool.bin",
            "fileSize": len(self.content),
            "mimeType": "application/octet-stream",
            "sha256": self.digest,
            "chunkSize": True,
            "totalChunks": 26,
            "nextChunkIndex": 0,
            "finalizationStarted": False,
        }
        self.client._post = Mock()
        with self.assertRaisesRegex(GatewayError, "chunk size is invalid"):
            self.client.upload_bytes_resumable(
                "bool.bin",
                self.content,
                checkpoint_callback=lambda state: None,
                resume_state=checkpoint,
            )
        self.client._post.assert_not_called()


    def test_lost_upload_start_response_reuses_precommitted_idempotency_key(self):
        checkpoints = []
        calls = []
        start_seen = {}

        def post(action, **fields):
            calls.append((action, fields))
            if action == "upload_start":
                key = fields["idempotencyKey"]
                if key not in start_seen:
                    start_seen[key] = "session-start-recovered"
                    raise GatewayError("simulated lost upload_start response")
                self.assertEqual(start_seen[key], "session-start-recovered")
                return {
                    "sessionId": start_seen[key],
                    "chunkSize": 64,
                    "totalChunks": 1,
                }
            if action == "upload_finish":
                return {
                    "fileId": "drive-file-start-recovered",
                    "fileSize": len(self.content),
                    "sha256": self.digest,
                }
            return {"status": "CHUNK_RECEIVED"}

        self.client._post = Mock(side_effect=post)
        with self.assertRaisesRegex(GatewayError, "lost upload_start response"):
            self.client.upload_bytes_resumable(
                "start-recovery.bin",
                self.content,
                checkpoint_callback=checkpoints.append,
            )

        # The operation key must already be durable even though start failed.
        pending = checkpoints[-1]
        self.assertTrue(pending["startPending"])
        self.assertRegex(pending["idempotencyKey"], r"^[0-9a-f]{32}$")
        self.assertNotIn("sessionId", pending)

        calls.clear()
        result = self.client.upload_bytes_resumable(
            "start-recovery.bin",
            self.content,
            checkpoint_callback=checkpoints.append,
            resume_state=pending,
        )
        self.assertEqual(result["fileId"], "drive-file-start-recovered")
        start_calls = [fields for action, fields in calls if action == "upload_start"]
        self.assertEqual(len(start_calls), 1)
        self.assertEqual(start_calls[0]["idempotencyKey"], pending["idempotencyKey"])
        self.assertEqual(start_calls[0]["fileName"], "start-recovery.bin")
        self.assertFalse(checkpoints[-1]["startPending"])
        self.assertEqual(checkpoints[-1]["sessionId"], "session-start-recovered")
        self.assertTrue(checkpoints[-1]["completed"])

    def test_rejects_malformed_idempotency_key_before_network(self):
        checkpoint = {
            "version": 1,
            "idempotencyKey": "not-a-valid-operation-key",
            "startPending": True,
            "fileName": "bad-key.bin",
            "fileSize": len(self.content),
            "mimeType": "application/octet-stream",
            "sha256": self.digest,
            "nextChunkIndex": 0,
            "finalizationStarted": False,
        }
        self.client._post = Mock()
        with self.assertRaisesRegex(GatewayError, "idempotency key is invalid"):
            self.client.upload_bytes_resumable(
                "bad-key.bin",
                self.content,
                checkpoint_callback=lambda state: None,
                resume_state=checkpoint,
            )
        self.client._post.assert_not_called()


    def test_rejects_invalid_position_in_pending_start_checkpoint(self):
        checkpoint = {
            "version": 1,
            "idempotencyKey": "0123456789abcdef0123456789abcdef",
            "startPending": True,
            "fileName": "bad-position.bin",
            "fileSize": len(self.content),
            "mimeType": "application/octet-stream",
            "sha256": self.digest,
            "nextChunkIndex": True,
            "finalizationStarted": False,
        }
        self.client._post = Mock()
        with self.assertRaisesRegex(GatewayError, "resume position is invalid"):
            self.client.upload_bytes_resumable(
                "bad-position.bin",
                self.content,
                checkpoint_callback=lambda state: None,
                resume_state=checkpoint,
            )
        self.client._post.assert_not_called()


    def test_idempotent_start_can_return_already_completed_receipt(self):
        checkpoints = []
        self.client._post = Mock(return_value={
            "status": "UPLOAD_COMPLETED",
            "fileId": "drive-file-already-done",
            "fileName": "already-done.bin",
            "fileSize": len(self.content),
            "sha256": self.digest,
            "idempotentReplay": True,
        })
        result = self.client.upload_bytes_resumable(
            "already-done.bin",
            self.content,
            checkpoint_callback=checkpoints.append,
        )
        self.assertEqual(result["fileId"], "drive-file-already-done")
        self.assertEqual(result["sha256"], self.digest)
        self.assertTrue(checkpoints[-1]["completed"])
        self.assertEqual(checkpoints[-1]["fileId"], "drive-file-already-done")
        self.assertEqual(self.client._post.call_args.args[0], "upload_start")
        self.client._post.assert_called_once()


if __name__ == "__main__":
    unittest.main()
