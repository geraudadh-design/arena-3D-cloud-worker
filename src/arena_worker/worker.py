"""Single-lease ARENA mission runner.

This first safe handler supports inventory_readonly as a bounded metadata
inventory of the ARENA Drive root tree. It does not download, modify, or publish
production files.
"""
from __future__ import annotations

from dataclasses import dataclass

from arena_worker.command_center import CommandCenterClient, CommandCenterError
from arena_worker.gateway import DriveGatewayClient, GatewayError


@dataclass
class MissionRunner:
    command_center: CommandCenterClient
    gateway: DriveGatewayClient

    def run_once(self, expected_mission_id: str | None = None) -> dict:
        """Claim at most one mission, verify its lease, execute, and complete."""
        self.command_center.ping()
        self.gateway.ping()

        lease = self.command_center.claim_next()
        if lease.get("status") == "EMPTY":
            return {"status": "EMPTY"}

        # Fail closed if a different queue item races ahead of this command.
        claimed_mission_id = lease.get("mission_id")
        if expected_mission_id and claimed_mission_id != expected_mission_id:
            return {
                "status": "QUEUE_ORDER_MISMATCH",
                "expected_mission_id": expected_mission_id,
                "claimed_mission_id": claimed_mission_id,
                "note": "No mission code was executed; the unrelated lease will expire and be reconciled.",
            }

        self._verify_lease(lease)
        self.command_center.heartbeat(lease)

        mission = lease["mission"]
        action = mission.get("action")
        if action != "inventory_readonly":
            result = {
                "status": "FAILED",
                "error_code": "UNSUPPORTED_READ_ONLY_HANDLER",
                "action": action if isinstance(action, str) else "UNKNOWN",
            }
            self.command_center.complete(lease, result)
            return result

        try:
            max_depth = mission.get("max_depth", 8)
            if type(max_depth) is not int or not 0 <= max_depth <= 8:
                raise GatewayError("Mission inventory depth is invalid.")
            inventory = self.gateway.inventory(max_depth=max_depth, max_items=1000)
            if not isinstance(inventory, dict):
                raise GatewayError("Gateway inventory response is invalid.")
            entries = inventory.get("entries")
            if not isinstance(entries, list):
                raise GatewayError("Gateway inventory entries are invalid.")
            files = sum(1 for item in entries if item.get("type") == "file")
            folders = sum(1 for item in entries if item.get("type") == "folder")
            evidence = {
                "scope": "ARENA_3D_STUDIO_ROOT_TREE_METADATA",
                "gateway_version": inventory.get("version", "UNSPECIFIED"),
                "root_name": inventory.get("rootFolder", inventory.get("rootName", "UNSPECIFIED")),
                "entry_count": len(entries),
                "file_count": files,
                "folder_count": folders,
                "truncated": inventory.get("truncated", True),
                "max_depth": inventory.get("maxDepth", 8),
                "max_items": inventory.get("maxItems", 1000),
                # Keep the bounded metadata listing in the mission evidence so
                # the folder tree can be inspected without downloading files.
                "entries": entries,
            }
            result = {
                "status": "COMPLETED",
                "action": "inventory_readonly",
                "evidence": evidence,
                "limitations": [
                    "This is a bounded metadata-only inventory of the ARENA Drive root tree.",
                    "The inventory may be truncated at its depth or item limit.",
                    "No file contents were downloaded and no source was changed or overwritten.",
                ],
            }
            self.command_center.heartbeat(lease)
            self.command_center.complete(lease, result)
            return result
        except GatewayError:
            result = {
                "status": "FAILED",
                "action": "inventory_readonly",
                "error_code": "GATEWAY_LIST_OPERATION_FAILED",
            }
            self.command_center.complete(lease, result)
            return result

    def _verify_lease(self, lease: dict) -> None:
        required = ("file_id", "mission_id", "lease_token", "claim_generation")
        if any(not lease.get(key) for key in required):
            raise CommandCenterError("Mission lease is incomplete.")
        if lease.get("mission", {}).get("authorization") != "READ_ONLY":
            raise CommandCenterError("Mission authorization is not READ_ONLY.")

        current = self.command_center.get_mission(lease)
        if not isinstance(current, dict):
            raise CommandCenterError("Mission state response is invalid.")
        if current.get("mission_id") != lease["mission_id"]:
            raise CommandCenterError("Mission identity changed during lease verification.")
        if current.get("file_id") != lease["file_id"]:
            raise CommandCenterError("Mission file identity changed during lease verification.")
        if current.get("state") != "RUNNING":
            raise CommandCenterError("Mission is no longer in RUNNING state.")
