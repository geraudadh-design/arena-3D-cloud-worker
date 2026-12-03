"""Single-lease ARENA mission runner.

This first safe handler supports inventory_readonly as a Gateway V1
connectivity/staging-listing check. It does not inspect or modify character
assets and does not create or publish production files.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from arena_worker.command_center import CommandCenterClient, CommandCenterError
from arena_worker.gateway import DriveGatewayClient, GatewayError


@dataclass
class MissionRunner:
    command_center: CommandCenterClient
    gateway: DriveGatewayClient

    def run_once(self) -> dict:
        """Claim at most one mission, verify its lease, execute, and complete."""
        self.command_center.ping()
        self.gateway.ping()

        lease = self.command_center.claim_next()
        if lease.get("status") == "EMPTY":
            return {"status": "EMPTY"}

        self._verify_lease(lease)
        self.command_center.heartbeat(lease)

        mission = lease["mission"]
        action = mission.get("action")
        if action != "inventory_readonly":
            # Do not reinterpret unknown mission instructions as executable work.
            result = {
                "status": "FAILED",
                "error_code": "UNSUPPORTED_READ_ONLY_HANDLER",
                "action": action if isinstance(action, str) else "UNKNOWN",
            }
            self.command_center.complete(lease, result)
            return result

        try:
            listing = self.gateway.list_files()
            if not isinstance(listing, dict):
                raise GatewayError("Gateway listing response is invalid.")
            evidence = {
                "scope": "ARENA_DRIVE_GATEWAY_V1_LIST_RESPONSE",
                "gateway_status": listing.get("status", "UNSPECIFIED"),
                "response_fields": sorted(str(key) for key in listing.keys()),
            }
            result = {
                "status": "COMPLETED",
                "action": "inventory_readonly",
                "evidence": evidence,
                "limitations": [
                    "This is a Gateway V1 listing check only.",
                    "It is not a complete inventory of all ARENA character assets.",
                    "No source file was downloaded, changed, or overwritten.",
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
