"""Authenticated client for ARENA Command Center V2.3.1.

The Command Center token is sent only in HTTPS request bodies and is never
included in exception messages or object representations.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from arena_worker.config import WorkerConfig


class CommandCenterError(RuntimeError):
    """Raised for safe Command Center communication or protocol failures."""


@dataclass
class CommandCenterClient:
    config: WorkerConfig
    timeout: int = 45

    def _post(self, action: str, **fields) -> dict:
        payload = {"action": action, **fields, "token": self.config.arena_secret}
        request = Request(
            self.config.arena_url,
            data=json.dumps(payload, separators=(",", ":")).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
        except HTTPError as exc:
            raise CommandCenterError(
                f"Command Center HTTP error: {exc.code}."
            ) from None
        except (URLError, TimeoutError, OSError):
            raise CommandCenterError("Command Center connection failed.") from None

        try:
            result = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise CommandCenterError(
                "Command Center returned an invalid JSON response."
            ) from None

        if not isinstance(result, dict):
            raise CommandCenterError("Command Center returned an invalid response shape.")
        if result.get("status") == "ERROR":
            message = result.get("message")
            safe_message = message if isinstance(message, str) and message.isascii() else "REQUEST_REJECTED"
            raise CommandCenterError(f"Command Center rejected {action}: {safe_message}.")
        return result

    def ping(self) -> dict:
        result = self._post("ping")
        if result.get("status") != "SERVER_ONLINE" or result.get("version") != "2.3.1":
            raise CommandCenterError("Command Center version or ping response is unexpected.")
        return result

    def status(self) -> dict:
        return self._post("status")

    def enqueue(self, mission: dict) -> dict:
        if not isinstance(mission, dict) or mission.get("authorization") != "READ_ONLY":
            raise CommandCenterError("Only READ_ONLY mission objects may be enqueued.")
        return self._post("enqueue", mission=mission)

    def claim_next(self) -> dict:
        # Never retry this call automatically after an ambiguous network failure:
        # the server may already have issued a lease to this worker.
        result = self._post("next")
        if result.get("status") == "EMPTY":
            return result
        required = ("file_id", "mission_id", "mission", "lease_token",
                    "lease_until", "claim_generation", "attempt")
        if result.get("status") != "MISSION_READY" or any(
            key not in result for key in required
        ):
            raise CommandCenterError("Command Center returned an incomplete mission lease.")
        if not isinstance(result["mission"], dict):
            raise CommandCenterError("Command Center returned an invalid mission.")
        if result["mission"].get("authorization") != "READ_ONLY":
            raise CommandCenterError("Command Center returned a non-READ_ONLY mission.")
        return result

    def heartbeat(self, lease: dict) -> dict:
        return self._post(
            "heartbeat",
            file_id=lease["file_id"],
            mission_id=lease["mission_id"],
            lease_token=lease["lease_token"],
        )

    def get_mission(self, lease: dict) -> dict:
        return self._post(
            "get_mission",
            mission_id=lease["mission_id"],
            lease_token=lease["lease_token"],
        )

    def complete(self, lease: dict, result: dict) -> dict:
        return self._post(
            "complete",
            file_id=lease["file_id"],
            mission_id=lease["mission_id"],
            lease_token=lease["lease_token"],
            result=result,
        )
