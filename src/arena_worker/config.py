"""Runtime configuration loading with fail-closed validation.

Secret values are never included in validation errors or representations.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from urllib.parse import urlparse


class ConfigurationError(ValueError):
    """Raised when required worker configuration is missing or unsafe."""


@dataclass(frozen=True)
class WorkerConfig:
    arena_url: str
    arena_secret: str = field(repr=False)

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> "WorkerConfig":
        env = os.environ if environ is None else environ
        url = env.get("ARENA_URL", "").strip()
        secret = env.get("ARENA_SECRET", "").strip()

        if not url:
            raise ConfigurationError("Required setting ARENA_URL is missing.")
        if not secret:
            raise ConfigurationError("Required setting ARENA_SECRET is missing.")

        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.netloc:
            raise ConfigurationError("ARENA_URL must be an absolute HTTPS URL.")
        if parsed.username or parsed.password:
            raise ConfigurationError("ARENA_URL must not contain embedded credentials.")
        if parsed.query or parsed.fragment:
            raise ConfigurationError("ARENA_URL must not contain a query string or fragment.")

        return cls(arena_url=url.rstrip("/"), arena_secret=secret)
