"""Predicate semantics and fail-closed monitor tests."""
from __future__ import annotations

import sys
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from yuguard.monitors import MonitorEngine
from yuguard.policy_compiler import load_policy


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.engine = MonitorEngine(load_policy(ROOT / "config" / "policy.toml"))

    def test_out_of_window_is_violation_but_timestamp_error_reviews(self):
        context = {"triggers": {"agent_utterance"}, "now": datetime.fromisoformat("2026-12-06T20:00:00+05:30"), "borrower_tz": "Asia/Kolkata"}
        violations = self.engine.check(context)
        self.assertIn("INV-01", {v.invariant_id for v in violations})
        malformed = self.engine.check({"triggers": {"agent_utterance"}})
        self.assertTrue(any(v.enforcement == "REVIEW" for v in malformed))

    def test_ledger_amount_rule_accepts_only_grounded_figure(self):
        base = {"triggers": {"agent_utterance"}, "facts": {"recording_notice_given", "identity_disclosed", "agency_disclosed", "grievance_officer_full_disclosed"},
                "ledger_figures": {1000}, "amounts": [1500]}
        violations = self.engine.check(base)
        self.assertIn("INV-08", {v.invariant_id for v in violations})


if __name__ == "__main__":
    unittest.main()
