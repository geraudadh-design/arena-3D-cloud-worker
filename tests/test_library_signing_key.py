"""Tests for host-only signing key loading."""
import base64
import unittest

from arena_worker.library_signing_key import (
    SIGNING_KEY_ENVIRONMENT_VARIABLE,
    SigningKeyConfigurationError,
    load_host_signing_key,
)


class HostSigningKeyTests(unittest.TestCase):
    def test_loads_exact_32_byte_key(self):
        key = b"ARENA_HOST_SIGNING_KEY_MATERIAL_32"
        result = load_host_signing_key({
            SIGNING_KEY_ENVIRONMENT_VARIABLE: base64.b64encode(key).decode("ascii")
        })
        self.assertEqual(result.key, key)
        self.assertEqual(len(result.fingerprint), 16)
        self.assertEqual(result.as_dict()["key_length_bytes"], 32)

    def test_rejects_missing_key_without_fallback(self):
        with self.assertRaises(SigningKeyConfigurationError):
            load_host_signing_key({})

    def test_rejects_empty_key(self):
        with self.assertRaises(SigningKeyConfigurationError):
            load_host_signing_key({SIGNING_KEY_ENVIRONMENT_VARIABLE: ""})

    def test_rejects_invalid_base64(self):
        with self.assertRaises(SigningKeyConfigurationError):
            load_host_signing_key({SIGNING_KEY_ENVIRONMENT_VARIABLE: "not-base64!"})

    def test_rejects_short_key(self):
        encoded = base64.b64encode(b"x" * 31).decode("ascii")
        with self.assertRaises(SigningKeyConfigurationError):
            load_host_signing_key({SIGNING_KEY_ENVIRONMENT_VARIABLE: encoded})

    def test_rejects_long_key(self):
        encoded = base64.b64encode(b"x" * 33).decode("ascii")
        with self.assertRaises(SigningKeyConfigurationError):
            load_host_signing_key({SIGNING_KEY_ENVIRONMENT_VARIABLE: encoded})

    def test_key_is_hidden_from_repr_and_safe_metadata(self):
        key = b"DO_NOT_PRINT_THIS_SIGNING_KEY_32!!"
        result = load_host_signing_key({
            SIGNING_KEY_ENVIRONMENT_VARIABLE: base64.b64encode(key).decode("ascii")
        })
        self.assertNotIn(key.decode("ascii"), repr(result))
        self.assertNotIn(base64.b64encode(key).decode("ascii"), str(result.as_dict()))
        self.assertNotIn("key", result.as_dict())


if __name__ == "__main__":
    unittest.main()
