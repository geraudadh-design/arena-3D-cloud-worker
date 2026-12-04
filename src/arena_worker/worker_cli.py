"""CLI entry point for one authorized ARENA read-only mission."""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone

from arena_worker.command_center import CommandCenterClient, CommandCenterError
from arena_worker.config import WorkerConfig
from arena_worker.gateway import DriveGatewayClient, GatewayConfig
from arena_worker.worker import MissionRunner


def build_mission_request(raw: str) -> dict:
    """Parse a strict, non-executable JSON command from a trusted issue body."""
    try:
        payload = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        raise ValueError("MISSION_JSON_INVALID") from None

    if not isinstance(payload, dict) or set(payload) not in ({"action", "authorization"}, {"action", "authorization", "max_depth"}):
        raise ValueError("MISSION_SCHEMA_INVALID")
    max_depth = payload.get("max_depth", 8)
    if type(max_depth) is not int or not 0 <= max_depth <= 8:
        raise ValueError("MISSION_DEPTH_INVALID")
    if payload.get("action") != "inventory_readonly":
        raise ValueError("MISSION_ACTION_NOT_ENABLED")
    if payload.get("authorization") != "READ_ONLY":
        raise ValueError("MISSION_AUTHORIZATION_INVALID")

    mission_id = "ARENA_GH_" + datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    return {
        "mission_id": mission_id,
        "action": "inventory_readonly",
        "authorization": "READ_ONLY",
        "max_depth": max_depth,
    }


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


def main() -> int:
    try:
        command_center = CommandCenterClient(WorkerConfig.from_env())
        gateway = DriveGatewayClient(GatewayConfig.from_env())
        command_requested = "ARENA_MISSION_JSON" in os.environ
        raw_request = os.environ.get("ARENA_MISSION_JSON", "").strip()

        if command_requested:
            mission = build_mission_request(raw_request)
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
            result = MissionRunner(command_center, gateway).run_once()
    except Exception:
        print(json.dumps({
            "status": "WORKER_ERROR",
            "error": "WORKER_EXECUTION_FAILED",
        }))
        return 1

    print(json.dumps(result, sort_keys=True))
    return 1 if result.get("status") not in ("COMPLETED", "EMPTY") else 0


if __name__ == "__main__":
    sys.exit(main())
