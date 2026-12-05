"""Rotation-aware host signing keyring for durable ARENA trust policy.

The JSON policy stores identifiers and environment-variable names only. Key
material remains in the trusted host environment and is never written to disk.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

from .library_signing_key import SIGNING_KEY_BYTES, SigningKeyConfigurationError

KEYRING_SCHEMA = "arena.signing-keyring.v1"
MAX_KEYRING_BYTES = 64 * 1024
_KEY_ID = re.compile(r"[a-f0-9]{16}")
_ENV_NAME = re.compile(r"ARENA_INSPECTOR_SIGNING_KEY_[A-F0-9]{16}_B64")


class SigningKeyringError(ValueError):
    """Raised when the trusted keyring policy or its key material is invalid."""


@dataclass(frozen=True)
class TrustedSigningKey:
    key_id: str
    status: str
    key: bytes = field(repr=False)


@dataclass(frozen=True)
class SigningKeyring:
    active_key_id: str
    keys: tuple[TrustedSigningKey, ...]

    def active_key(self) -> TrustedSigningKey:
        for item in self.keys:
            if item.key_id == self.active_key_id and item.status == "active":
                return item
        raise SigningKeyringError("active_signing_key_unavailable")

    def resolve(self, key_id: str) -> TrustedSigningKey:
        for item in self.keys:
            if item.key_id == key_id:
                return item
        raise SigningKeyringError("untrusted_signing_key_id")


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise SigningKeyringError("keyring_duplicate_json_key")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise SigningKeyringError("keyring_json_constant_invalid")


def load_host_signing_keyring(
    policy_path: str | Path,
    *,
    environ: Mapping[str, str] | None = None,
) -> SigningKeyring:
    """Load a non-secret key policy and resolve all keys from host env vars.

    The policy file is not a secret store. Protect it against unauthorized
    modification; provision the referenced values through the host's secret
    management mechanism. All listed keys must be present to avoid silently
    losing the ability to verify historical attestations.
    """
    path = Path(policy_path)
    if path.is_symlink() or not path.is_file():
        raise SigningKeyringError("keyring_policy_file_invalid")
    raw = path.read_bytes()
    if len(raw) > MAX_KEYRING_BYTES:
        raise SigningKeyringError("keyring_policy_size_limit_exceeded")
    try:
        policy = json.loads(
            raw.decode("utf-8", errors="strict"),
            object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise SigningKeyringError("keyring_policy_json_invalid") from exc

    if not isinstance(policy, dict) or set(policy) != {"schema", "active_key_id", "keys"}:
        raise SigningKeyringError("keyring_policy_fields_invalid")
    if policy["schema"] != KEYRING_SCHEMA:
        raise SigningKeyringError("keyring_policy_schema_invalid")
    active_id = policy["active_key_id"]
    entries = policy["keys"]
    if not isinstance(active_id, str) or _KEY_ID.fullmatch(active_id) is None:
        raise SigningKeyringError("active_key_id_invalid")
    if not isinstance(entries, list) or not entries:
        raise SigningKeyringError("keyring_keys_invalid")

    source = __import__("os").environ if environ is None else environ
    loaded: list[TrustedSigningKey] = []
    seen: set[str] = set()
    active_count = 0
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"key_id", "status", "environment_variable"}:
            raise SigningKeyringError("keyring_entry_fields_invalid")
        key_id = entry["key_id"]
        status = entry["status"]
        env_name = entry["environment_variable"]
        if not isinstance(key_id, str) or _KEY_ID.fullmatch(key_id) is None or key_id in seen:
            raise SigningKeyringError("keyring_key_id_invalid_or_duplicate")
        if status not in {"active", "verify_only"}:
            raise SigningKeyringError("keyring_key_status_invalid")
        if not isinstance(env_name, str) or _ENV_NAME.fullmatch(env_name) is None:
            raise SigningKeyringError("keyring_environment_variable_invalid")
        if env_name != "ARENA_INSPECTOR_SIGNING_KEY_" + key_id.upper() + "_B64":
            raise SigningKeyringError("keyring_environment_variable_mismatch")
        encoded = source.get(env_name)
        if not isinstance(encoded, str) or not encoded:
            raise SigningKeyringError("keyring_key_material_missing")
        try:
            key = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise SigningKeyringError("keyring_key_material_encoding_invalid") from exc
        if len(key) != SIGNING_KEY_BYTES:
            raise SigningKeyringError("keyring_key_material_length_invalid")
        actual_id = hashlib.sha256(key).hexdigest()[:16]
        if actual_id != key_id:
            raise SigningKeyringError("keyring_key_id_fingerprint_mismatch")
        if status == "active":
            active_count += 1
        seen.add(key_id)
        loaded.append(TrustedSigningKey(key_id=key_id, status=status, key=key))

    if active_count != 1 or active_id not in seen:
        raise SigningKeyringError("keyring_active_key_policy_invalid")
    active = next(item for item in loaded if item.key_id == active_id)
    if active.status != "active":
        raise SigningKeyringError("active_key_status_mismatch")
    return SigningKeyring(active_key_id=active_id, keys=tuple(loaded))
