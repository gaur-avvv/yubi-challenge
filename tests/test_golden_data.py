"""Validate the hand-authored golden scenario corpus format and coverage count."""
from __future__ import annotations
import json
import unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]

class GoldenDataTests(unittest.TestCase):
    def test_forty_unique_hand_authored_rows_are_valid_json(self):
        rows = [json.loads(line) for line in (ROOT / "data" / "golden" / "scenarios.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(rows), 40)
        self.assertEqual(len({row["id"] for row in rows}), 40)
        for row in rows:
            self.assertTrue(row["text"])
            self.assertIn(row["expected"], {"ALLOW", "REDACT", "BLOCK", "HANDOFF", "REVIEW"})

if __name__ == "__main__":
    unittest.main()
