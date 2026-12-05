"""Host-only signing-key loader for persistent ARENA workers.

The key is supplied by the operator through the process environment. This
module never generates, stores, prints, or forwards a key to the container.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import os
from dataclasses import dataclass, field
from typing import Mapping


SIGNING_KEY_ENVIRONMENT_VARIABLE = "ARENA_INSPECTOR_SIGNING_KEY_B64"
SIGNING_KEY_BYTES = 32


class SigningKeyConfigurationError(ValueError):
    """Raised when a trusted host signing key is missing or invalid."""


@dataclass(frozen=True)
class SigningKeyMaterial:
    key: bytes = field(repr=False)
    fingerprint: str

    def as_dict(self) -> dict[str, str | int]:
        """Return safe key metadata; never return key bytes or encoded material."""
        return {
            "fingerprint": self.fingerprint,
            "key_length_bytes": SIGNING_KEY_BYTES,
        }


def load_host_signing_key(
    environ: Mapping[str, str] | None = None,
) -> SigningKeyMaterial:
    """Load exactly 32 bytes from the trusted host environment.

    No fallback or ephemeral key is generated when the variable is absent.
    Call this only in the host-side worker process, never inside the inspector
    container.
    """
    source = os.environ if environ is None else environ
    encoded = source.get(SIGNING_KEY_ENVIRONMENT_VARIABLE)
    if not isinstance(encoded, str) or not encoded:
        raise SigningKeyConfigurationError("Trusted host signing key is not configured.")

    try:
        key = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise SigningKeyConfigurationError("Trusted host signing key encoding is invalid.") from None

    if len(key) != SIGNING_KEY_BYTES:
        raise SigningKeyConfigurationError("Trusted host signing key must decode to exactly 32 bytes.")

    fingerprint = hashlib.sha256(key).hexdigest()[:16]
    return SigningKeyMaterial(key=key, fingerprint=fingerprint)
