"""Authenticated client for the ARENA Drive Gateway V1.2.3 transfer API.

The Gateway credentials are separate from the Command Center credentials.
No endpoint or secret is stored in this public repository.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import uuid
from dataclasses import dataclass, field
from typing import BinaryIO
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

    def upload_bytes(
        self,
        file_name: str,
        content: bytes,
        mime_type: str = "application/octet-stream",
        *,
        idempotency_key: str | None = None,
    ) -> dict:
        """Upload bytes using a stable key that callers can persist across retries.

        If omitted, a key is generated for this invocation. Callers that need
        recovery after a process restart must supply and retain their own key.
        """
        if not isinstance(content, bytes) or not content:
            raise GatewayError("Upload content must be non-empty bytes.")
        if len(content) > self.MAX_FILE_SIZE:
            raise GatewayError("Upload exceeds the Gateway 5 MiB limit.")
        if not file_name or "/" in file_name or "\\" in file_name:
            raise GatewayError("Upload filename is invalid.")
        if not isinstance(mime_type, str) or not mime_type.strip():
            raise GatewayError("Upload MIME type is invalid.")

        key = idempotency_key or uuid.uuid4().hex
        if not isinstance(key, str) or not re.fullmatch(r"[a-f0-9]{32}", key):
            raise GatewayError("Upload idempotency key must be 32 lowercase hexadecimal characters.")

        digest = hashlib.sha256(content).hexdigest()
        started = self._post(
            "upload_start",
            fileName=file_name,
            fileSize=len(content),
            sha256=digest,
            mimeType=mime_type,
            idempotencyKey=key,
        )

        # V1.2.3 returns a completed receipt (without sessionId) when the
        # same key is replayed after a successful upload.
        if started.get("status") == "UPLOAD_COMPLETED":
            if (
                started.get("sha256") != digest
                or started.get("fileSize") != len(content)
                or started.get("fileName") != file_name
            ):
                raise GatewayError("Gateway idempotent upload receipt does not match the requested content.")
            return started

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
        if (
            finished.get("sha256") != digest
            or finished.get("fileSize") != len(content)
            or finished.get("fileName") != file_name
        ):
            raise GatewayError("Uploaded file integrity verification failed.")
        return finished

    def download_to(self, file_id: str, destination: BinaryIO) -> dict:
        """Stream verified chunks into a caller-owned private staging file.

        Bytes are written before the final digest is known. The caller MUST
        discard the destination on any exception and must not expose it to
        validators until this method returns successfully.
        """
        if not isinstance(file_id, str) or not file_id.strip():
            raise GatewayError("A valid Drive file ID is required.")
        if not callable(getattr(destination, "write", None)):
            raise GatewayError("Download destination must be a writable binary stream.")

        info = self._post("download_info", fileId=file_id)
        size = info.get("fileSize")
        total_chunks = info.get("totalChunks")
        chunk_size = info.get("chunkSize", self.CHUNK_SIZE)
        expected_digest = info.get("sha256")

        if not isinstance(size, int) or isinstance(size, bool) or size <= 0 or size > self.MAX_FILE_SIZE:
            raise GatewayError("Gateway download file size is invalid.")
        if not isinstance(total_chunks, int) or isinstance(total_chunks, bool) or total_chunks <= 0:
            raise GatewayError("Gateway download chunk count is invalid.")
        if not isinstance(chunk_size, int) or isinstance(chunk_size, bool) or chunk_size <= 0:
            raise GatewayError("Gateway download chunk size is invalid.")
        if not isinstance(expected_digest, str) or not re.fullmatch(r"[a-f0-9]{64}", expected_digest):
            raise GatewayError("Gateway download checksum is invalid.")
        if total_chunks != (size + chunk_size - 1) // chunk_size:
            raise GatewayError("Gateway download chunk count is inconsistent.")

        digest = hashlib.sha256()
        written = 0
        for index in range(total_chunks):
            chunk = self._post("download_chunk", fileId=file_id, index=index)
            if chunk.get("index") != index:
                raise GatewayError(f"Gateway download chunk {index} has an invalid index.")
            if chunk.get("fileId") != file_id:
                raise GatewayError(f"Gateway download chunk {index} has an invalid file identity.")
            encoded = chunk.get("data")
            if not isinstance(encoded, str):
                raise GatewayError(f"Gateway download chunk {index} is invalid.")
            try:
                part = base64.b64decode(encoded, validate=True)
            except (ValueError, base64.binascii.Error):
                raise GatewayError(f"Gateway download chunk {index} is not valid base64.") from None

            expected_length = min(chunk_size, size - written)
            if len(part) != expected_length:
                raise GatewayError(f"Gateway download chunk {index} has an invalid size.")
            if written + len(part) > size:
                raise GatewayError("Gateway download exceeds its declared file size.")

            try:
                result = destination.write(part)
            except (OSError, ValueError):
                raise GatewayError("Could not write the private download staging file.") from None
            if result is not None and result != len(part):
                raise GatewayError("Download staging file accepted an incomplete write.")

            digest.update(part)
            written += len(part)

        if written != size:
            raise GatewayError("Downloaded file size verification failed.")
        if digest.hexdigest() != expected_digest:
            raise GatewayError("Downloaded file SHA-256 verification failed.")

        flush = getattr(destination, "flush", None)
        if callable(flush):
            flush()

        return {
            "fileId": file_id,
            "fileSize": written,
            "sha256": expected_digest,
            "mimeType": info.get("mimeType"),
            "fileName": info.get("fileName"),
        }

    def download_bytes(self, file_id: str) -> bytes:
        """Compatibility helper; storage adapters should use download_to()."""
        destination = io.BytesIO()
        self.download_to(file_id, destination)
        return destination.getvalue()
