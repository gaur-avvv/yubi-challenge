"""Policy compilation and provenance regression tests."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from yuguard.policy_compiler import PolicyCompileError, compile_policy_data, load_policy


class PolicyTests(unittest.TestCase):
    def test_policy_compiles_with_15_unique_rules(self):
        policy = load_policy(ROOT / "config" / "policy.toml")
        self.assertEqual(len(policy.rules), 15)
        self.assertEqual(len({rule.id for rule in policy.rules}), 15)
        self.assertEqual(len(policy.policy_hash), 64)

    def test_rbi_citations_exist_in_source_extract(self):
        policy = load_policy(ROOT / "config" / "policy.toml")
        source = (ROOT / "docs" / "rbi_source_extract.md").read_text(encoding="utf-8")
        for rule in policy.rules:
            if rule.provenance == "rbi_sourced":
                self.assertTrue(rule.source_url.startswith("https://"), rule.id)
                for citation in (part.strip() for part in rule.source_paragraph.split(",")):
                    if "(" in citation:
                        section, subparagraph = citation.split("(", 1)
                        subparagraph = subparagraph.rstrip(")")
                        self.assertIn(f"## {section} ", source, rule.id)
                        self.assertRegex(source, rf"(?m)^> \({subparagraph}\)")
                    else:
                        self.assertRegex(source, rf"(?m)^## {citation} ")

    def test_invalid_provenance_fails_closed(self):
        with self.assertRaises(PolicyCompileError):
            compile_policy_data({"policy_version": "1", "policy_name": "x", "detectors": {},
                                 "rules": [{"id": "INV-01", "name": "x", "trigger": "x",
                                            "predicate": {"kind": "always_false", "scope": "x"},
                                            "enforcement": "BLOCK", "severity": "HARD",
                                            "provenance": "rbi_sourced"}]})


if __name__ == "__main__":
    unittest.main()
