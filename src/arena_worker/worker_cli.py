"""CLI entry point for one authorized ARENA mission."""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone

from arena_worker.command_center import CommandCenterClient, CommandCenterError
from arena_worker.config import WorkerConfig
from arena_worker.gateway import DriveGatewayClient, GatewayConfig, GatewayError
from arena_worker.worker import MissionRunner


# This allowlist pins the diagnostic-only bridge to the user's TEST deployment.
# It is a deployment URL, not an authentication credential.
TEST_GATEWAY_URL = (
    "https://script.google.com/macros/s/"
    "AKfycbzQiBOcPAjU2_D-3Gzky2OCsVPDEh4cxHNLlzGyea-t21i1FLa1bMXXwEOtwpdmET5B/exec"
)


def build_mission_request(raw: str) -> dict:
    """Parse a strict, non-executable JSON command from a trusted issue body."""
    try:
        payload = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        raise ValueError("MISSION_JSON_INVALID") from None

    if not isinstance(payload, dict):
        raise ValueError("MISSION_SCHEMA_INVALID")

    action = payload.get("action")
    if action == "inventory_readonly":
        if set(payload) not in (
            {"action", "authorization"},
            {"action", "authorization", "max_depth"},
        ):
            raise ValueError("MISSION_SCHEMA_INVALID")
        max_depth = payload.get("max_depth", 8)
        if type(max_depth) is not int or not 0 <= max_depth <= 8:
            raise ValueError("MISSION_DEPTH_INVALID")
        if payload.get("authorization") != "READ_ONLY":
            raise ValueError("MISSION_AUTHORIZATION_INVALID")
        mission_fields = {"action": action, "authorization": "READ_ONLY", "max_depth": max_depth}
    elif action == "gateway_test_diagnostics":
        if set(payload) != {"action", "authorization", "target"}:
            raise ValueError("MISSION_SCHEMA_INVALID")
        if payload.get("authorization") != "READ_ONLY":
            raise ValueError("MISSION_AUTHORIZATION_INVALID")
        if payload.get("target") != "TEST":
            raise ValueError("MISSION_TARGET_NOT_ALLOWED")
        mission_fields = {
            "action": action,
            "authorization": "READ_ONLY",
            "target": "TEST",
        }
    elif action == "gateway_test_fixture_readback":
        if set(payload) != {"action", "authorization", "target"}:
            raise ValueError("MISSION_SCHEMA_INVALID")
        if payload.get("authorization") != "READ_ONLY":
            raise ValueError("MISSION_AUTHORIZATION_INVALID")
        if payload.get("target") != "TEST":
            raise ValueError("MISSION_TARGET_NOT_ALLOWED")
        mission_fields = {
            "action": action,
            "authorization": "READ_ONLY",
            "target": "TEST",
        }
    elif action == "gateway_test_transfer_roundtrip":
        if set(payload) != {"action", "authorization", "target"}:
            raise ValueError("MISSION_SCHEMA_INVALID")
        if payload.get("authorization") != "TEST_TRANSFER":
            raise ValueError("MISSION_AUTHORIZATION_INVALID")
        if payload.get("target") != "TEST":
            raise ValueError("MISSION_TARGET_NOT_ALLOWED")
        mission_fields = {
            "action": action,
            "authorization": "TEST_TRANSFER",
            "target": "TEST",
        }
    else:
        raise ValueError("MISSION_ACTION_NOT_ENABLED")

    mission_id = "ARENA_GH_" + datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    return {"mission_id": mission_id, **mission_fields}


def require_idle_queue(command_center: CommandCenterClient) -> None:
    """Refuse to enqueue if another mission is pending or running."""
    status = command_center.status()
    queues = status.get("queues") if isinstance(status, dict) else None
    if status.get("status") != "SERVER_ONLINE" or status.get("version") != "2.3.1":
        raise CommandCenterError("Command Center status is unexpected.")
    if not isinstance(queues, dict):
        raise CommandCenterError("Command Center queue status is incomplete.")
    pending = queues.get("PENDING")
    running = queues.get("RUNNING")
    if not isinstance(pending, int) or not isinstance(running, int):
        raise CommandCenterError("Command Center queue counters are invalid.")
    if pending != 0 or running != 0:
        raise CommandCenterError("QUEUE_NOT_IDLE")


def run_gateway_test_diagnostics(gateway: DriveGatewayClient) -> dict:
    """Run bounded, read-only HTTP diagnostics against the pinned TEST Gateway."""
    ping = gateway.ping()
    if (
        ping.get("ok") is not True
        or ping.get("service") != "ARENA_DRIVE_GATEWAY"
        or ping.get("version") != "1.2.3"
        or ping.get("status") != "ONLINE"
    ):
        raise GatewayError("TEST_GATEWAY_PING_UNEXPECTED")

    listing = gateway.list_files()
    summaries = {}
    for key in ("inbox", "outbox"):
        folder = listing.get(key) if isinstance(listing, dict) else None
        if not isinstance(folder, dict):
            raise GatewayError("TEST_GATEWAY_LIST_RESPONSE_INVALID")
        total = folder.get("totalFiles")
        returned = folder.get("returnedFiles")
        truncated = folder.get("truncated")
        if type(total) is not int or type(returned) is not int or type(truncated) is not bool:
            raise GatewayError("TEST_GATEWAY_LIST_RESPONSE_INVALID")
        summaries[key] = {
            "total_files": total,
            "returned_files": returned,
            "truncated": truncated,
        }

    inventory = gateway.inventory(max_depth=2, max_items=100)
    entries = inventory.get("entries") if isinstance(inventory, dict) else None
    if not isinstance(entries, list) or any(not isinstance(item, dict) for item in entries):
        raise GatewayError("TEST_GATEWAY_INVENTORY_RESPONSE_INVALID")
    file_count = sum(1 for item in entries if item.get("type") == "file")
    folder_count = sum(1 for item in entries if item.get("type") == "folder")

    # Expose metadata for this one known harmless fixture only. Never return
    # arbitrary filenames, file contents, or metadata for unrelated Drive files.
    fixture_name = "ARENA_TEST_GATEWAY_ROUNDTRIP.txt"
    fixture_matches = [
        item for item in entries
        if item.get("type") == "file" and item.get("name") == fixture_name
    ]
    fixture_files = []
    for item in fixture_matches:
        metadata = {"name": fixture_name}
        file_id = item.get("id") or item.get("fileId")
        file_size = item.get("size") if item.get("size") is not None else item.get("fileSize")
        mime_type = item.get("mimeType")
        modified_time = item.get("modifiedTime")
        if isinstance(file_id, str) and file_id:
            metadata["file_id"] = file_id
        if type(file_size) is int and file_size >= 0:
            metadata["file_size"] = file_size
        if isinstance(mime_type, str) and mime_type:
            metadata["mime_type"] = mime_type
        if isinstance(modified_time, str) and modified_time:
            metadata["modified_time"] = modified_time
        fixture_files.append(metadata)

    return {
        "status": "COMPLETED",
        "action": "gateway_test_diagnostics",
        "target": "TEST",
        "gateway": {
            "service": ping["service"],
            "version": ping["version"],
            "status": ping["status"],
        },
        "staging": summaries,
        "inventory": {
            "entry_count": len(entries),
            "file_count": file_count,
            "folder_count": folder_count,
            "truncated": inventory.get("truncated", True),
            "max_depth": 2,
            "max_items": 100,
        },
        "known_fixture": {
            "name": fixture_name,
            "match_count": len(fixture_files),
            "metadata": fixture_files,
        },
        "safety": {
            "read_only": True,
            "file_contents_downloaded": False,
            "files_created_or_modified": False,
            "command_center_contacted": False,
        },
    }


def run_gateway_test_fixture_readback(gateway: DriveGatewayClient) -> dict:
    """Verify the already-present harmless TEST fixture without uploading anything."""
    stage = "PING"
    fixture_name = "ARENA_TEST_GATEWAY_ROUNDTRIP.txt"
    expected_content = (
        b"ARENA TEST GATEWAY ROUNDTRIP\n"
        b"Purpose: validate TEST-only upload and download integrity.\n"
        b"This harmless fixture contains no personal or production data.\n"
    )
    import hashlib

    expected_sha256 = hashlib.sha256(expected_content).hexdigest()
    try:
        ping = gateway.ping()
        if (
            ping.get("ok") is not True
            or ping.get("service") != "ARENA_DRIVE_GATEWAY"
            or ping.get("version") != "1.2.3"
            or ping.get("status") != "ONLINE"
        ):
            raise GatewayError("TEST_GATEWAY_PING_UNEXPECTED")

        stage = "INVENTORY"
        inventory = gateway.inventory(max_depth=2, max_items=100)
        entries = inventory.get("entries") if isinstance(inventory, dict) else None
        if not isinstance(entries, list) or any(not isinstance(item, dict) for item in entries):
            raise GatewayError("TEST_GATEWAY_INVENTORY_RESPONSE_INVALID")

        matches = [
            item for item in entries
            if item.get("type") == "file" and item.get("name") == fixture_name
        ]
        if len(matches) != 1:
            raise GatewayError("TEST_GATEWAY_FIXTURE_MATCH_COUNT_INVALID")

        item = matches[0]
        file_id = item.get("id") or item.get("fileId")
        file_size = item.get("size") if item.get("size") is not None else item.get("fileSize")
        if not isinstance(file_id, str) or not file_id:
            raise GatewayError("TEST_GATEWAY_FIXTURE_ID_INVALID")
        if file_size != len(expected_content):
            raise GatewayError("TEST_GATEWAY_FIXTURE_SIZE_INVALID")

        stage = "DOWNLOAD"
        downloaded = gateway.download_bytes(file_id)
        stage = "READBACK_INTEGRITY"
        actual_sha256 = hashlib.sha256(downloaded).hexdigest()
        if downloaded != expected_content or actual_sha256 != expected_sha256:
            raise GatewayError("TEST_GATEWAY_FIXTURE_CONTENT_MISMATCH")
    except Exception as exc:
        raise GatewayError(
            f"TEST_GATEWAY_FIXTURE_READBACK_FAILED_AT_{stage}_{type(exc).__name__.upper()}"
        ) from None

    return {
        "status": "COMPLETED",
        "action": "gateway_test_fixture_readback",
        "target": "TEST",
        "file_name": fixture_name,
        "file_id": file_id,
        "file_size": len(expected_content),
        "sha256": expected_sha256,
        "verification": {
            "existing_file_found": True,
            "download_readback": "VERIFIED",
            "byte_for_byte_match": True,
        },
        "safety": {
            "read_only": True,
            "test_only": True,
            "file_contents_downloaded_for_verification": True,
            "files_created_or_modified": False,
            "production_accessed": False,
            "command_center_contacted": False,
        },
    }


def run_gateway_test_transfer_roundtrip(gateway: DriveGatewayClient) -> dict:
    """Upload one harmless fixture to the pinned TEST Drive and verify read-back."""
    stage = "PING"
    try:
        ping = gateway.ping()
        if (
            ping.get("ok") is not True
            or ping.get("service") != "ARENA_DRIVE_GATEWAY"
            or ping.get("version") != "1.2.3"
            or ping.get("status") != "ONLINE"
        ):
            raise GatewayError("TEST_GATEWAY_PING_UNEXPECTED")

        file_name = "ARENA_TEST_GATEWAY_ROUNDTRIP.txt"
        content = (
            b"ARENA TEST GATEWAY ROUNDTRIP\n"
            b"Purpose: validate TEST-only upload and download integrity.\n"
            b"This harmless fixture contains no personal or production data.\n"
        )
        import hashlib

        expected_sha256 = hashlib.sha256(content).hexdigest()
        stage = "UPLOAD"
        uploaded = gateway.upload_bytes(file_name, content, "text/plain")
        stage = "UPLOAD_RECEIPT"
        file_id = uploaded.get("fileId")
        if not isinstance(file_id, str) or not file_id:
            raise GatewayError("TEST_GATEWAY_UPLOAD_FILE_ID_INVALID")
        if uploaded.get("fileSize") != len(content) or uploaded.get("sha256") != expected_sha256:
            raise GatewayError("TEST_GATEWAY_UPLOAD_RECEIPT_INVALID")

        stage = "DOWNLOAD"
        downloaded = gateway.download_bytes(file_id)
        stage = "READBACK_INTEGRITY"
        actual_sha256 = hashlib.sha256(downloaded).hexdigest()
        if downloaded != content or actual_sha256 != expected_sha256:
            raise GatewayError("TEST_GATEWAY_ROUNDTRIP_INTEGRITY_FAILED")
    except Exception as exc:
        # Report only the stage and exception class; never print response bodies,
        # request URLs, credentials, or arbitrary exception text into Actions logs.
        raise GatewayError(f"TEST_GATEWAY_ROUNDTRIP_FAILED_AT_{stage}_{type(exc).__name__.upper()}") from None

    return {
        "status": "COMPLETED",
        "action": "gateway_test_transfer_roundtrip",
        "target": "TEST",
        "file_name": file_name,
        "file_id": file_id,
        "file_size": len(content),
        "sha256": expected_sha256,
        "verification": {
            "upload_receipt": "VERIFIED",
            "download_readback": "VERIFIED",
            "byte_for_byte_match": True,
        },
        "safety": {
            "test_only": True,
            "production_accessed": False,
            "command_center_contacted": False,
            "production_files_modified": False,
            "test_file_uploaded": True,
            "test_file_downloaded_for_verification": True,
        },
    }


def main() -> int:
    try:
        command_requested = "ARENA_MISSION_JSON" in os.environ
        raw_request = os.environ.get("ARENA_MISSION_JSON", "").strip()

        if command_requested:
            mission = build_mission_request(raw_request)
            if mission["action"] in (
                "gateway_test_diagnostics",
                "gateway_test_fixture_readback",
                "gateway_test_transfer_roundtrip",
            ):
                gateway_config = GatewayConfig.from_env()
                if gateway_config.url != TEST_GATEWAY_URL:
                    raise GatewayError("GATEWAY_URL_DOES_NOT_MATCH_PINNED_TEST_DEPLOYMENT")
                gateway = DriveGatewayClient(gateway_config)
                if mission["action"] == "gateway_test_diagnostics":
                    result = run_gateway_test_diagnostics(gateway)
                elif mission["action"] == "gateway_test_fixture_readback":
                    result = run_gateway_test_fixture_readback(gateway)
                else:
                    result = run_gateway_test_transfer_roundtrip(gateway)
                print(json.dumps(result, sort_keys=True))
                return 0

            command_center = CommandCenterClient(WorkerConfig.from_env())
            gateway = DriveGatewayClient(GatewayConfig.from_env())
            command_center.ping()
            gateway.ping()
            require_idle_queue(command_center)
            queued = command_center.enqueue(mission)
            if queued.get("status") != "QUEUED" or queued.get("mission_id") != mission["mission_id"]:
                raise CommandCenterError("MISSION_ENQUEUE_NOT_CONFIRMED")
            result = MissionRunner(command_center, gateway).run_once(
                expected_mission_id=mission["mission_id"]
            )
        else:
            command_center = CommandCenterClient(WorkerConfig.from_env())
            gateway = DriveGatewayClient(GatewayConfig.from_env())
            result = MissionRunner(command_center, gateway).run_once()
    except Exception as exc:
        safe_error = "UNCLASSIFIED"
        if isinstance(exc, GatewayError):
            candidate = str(exc)
            prefixes = (
                "TEST_GATEWAY_ROUNDTRIP_FAILED_AT_",
                "TEST_GATEWAY_FIXTURE_READBACK_FAILED_AT_",
            )
            if (
                candidate.startswith(prefixes)
                and candidate.isascii()
                and len(candidate) <= 120
                and all(char.isupper() or char.isdigit() or char == "_" for char in candidate)
            ):
                safe_error = candidate
        print(json.dumps({
            "status": "WORKER_ERROR",
            "error": "WORKER_EXECUTION_FAILED",
            "detail": safe_error,
            "error_type": type(exc).__name__,
        }, sort_keys=True))
        return 1

    print(json.dumps(result, sort_keys=True))
    return 1 if result.get("status") not in ("COMPLETED", "EMPTY") else 0


if __name__ == "__main__":
    sys.exit(main())
