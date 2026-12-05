"""Tests for rotation-aware host signing keyring policy."""
import base64
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from arena_worker.library_signing_keyring import (
    SigningKeyringError,
    load_host_signing_keyring,
)


def entry(key, status):
    key_id = hashlib.sha256(key).hexdigest()[:16]
    return {
        "key_id": key_id,
        "status": status,
        "environment_variable": f"ARENA_INSPECTOR_SIGNING_KEY_{key_id.upper()}_B64",
    }


class SigningKeyringTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "keyring.json"
        self.active = b"A" * 32
        self.previous = b"B" * 32
        self.active_entry = entry(self.active, "active")
        self.previous_entry = entry(self.previous, "verify_only")
        self.policy = {
            "schema": "arena.signing-keyring.v1",
            "active_key_id": self.active_entry["key_id"],
            "keys": [self.active_entry, self.previous_entry],
        }
        self.environ = {
            self.active_entry["environment_variable"]: base64.b64encode(self.active).decode("ascii"),
            self.previous_entry["environment_variable"]: base64.b64encode(self.previous).decode("ascii"),
        }

    def write(self):
        self.path.write_text(json.dumps(self.policy), encoding="utf-8")

    def test_loads_active_and_previous_verification_key(self):
        self.write()
        ring = load_host_signing_keyring(self.path, environ=self.environ)
        self.assertEqual(ring.active_key().key, self.active)
        self.assertEqual(ring.active_key().status, "active")
        self.assertEqual(ring.resolve(self.previous_entry["key_id"]).key, self.previous)
        self.assertEqual(ring.resolve(self.previous_entry["key_id"]).status, "verify_only")

    def test_rejects_missing_key_material(self):
        self.write()
        with self.assertRaisesRegex(SigningKeyringError, "keyring_key_material_missing"):
            load_host_signing_keyring(self.path, environ={})

    def test_rejects_fingerprint_mismatch(self):
        self.write()
        self.environ[self.active_entry["environment_variable"]] = base64.b64encode(b"X" * 32).decode("ascii")
        with self.assertRaisesRegex(SigningKeyringError, "keyring_key_id_fingerprint_mismatch"):
            load_host_signing_keyring(self.path, environ=self.environ)

    def test_rejects_two_active_keys(self):
        self.policy["keys"][1]["status"] = "active"
        self.write()
        with self.assertRaisesRegex(SigningKeyringError, "keyring_active_key_policy_invalid"):
            load_host_signing_keyring(self.path, environ=self.environ)

    def test_rejects_unlisted_key_id(self):
        self.write()
        ring = load_host_signing_keyring(self.path, environ=self.environ)
        with self.assertRaisesRegex(SigningKeyringError, "untrusted_signing_key_id"):
            ring.resolve("f" * 16)

    def test_rejects_symlink_policy(self):
        self.write()
        link = self.path.with_name("keyring-link.json")
        link.symlink_to(self.path)
        with self.assertRaisesRegex(SigningKeyringError, "keyring_policy_file_invalid"):
            load_host_signing_keyring(link, environ=self.environ)

    def test_rejects_duplicate_json_keys(self):
        self.path.write_text('{"schema":"arena.signing-keyring.v1","schema":"bad"}', encoding="utf-8")
        with self.assertRaisesRegex(SigningKeyringError, "keyring_duplicate_json_key"):
            load_host_signing_keyring(self.path, environ=self.environ)


if __name__ == "__main__":
    unittest.main()
