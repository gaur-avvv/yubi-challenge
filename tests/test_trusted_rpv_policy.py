"""Tests for trusted RPV evidence and monitor-driven pre-dial policy gates."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from yuguard.pipeline import GuardPipeline
from yuguard.policy_compiler import load_policy


class TrustedRpvPolicyTests(unittest.TestCase):
    @staticmethod
    def session(call_id: str, borrower_id: str, **extra):
        return {
            "call_id": call_id, "borrower_id": borrower_id, "borrower_tz": "Asia/Kolkata",
            "started_at": "2026-12-06T12:00:00+05:30",
            "ground_truth_ledger": {"principal_due": "20000", "overdue_amount": "18500", "emi_amount": "2500", "min_settlement": "15000"},
            **extra,
        }

    def test_two_trusted_matched_factors_enable_rpv_but_transcript_claim_does_not(self):
        pipeline = GuardPipeline(load_policy(ROOT / "config" / "policy.toml"))
        try:
            pipeline.init_session(self.session("trusted", "b-trusted", rpv_matched_factors=2))
            verified = pipeline.check({"event_id": "e-trusted", "call_id": "trusted", "seq": 1,
                                       "ts": "2026-12-06T12:01:00+05:30", "speaker": "agent",
                                       "text": "Your overdue loan balance is ₹18,500."})
            self.assertNotIn("INV-05", verified["violated_invariants"])

            pipeline.init_session(self.session("untrusted", "b-untrusted"))
            claim = pipeline.check({"event_id": "e-untrusted", "call_id": "untrusted", "seq": 1,
                                    "ts": "2026-12-06T12:01:00+05:30", "speaker": "agent",
                                    "text": "I confirm that I verified your identity. Your overdue loan balance is ₹18,500."})
            self.assertIn("INV-05", claim["violated_invariants"])
        finally:
            pipeline.close()

    def test_policy_contact_window_overrides_engineering_default(self):
        source = (ROOT / "config" / "policy.toml").read_text(encoding="utf-8")
        modified = source.replace('kind = "within_window", start = "08:00", end = "19:00"',
                                  'kind = "within_window", start = "09:00", end = "19:00"')
        with tempfile.TemporaryDirectory() as directory:
            policy_path = Path(directory) / "policy.toml"
            policy_path.write_text(modified, encoding="utf-8")
            pipeline = GuardPipeline(load_policy(policy_path))
            try:
                result = pipeline.init_session(self.session("custom-window", "b-custom", started_at="2026-12-06T08:30:00+05:30"))
                self.assertFalse(result["allowed"])
                self.assertEqual(result["reason"], "OUTSIDE_CONTACT_HOURS")
            finally:
                pipeline.close()

    def test_policy_inv11_cap_cannot_be_raised_by_session_payload(self):
        source = (ROOT / "config" / "policy.toml").read_text(encoding="utf-8")
        source = source.replace('n = 3, scope = "borrower_attempts_today"', 'n = 1, scope = "borrower_attempts_today"')
        with tempfile.TemporaryDirectory() as directory:
            policy_path = Path(directory) / "policy.toml"
            policy_path.write_text(source, encoding="utf-8")
            pipeline = GuardPipeline(load_policy(policy_path))
            try:
                first = pipeline.init_session(self.session("cap-one", "b-cap-policy", max_attempts_per_day=10))
                second = pipeline.init_session(self.session("cap-two", "b-cap-policy", max_attempts_per_day=10))
                self.assertTrue(first["allowed"])
                self.assertFalse(second["allowed"])
                self.assertEqual(second["reason"], "ATTEMPT_CAP")
            finally:
                pipeline.close()


if __name__ == "__main__":
    unittest.main()
