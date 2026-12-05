"""Structural smoke tests for the ARENA library CORE schema and example."""

import json
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "schemas" / "library-entry-v1.schema.json"
EXAMPLE_PATH = ROOT / "examples" / "library-entry-example.json"


class LibraryCoreSchemaTests(unittest.TestCase):
    def test_schema_is_valid_json_and_declares_contract(self):
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(schema["properties"]["schema_version"]["const"], "1.0.0")
        self.assertIn("id", schema["required"])
        self.assertFalse(schema["additionalProperties"])

    def test_example_is_valid_json_and_has_required_core_fields(self):
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        entry = json.loads(EXAMPLE_PATH.read_text(encoding="utf-8"))
        for field in schema["required"]:
            self.assertIn(field, entry, f"Missing required field: {field}")
        self.assertRegex(entry["id"], r"^(AST|MAT|RIG|SCN|TPL|PRE|AUD|IMG|VID)-[0-9]{6}$")
        self.assertRegex(entry["asset"]["sha256"], r"^[a-f0-9]{64}$")
        self.assertEqual(entry["status"], "draft")
        self.assertEqual(entry["storage"]["locator"], "PRIVATE_LOCATOR_PLACEHOLDER")

    def test_example_does_not_contain_real_storage_identifiers(self):
        entry_text = EXAMPLE_PATH.read_text(encoding="utf-8")
        self.assertNotRegex(entry_text, r"1[A-Za-z0-9_-]{20,}")
        self.assertNotIn("script.google.com", entry_text)
        self.assertNotIn("ARENA_GATEWAY_TOKEN", entry_text)


if __name__ == "__main__":
    unittest.main()
