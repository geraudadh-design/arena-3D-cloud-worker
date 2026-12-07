"""In-memory OAuth 2.0 refresh-token provider for Google APIs.

Configure credentials as GitHub Actions secrets. The refresh token must have
been granted only the Google Drive readonly scope by the resource owner.
No credentials or access tokens are written to disk or logged.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request


TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
DRIVE_READONLY_SCOPE = "https://www.googleapis.com/auth/drive.readonly"


class OAuthConfigurationError(RuntimeError):
    """Missing or invalid OAuth configuration."""


class OAuthRefreshError(RuntimeError):
    """Google rejected or failed an OAuth token refresh."""


class GoogleOAuthRefreshTokenProvider:
    """Refresh short-lived Google access tokens and retain them in memory only."""

    def __init__(
        self,
        *,
        client_id: str | None = None,
        client_secret: str | None = None,
        refresh_token: str | None = None,
        opener=None,
        clock=None,
    ) -> None:
        self._client_id = client_id or os.environ.get("ARENA_GOOGLE_OAUTH_CLIENT_ID")
        self._client_secret = client_secret or os.environ.get("ARENA_GOOGLE_OAUTH_CLIENT_SECRET")
        self._refresh_token = refresh_token or os.environ.get("ARENA_GOOGLE_OAUTH_REFRESH_TOKEN")
        if not all(isinstance(value, str) and value.strip() for value in (
            self._client_id, self._client_secret, self._refresh_token
        )):
            raise OAuthConfigurationError("Google OAuth client ID, client secret, and refresh token are required.")
        self._opener = opener or urllib.request.urlopen
        self._clock = clock or time.monotonic
        self._access_token: str | None = None
        self._expires_at = 0.0

    def get_access_token(self) -> str:
        now = self._clock()
        if self._access_token and now < self._expires_at - 60:
            return self._access_token

        body = urllib.parse.urlencode({
            "client_id": self._client_id,
            "client_secret": self._client_secret,
            "refresh_token": self._refresh_token,
            "grant_type": "refresh_token",
        }).encode("ascii")
        request = urllib.request.Request(
            TOKEN_ENDPOINT,
            data=body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
                "User-Agent": "ARENA-Google-OAuth/1.0",
            },
            method="POST",
        )
        try:
            response = self._opener(request, timeout=30)
            with response:
                if urllib.parse.urlsplit(response.geturl()).scheme != "https":
                    raise OAuthRefreshError("Google OAuth response did not use HTTPS.")
                payload = json.loads(response.read(64 * 1024 + 1))
        except OAuthRefreshError:
            raise
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
            # Never expose response bodies, request data, or credential-bearing exceptions.
            raise OAuthRefreshError("Google OAuth token refresh failed.") from exc

        token = payload.get("access_token") if isinstance(payload, dict) else None
        token_type = payload.get("token_type", "Bearer") if isinstance(payload, dict) else None
        try:
            expires_in = int(payload.get("expires_in")) if isinstance(payload, dict) else 0
        except (TypeError, ValueError):
            expires_in = 0
        if (
            not isinstance(token, str)
            or not token
            or any(ch.isspace() for ch in token)
            or not isinstance(token_type, str)
            or token_type.lower() != "bearer"
            or expires_in < 120
            or expires_in > 86400
        ):
            raise OAuthRefreshError("Google OAuth returned an invalid access-token response.")

        self._access_token = token
        self._expires_at = self._clock() + expires_in
        return token
