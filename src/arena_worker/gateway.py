"""Authenticated client for the ARENA Drive Gateway V1 transfer API.

The Gateway credentials are separate from the Command Center credentials.
No endpoint or secret is stored in this public repository.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import uuid
from dataclasses import dataclass, field
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


class GatewayError(RuntimeError):
    """Raised when a Gateway operation fails safely."""


@dataclass(frozen=True)
class GatewayConfig:
    url: str
    token: str = field(repr=False)

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> "GatewayConfig":
        env = os.environ if environ is None else environ
        url = env.get("ARENA_GATEWAY_URL", "").strip()
        token = env.get("ARENA_GATEWAY_TOKEN", "").strip()

        if not url:
            raise GatewayError("Required setting ARENA_GATEWAY_URL is missing.")
        if not token:
            raise GatewayError("Required setting ARENA_GATEWAY_TOKEN is missing.")

        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.netloc:
            raise GatewayError("ARENA_GATEWAY_URL must be an absolute HTTPS URL.")
        if parsed.username or parsed.password:
            raise GatewayError("ARENA_GATEWAY_URL must not contain embedded credentials.")
        if parsed.query or parsed.fragment:
            raise GatewayError("ARENA_GATEWAY_URL must not contain a query string or fragment.")

        return cls(url=url.rstrip("/"), token=token)


class DriveGatewayClient:
    CHUNK_SIZE = 12 * 1024
    MAX_FILE_SIZE = 5 * 1024 * 1024

    def __init__(self, config: GatewayConfig, timeout: int = 60):
        self._config = config
        self._timeout = timeout

    def _post(self, action: str, **fields) -> dict:
        payload = {"action": action, **fields, "token": self._config.token}
        request = Request(
            self._config.url,
            data=json.dumps(payload, separators=(",", ":")).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=self._timeout) as response:
                raw = response.read()
        except HTTPError as exc:
            raise GatewayError(f"Gateway HTTP error: {exc.code}.") from None
        except (URLError, TimeoutError, OSError):
            raise GatewayError("Gateway connection failed.") from None

        try:
            result = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise GatewayError("Gateway returned an invalid response.") from None

        if not isinstance(result, dict):
            raise GatewayError("Gateway returned an invalid response shape.")
        if result.get("ok") is not True:
            code = result.get("error")
            safe_code = code if isinstance(code, str) and code.isascii() else "UNKNOWN"
            raise GatewayError(f"Gateway rejected action {action}: {safe_code}.")
        return result

    def ping(self) -> dict:
        return self._post("ping")

    def list_files(self) -> dict:
        """List the legacy INBOX/OUTBOX staging folders."""
        return self._post("list")

    def inventory(self, max_depth: int = 5, max_items: int = 500) -> dict:
        """Read bounded metadata for the ARENA root tree; never reads file bytes."""
        if not isinstance(max_depth, int) or not 0 <= max_depth <= 8:
            raise GatewayError("Inventory max_depth must be between 0 and 8.")
        if not isinstance(max_items, int) or not 1 <= max_items <= 1000:
            raise GatewayError("Inventory max_items must be between 1 and 1000.")
        return self._post("inventory", maxDepth=max_depth, maxItems=max_items)

    def upload_bytes(self, file_name: str, content: bytes,
                     mime_type: str = "application/octet-stream") -> dict:
        if not isinstance(content, bytes) or not content:
            raise GatewayError("Upload content must be non-empty bytes.")
        if len(content) > self.MAX_FILE_SIZE:
            raise GatewayError("Upload exceeds the Gateway 5 MiB limit.")
        if not file_name or "/" in file_name or "\\" in file_name:
            raise GatewayError("Upload filename is invalid.")

        digest = hashlib.sha256(content).hexdigest()
        started = self._post(
            "upload_start",
            fileName=file_name,
            fileSize=len(content),
            sha256=digest,
            mimeType=mime_type,
        )
        session_id = started.get("sessionId")
        chunk_size = started.get("chunkSize", self.CHUNK_SIZE)
        total_chunks = started.get("totalChunks")
        if not isinstance(session_id, str) or not session_id:
            raise GatewayError("Gateway upload session response is invalid.")
        if not isinstance(chunk_size, int) or chunk_size <= 0:
            raise GatewayError("Gateway upload chunk size is invalid.")
        expected_chunks = (len(content) + chunk_size - 1) // chunk_size
        if total_chunks != expected_chunks:
            raise GatewayError("Gateway upload chunk count is inconsistent.")

        for index in range(total_chunks):
            part = content[index * chunk_size:(index + 1) * chunk_size]
            self._post(
                "upload_chunk",
                sessionId=session_id,
                index=index,
                data=base64.b64encode(part).decode("ascii"),
            )

        finished = self._post("upload_finish", sessionId=session_id)
        if finished.get("sha256") != digest or finished.get("fileSize") != len(content):
            raise GatewayError("Uploaded file integrity verification failed.")
        return finished

    def upload_bytes_resumable(
        self,
        file_name: str,
        content: bytes,
        mime_type: str = "application/octet-stream",
        *,
        checkpoint_callback,
        resume_state: dict | None = None,
    ) -> dict:
        """Upload with caller-owned checkpoints and an idempotent start key.

        The first checkpoint (including its idempotencyKey) is persisted before
        upload_start is sent. If that response is lost, resume_state can retry
        the same request and the Gateway must return the original session.
        The callback must durably save each checkpoint before returning.
        """
        if not callable(checkpoint_callback):
            raise GatewayError("A durable checkpoint_callback is required.")
        if not isinstance(content, bytes) or not content:
            raise GatewayError("Upload content must be non-empty bytes.")
        if len(content) > self.MAX_FILE_SIZE:
            raise GatewayError("Upload exceeds the Gateway 5 MiB limit.")
        if not isinstance(file_name, str) or not file_name.strip() or "/" in file_name or "\\" in file_name:
            raise GatewayError("Upload filename is invalid.")
        if not isinstance(mime_type, str) or not mime_type.strip():
            raise GatewayError("Upload MIME type is invalid.")

        digest = hashlib.sha256(content).hexdigest()
        expected_chunks_for = lambda size: (len(content) + size - 1) // size
        metadata = {
            "fileName": file_name,
            "fileSize": len(content),
            "mimeType": mime_type,
            "sha256": digest,
        }

        def request_start(idempotency_key: str) -> dict:
            started = self._post(
                "upload_start",
                idempotencyKey=idempotency_key,
                **metadata,
            )
            if started.get("status") == "UPLOAD_COMPLETED":
                file_id = started.get("fileId")
                if (
                    not isinstance(file_id, str) or not file_id
                    or type(started.get("fileSize")) is not int
                    or started.get("fileSize") != len(content)
                    or started.get("fileName", file_name) != file_name
                    or started.get("sha256") != digest
                ):
                    raise GatewayError("Gateway completed upload receipt is invalid.")
                return {
                    "completedReceipt": {
                        "fileId": file_id,
                        "fileName": started.get("fileName", file_name),
                        "fileSize": len(content),
                        "sha256": digest,
                    }
                }
            if started.get("status") not in (None, "UPLOAD_STARTED"):
                raise GatewayError("Gateway upload start status is invalid.")
            session_id = started.get("sessionId")
            chunk_size = started.get("chunkSize", self.CHUNK_SIZE)
            total_chunks = started.get("totalChunks")
            if not isinstance(session_id, str) or not session_id:
                raise GatewayError("Gateway upload session response is invalid.")
            if type(chunk_size) is not int or chunk_size <= 0:
                raise GatewayError("Gateway upload chunk size is invalid.")
            if type(total_chunks) is not int or total_chunks != expected_chunks_for(chunk_size):
                raise GatewayError("Gateway upload chunk count is inconsistent.")
            return {
                "sessionId": session_id,
                "chunkSize": chunk_size,
                "totalChunks": total_chunks,
            }

        if resume_state is None:
            # Persist the stable operation identity BEFORE the network call.
            state = {
                "version": 1,
                **metadata,
                "idempotencyKey": uuid.uuid4().hex,
                "nextChunkIndex": 0,
                "finalizationStarted": False,
                "startPending": True,
            }
            checkpoint_callback(dict(state))
        else:
            if not isinstance(resume_state, dict):
                raise GatewayError("Upload resume checkpoint is invalid.")
            state = dict(resume_state)
            expected = {"version": 1, **metadata}
            if any(state.get(key) != value for key, value in expected.items()):
                raise GatewayError("Upload resume checkpoint does not match this payload.")
            if state.get("completed") is True:
                file_id = state.get("fileId")
                if not isinstance(file_id, str) or not file_id:
                    raise GatewayError("Completed upload checkpoint has no valid file ID.")
                return {"fileId": file_id, "fileSize": len(content), "sha256": digest}
            if "completed" in state and state.get("completed") is not False:
                raise GatewayError("Upload resume completion flag is invalid.")

        idempotency_key = state.get("idempotencyKey")
        if idempotency_key is not None:
            if not isinstance(idempotency_key, str) or len(idempotency_key) != 32 or any(
                ch not in "0123456789abcdef" for ch in idempotency_key
            ):
                raise GatewayError("Upload resume idempotency key is invalid.")

        # A checkpoint with a key but no session is a start that may have
        # reached the Gateway even though its response was lost. Retry the
        # exact same operation key; never generate a replacement key here.
        session_id = state.get("sessionId")
        if not session_id:
            if not idempotency_key or state.get("startPending") is not True:
                raise GatewayError("Upload resume session ID is invalid.")
            if type(state.get("nextChunkIndex")) is not int or state["nextChunkIndex"] != 0:
                raise GatewayError("Upload resume position is invalid.")
            if state.get("finalizationStarted") is not False:
                raise GatewayError("Upload resume finalization flag is invalid.")
            started = request_start(idempotency_key)
            if "completedReceipt" in started:
                receipt = started["completedReceipt"]
                state["startPending"] = False
                state["completed"] = True
                state["fileId"] = receipt["fileId"]
                checkpoint_callback(dict(state))
                return receipt
            state.update(started)
            state["startPending"] = False
            checkpoint_callback(dict(state))
        else:
            if not isinstance(session_id, str) or not session_id:
                raise GatewayError("Upload resume session ID is invalid.")
            # Older checkpoints created before idempotent-start support remain
            # resumable once they already contain a valid session ID.
            chunk_size = state.get("chunkSize")
            total_chunks = state.get("totalChunks")
            next_index = state.get("nextChunkIndex")
            if type(chunk_size) is not int or chunk_size <= 0:
                raise GatewayError("Upload resume chunk size is invalid.")
            if type(total_chunks) is not int or total_chunks != expected_chunks_for(chunk_size):
                raise GatewayError("Upload resume chunk count is invalid.")
            if type(next_index) is not int or not 0 <= next_index <= total_chunks:
                raise GatewayError("Upload resume position is invalid.")
            if state.get("startPending") not in (None, False):
                raise GatewayError("Upload resume start flag is invalid.")
            if "finalizationStarted" in state and state.get("finalizationStarted") is not False:
                if state.get("finalizationStarted") is True:
                    raise GatewayError(
                        "UPLOAD_FINALIZATION_OUTCOME_UNKNOWN: inspect the Gateway before retrying finish."
                    )
                raise GatewayError("Upload resume finalization flag is invalid.")
            if state.get("finalizationStarted") is not False:
                raise GatewayError("Upload resume finalization flag is invalid.")

        chunk_size = state["chunkSize"]
        total_chunks = state["totalChunks"]
        next_index = state.get("nextChunkIndex")
        if type(next_index) is not int or not 0 <= next_index <= total_chunks:
            raise GatewayError("Upload resume position is invalid.")
        if state.get("finalizationStarted") is not False:
            raise GatewayError("Upload resume finalization flag is invalid.")
        if state.get("startPending") not in (None, False):
            raise GatewayError("Upload resume start flag is invalid.")

        for index in range(next_index, total_chunks):
            part = content[index * chunk_size:(index + 1) * chunk_size]
            self._post(
                "upload_chunk",
                sessionId=session_id,
                index=index,
                data=base64.b64encode(part).decode("ascii"),
            )
            state["nextChunkIndex"] = index + 1
            checkpoint_callback(dict(state))

        # Persist this barrier before calling finish. The Gateway's
        # idempotent finish implementation is separately verified before
        # enabling automatic replay after an ambiguous response.
        state["finalizationStarted"] = True
        checkpoint_callback(dict(state))
        finished = self._post("upload_finish", sessionId=session_id)
        if finished.get("sha256") != digest or finished.get("fileSize") != len(content):
            raise GatewayError("Uploaded file integrity verification failed.")
        state["completed"] = True
        state["fileId"] = finished.get("fileId")
        checkpoint_callback(dict(state))
        return finished

    def download_bytes(self, file_id: str) -> bytes:
        if not isinstance(file_id, str) or not file_id.strip():
            raise GatewayError("A valid Drive file ID is required.")

        info = self._post("download_info", fileId=file_id)
        size = info.get("fileSize")
        total_chunks = info.get("totalChunks")
        chunk_size = info.get("chunkSize", self.CHUNK_SIZE)
        expected_digest = info.get("sha256")

        if not isinstance(size, int) or size <= 0 or size > self.MAX_FILE_SIZE:
            raise GatewayError("Gateway download file size is invalid.")
        if not isinstance(total_chunks, int) or total_chunks <= 0:
            raise GatewayError("Gateway download chunk count is invalid.")
        if not isinstance(chunk_size, int) or chunk_size <= 0:
            raise GatewayError("Gateway download chunk size is invalid.")
        if not isinstance(expected_digest, str) or len(expected_digest) != 64:
            raise GatewayError("Gateway download checksum is invalid.")
        if total_chunks != (size + chunk_size - 1) // chunk_size:
            raise GatewayError("Gateway download chunk count is inconsistent.")

        content = bytearray()
        for index in range(total_chunks):
            chunk = self._post("download_chunk", fileId=file_id, index=index)
            encoded = chunk.get("data")
            if not isinstance(encoded, str):
                raise GatewayError(f"Gateway download chunk {index} is invalid.")
            try:
                part = base64.b64decode(encoded, validate=True)
            except (ValueError, base64.binascii.Error):
                raise GatewayError(f"Gateway download chunk {index} is not valid base64.") from None
            expected_length = min(chunk_size, size - index * chunk_size)
            if len(part) != expected_length:
                raise GatewayError(f"Gateway download chunk {index} has an invalid size.")
            content.extend(part)

        result = bytes(content)
        if len(result) != size:
            raise GatewayError("Downloaded file size verification failed.")
        if hashlib.sha256(result).hexdigest() != expected_digest:
            raise GatewayError("Downloaded file SHA-256 verification failed.")
        return result
