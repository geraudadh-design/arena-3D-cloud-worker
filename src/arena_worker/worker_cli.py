"""CLI entry point for one manually dispatched ARENA mission."""
from __future__ import annotations

import json
import sys

from arena_worker.command_center import CommandCenterClient
from arena_worker.config import WorkerConfig
from arena_worker.gateway import DriveGatewayClient, GatewayConfig
from arena_worker.worker import MissionRunner


def main() -> int:
    try:
        command_center = CommandCenterClient(WorkerConfig.from_env())
        gateway = DriveGatewayClient(GatewayConfig.from_env())
        result = MissionRunner(command_center, gateway).run_once()
    except Exception as exc:
        # Exceptions from clients are already sanitized; avoid dumping request
        # objects, environment variables, or lease contents.
        message = str(exc)
        print(json.dumps({
            "status": "WORKER_ERROR",
            "error": message if message.isascii() else "UNEXPECTED_WORKER_ERROR",
        }))
        return 1

    print(json.dumps(result, sort_keys=True))
    return 1 if result.get("status") == "FAILED" else 0


if __name__ == "__main__":
    sys.exit(main())
