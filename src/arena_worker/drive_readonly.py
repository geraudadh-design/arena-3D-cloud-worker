"""Read-only Google Drive v3 downloader for explicitly authorized TEST jobs.

The caller must supply an OAuth access token minted with the
https://www.googleapis.com/auth/drive.readonly scope. This module never lists,
uploads, updates, trashes, or deletes Drive objects.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


API_ROOT = "https://www.googleapis.com/drive/v3/files"
_FILE_ID = re.compile(r"^[A-Za-z0-9_-]{5,256}$")
_CHUNK_SIZE = 1024 * 1024


class DriveReadError(RuntimeError):
    """Base class for safe Drive read failures."""


class DriveConfigurationError(DriveReadError):
    """Raised when TEST mode or credentials are not explicitly configured."""


class DriveObjectError(DriveReadError):
    """Raised when Drive metadata or file identity is invalid."""


class DriveTransferError(DriveReadError):
    """Raised when a download fails, is truncated, or exceeds its limit."""


@dataclass(frozen=True)
class DriveDownloadReceipt:
    file_id: str
    name: str
    mime_type: str
    size_bytes: int
    sha256: str
    destination: str


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Permit HTTPS redirects but never forward the bearer token to another host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlsplit(newurl)
        if parsed.scheme != "https" or not parsed.hostname:
            raise DriveTransferError("Drive returned a non-HTTPS download redirect.")
        redirected = urllib.request.Request(
            newurl,
            headers={"User-Agent": "ARENA-Drive-ReadOnly/1.0"},
            method="GET",
        )
        return redirected


class GoogleDriveReadOnly:
    """Download one known Drive file ID to a new local TEST file."""

    def __init__(
        self,
        *,
        environment: str,
        access_token: str | None = None,
        token_provider=None,
        max_size_bytes: int = 2 * 1024 * 1024 * 1024,
        opener: Callable | None = None,
    ) -> None:
        if environment != "test":
            raise DriveConfigurationError("GoogleDriveReadOnly is enabled only for explicit TEST jobs.")
        if token_provider is not None and access_token is not None:
            raise DriveConfigurationError("Choose either a token provider or a static access token, not both.")
        token = access_token if access_token is not None else os.environ.get(
            "ARENA_GOOGLE_DRIVE_ACCESS_TOKEN"
        )
        if token_provider is None and (
            not isinstance(token, str) or not token.strip()
            or any(ch.isspace() for ch in token.strip())
        ):
            raise DriveConfigurationError("A Google OAuth access token or refresh-token provider is required.")
        if token_provider is not None and not callable(getattr(token_provider, "get_access_token", None)):
            raise DriveConfigurationError("token_provider must expose get_access_token().")
        self._token_provider = token_provider
        if not isinstance(max_size_bytes, int) or isinstance(max_size_bytes, bool) or max_size_bytes < 1:
            raise DriveConfigurationError("max_size_bytes must be a positive integer.")
        self._token = token.strip() if isinstance(token, str) else None
        self.max_size_bytes = max_size_bytes
        self._opener = opener or urllib.request.build_opener(_SafeRedirectHandler()).open

    def _request(self, url: str):
        token = self._token_provider.get_access_token() if self._token_provider else self._token
        if not isinstance(token, str) or not token or any(ch.isspace() for ch in token):
            raise DriveConfigurationError("OAuth provider returned an invalid access token.")
        request = urllib.request.Request(
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json, application/octet-stream",
                "User-Agent": "ARENA-Drive-ReadOnly/1.0",
            },
            method="GET",
        )
        try:
            response = self._opener(request, timeout=60)
            final_url = urllib.parse.urlsplit(response.geturl())
            if final_url.scheme != "https":
                response.close()
                raise DriveTransferError("Drive response did not use HTTPS.")
            return response
        except DriveReadError:
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            # Do not include exception text: it can contain sensitive request details.
            raise DriveTransferError("Google Drive request failed.") from exc

    def get_metadata(self, file_id: str) -> dict:
        if not isinstance(file_id, str) or not _FILE_ID.fullmatch(file_id):
            raise DriveObjectError("A valid, explicit Google Drive file ID is required.")
        query = urllib.parse.urlencode({"fields": "id,name,mimeType,size,md5Checksum,trashed"})
        url = f"{API_ROOT}/{urllib.parse.quote(file_id, safe='')}?{query}"
        with self._request(url) as response:
            try:
                metadata = json.loads(response.read(256 * 1024 + 1))
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise DriveObjectError("Google Drive returned invalid file metadata.") from exc
        if not isinstance(metadata, dict) or metadata.get("id") != file_id:
            raise DriveObjectError("Google Drive metadata identity did not match the requested file.")
        if metadata.get("trashed") is True:
            raise DriveObjectError("Trashed Drive files cannot be downloaded.")
        name = metadata.get("name")
        size = metadata.get("size")
        if not isinstance(name, str) or not name or len(name) > 1024:
            raise DriveObjectError("Google Drive file name is missing or invalid.")
        try:
            size_bytes = int(size)
        except (TypeError, ValueError) as exc:
            raise DriveObjectError("Google Drive did not provide a valid file size.") from exc
        if size_bytes < 1:
            raise DriveObjectError("Empty Drive files are not accepted.")
        if size_bytes > self.max_size_bytes:
            raise DriveTransferError("Drive file exceeds the configured download size limit.")
        return {
            "id": file_id,
            "name": name,
            "mime_type": metadata.get("mimeType") or "application/octet-stream",
            "size_bytes": size_bytes,
        }

    def download_to_path(self, file_id: str, destination: str | Path) -> DriveDownloadReceipt:
        """Stream one Drive file to a new file; never overwrite an existing path."""
        metadata = self.get_metadata(file_id)
        target = Path(destination).absolute()
        try:
            parent_info = target.parent.lstat()
            if stat.S_ISLNK(parent_info.st_mode) or not stat.S_ISDIR(parent_info.st_mode):
                raise DriveConfigurationError("Download destination parent must be a real directory.")
            if target.exists() or target.is_symlink():
                raise DriveConfigurationError("Download destination already exists.")
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(target, flags, 0o600)
        except DriveReadError:
            raise
        except OSError as exc:
            raise DriveConfigurationError("Download destination could not be created safely.") from exc

        digest = hashlib.sha256()
        received = 0
        media_url = f"{API_ROOT}/{urllib.parse.quote(file_id, safe='')}?alt=media"
        try:
            with os.fdopen(fd, "wb") as output, self._request(media_url) as response:
                declared = response.headers.get("Content-Length")
                if declared is not None:
                    try:
                        if int(declared) != metadata["size_bytes"]:
                            raise DriveTransferError("Drive download length disagrees with file metadata.")
                    except ValueError as exc:
                        raise DriveTransferError("Drive returned an invalid content length.") from exc
                while True:
                    chunk = response.read(_CHUNK_SIZE)
                    if not chunk:
                        break
                    received += len(chunk)
                    if received > self.max_size_bytes or received > metadata["size_bytes"]:
                        raise DriveTransferError("Drive download exceeded its verified size limit.")
                    digest.update(chunk)
                    output.write(chunk)
                output.flush()
                os.fsync(output.fileno())
            if received != metadata["size_bytes"]:
                raise DriveTransferError("Drive download was truncated or changed during transfer.")
        except Exception:
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
            raise

        return DriveDownloadReceipt(
            file_id=file_id,
            name=metadata["name"],
            mime_type=metadata["mime_type"],
            size_bytes=received,
            sha256=digest.hexdigest(),
            destination=str(target),
        )
