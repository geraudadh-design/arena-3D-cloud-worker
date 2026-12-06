"""Structural smoke tests for the ARENA library CORE schema and example."""

import json
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "schemas" / "library-entry-v1.schema.json"
EXAMPLE_PATH = ROOT / "examples" / "library-entry-example.json"

DOMAIN_PREFIXES = {
    "asset": "AST",
    "material": "MAT",
    "rig": "RIG",
    "scene": "SCN",
    "template": "TPL",
    "preset": "PRE",
    "audio": "AUD",
    "image": "IMG",
    "video": "VID",
}


class LibraryCoreSchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        cls.entry = json.loads(EXAMPLE_PATH.read_text(encoding="utf-8"))

    def test_schema_is_valid_json_and_declares_contract(self):
        self.assertEqual(
            self.schema["$schema"],
            "https://json-schema.org/draft/2020-12/schema",
        )
        self.assertEqual(self.schema["properties"]["schema_version"]["const"], "1.0.0")
        self.assertIn("id", self.schema["required"])
        self.assertFalse(self.schema["additionalProperties"])

    def test_example_has_required_core_fields(self):
        for field in self.schema["required"]:
            self.assertIn(field, self.entry, f"Missing required field: {field}")
        self.assertEqual(self.entry["status"], "draft")
        self.assertEqual(self.entry["storage"]["locator"], "PRIVATE_LOCATOR_PLACEHOLDER")

    def test_domain_prefix_and_version_conventions(self):
        entry = self.entry
        expected_prefix = DOMAIN_PREFIXES[entry["domain"]]
        self.assertRegex(entry["id"], rf"^{expected_prefix}-[0-9]{{6}}$")
        version_pattern = self.schema["properties"]["version"]["pattern"]
        self.assertRegex(entry["version"], version_pattern)
        self.assertNotRegex("1x0x0", version_pattern)

    def test_integrity_metadata_shape(self):
        asset = self.entry["asset"]
        self.assertGreater(asset["size_bytes"], 0)
        self.assertRegex(asset["sha256"], r"^[a-f0-9]{64}$")

    def test_example_does_not_contain_real_storage_identifiers(self):
        entry_text = EXAMPLE_PATH.read_text(encoding="utf-8")
        self.assertNotRegex(entry_text, r"1[A-Za-z0-9_-]{20,}")
        self.assertNotIn("script.google.com", entry_text)
        self.assertNotIn("ARENA_GATEWAY_TOKEN", entry_text)


if __name__ == "__main__":
    unittest.main()
