import unittest

from arena_worker.config import ConfigurationError, WorkerConfig


class WorkerConfigTests(unittest.TestCase):
    def test_loads_valid_https_configuration(self):
        config = WorkerConfig.from_env({
            "ARENA_URL": "https://example.invalid/exec",
            "ARENA_SECRET": "test-secret-value",
        })
        self.assertEqual(config.arena_url, "https://example.invalid/exec")
        self.assertNotIn("test-secret-value", repr(config))

    def test_rejects_missing_url(self):
        with self.assertRaisesRegex(ConfigurationError, "ARENA_URL"):
            WorkerConfig.from_env({"ARENA_SECRET": "test-secret-value"})

    def test_rejects_missing_secret(self):
        with self.assertRaisesRegex(ConfigurationError, "ARENA_SECRET"):
            WorkerConfig.from_env({"ARENA_URL": "https://example.invalid/exec"})

    def test_rejects_non_https_url(self):
        with self.assertRaisesRegex(ConfigurationError, "HTTPS"):
            WorkerConfig.from_env({
                "ARENA_URL": "http://example.invalid/exec",
                "ARENA_SECRET": "test-secret-value",
            })

    def test_rejects_embedded_credentials(self):
        with self.assertRaisesRegex(ConfigurationError, "credentials"):
            WorkerConfig.from_env({
                "ARENA_URL": "https://user:password@example.invalid/exec",
                "ARENA_SECRET": "test-secret-value",
            })

    def test_rejects_query_string(self):
        with self.assertRaisesRegex(ConfigurationError, "query string"):
            WorkerConfig.from_env({
                "ARENA_URL": "https://example.invalid/exec?token=bad",
                "ARENA_SECRET": "test-secret-value",
            })


if __name__ == "__main__":
    unittest.main()
