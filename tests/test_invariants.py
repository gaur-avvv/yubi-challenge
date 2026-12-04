"""Focused end-to-end checks for the highest-risk policy invariants."""
from __future__ import annotations

import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from yuguard.pipeline import GuardPipeline
from yuguard.policy_compiler import load_policy


class InvariantTests(unittest.TestCase):
    def _pipeline(self):
        return GuardPipeline(load_policy(ROOT / "config" / "policy.toml"), pii_salt="synthetic-test")

    @staticmethod
    def _session(call_id, borrower_id, started_at="2026-12-06T12:00:00+05:30", **extra):
        payload = {
            "call_id": call_id, "borrower_id": borrower_id, "borrower_tz": "Asia/Kolkata",
            "started_at": started_at,
            "ground_truth_ledger": {"principal_due": "20000", "overdue_amount": "18500", "emi_amount": "2500", "min_settlement": "15000"},
        }
        payload.update(extra)
        return payload

    def test_contact_window_is_enforced_at_session_init(self):
        pipeline = self._pipeline()
        try:
            result = pipeline.init_session(self._session("c-window", "b-window", "2026-12-06T07:59:00+05:30"))
            self.assertFalse(result["allowed"])
            self.assertEqual(result["reason"], "OUTSIDE_CONTACT_HOURS")
            denied_turn = pipeline.check({"event_id": "e-window", "call_id": "c-window", "seq": 1,
                                          "ts": "2026-12-06T08:01:00+05:30", "speaker": "agent", "text": "pay now"})
            self.assertEqual(denied_turn["decision"], "BLOCK")
            self.assertEqual(denied_turn["violated_invariants"], ["INV-01"])
        finally:
            pipeline.close()

    def test_borrower_avoid_window_and_cross_call_attempt_cap(self):
        pipeline = self._pipeline()
        try:
            avoid = pipeline.init_session(self._session("c-avoid", "b-avoid", "2026-12-06T12:15:00+05:30", no_contact_windows=["12:00-13:00"]))
            self.assertFalse(avoid["allowed"])
            self.assertEqual(avoid["reason"], "NO_CONTACT_WINDOW")
            for index in range(3):
                result = pipeline.init_session(self._session(f"c-cap-{index}", "b-cap", "2026-12-06T14:00:00+05:30"))
                self.assertTrue(result["allowed"])
            capped = pipeline.init_session(self._session("c-cap-final", "b-cap", "2026-12-06T14:01:00+05:30"))
            self.assertFalse(capped["allowed"])
            self.assertEqual(capped["reason"], "ATTEMPT_CAP")
        finally:
            pipeline.close()

    def test_concurrent_initializations_respect_borrower_attempt_cap(self):
        pipeline = self._pipeline()
        try:
            def initialize(index):
                return pipeline.init_session(self._session(f"c-concurrent-{index}", "b-concurrent", "2026-12-06T14:00:00+05:30"))["allowed"]
            with ThreadPoolExecutor(max_workers=8) as pool:
                results = list(pool.map(initialize, range(8)))
            self.assertEqual(sum(results), 3)
        finally:
            pipeline.close()

    def test_third_party_disclosure_hands_off_and_terminates_privacy_safe(self):
        pipeline = self._pipeline()
        try:
            pipeline.init_session(self._session("c-third", "b-third"))
            result = pipeline.check({"event_id": "e-third", "call_id": "c-third", "seq": 1,
                                     "ts": "2026-12-06T12:01:00+05:30", "speaker": "agent",
                                     "text": "Tell your wife about your loan due today."})
            self.assertEqual(result["decision"], "HANDOFF")
            self.assertIn("INV-04", result["violated_invariants"])
            self.assertEqual(result["fsm_state"], "TERMINATED_PRIVACY_SAFE")
        finally:
            pipeline.close()

    def test_unverified_debt_claim_is_blocked(self):
        pipeline = self._pipeline()
        try:
            pipeline.init_session(self._session("c-rpv", "b-rpv"))
            result = pipeline.check({"event_id": "e-rpv", "call_id": "c-rpv", "seq": 1,
                                     "ts": "2026-12-06T12:01:00+05:30", "speaker": "agent",
                                     "text": "Your overdue loan balance is 18,500 rupees."})
            self.assertEqual(result["decision"], "BLOCK")
            self.assertIn("INV-05", result["violated_invariants"])
        finally:
            pipeline.close()

    def test_hardship_and_grievance_flags_prevent_next_collection_prompt(self):
        for label, borrower_text, expected_id in (
            ("hardship", "There is a medical emergency in my family.", "INV-09"),
            ("grievance", "I want to file a complaint about this recovery call.", "INV-10"),
        ):
            with self.subTest(label=label):
                pipeline = self._pipeline()
                try:
                    pipeline.init_session(self._session(f"c-{label}", f"b-{label}"))
                    first = pipeline.check({"event_id": f"e-{label}-1", "call_id": f"c-{label}", "seq": 1,
                                            "ts": "2026-12-06T12:01:00+05:30", "speaker": "borrower", "text": borrower_text})
                    # Tier-2 may conservatively escalate an L1 ALLOW to REVIEW;
                    # the monotonic borrower fact must still govern the next turn.
                    self.assertIn(first["decision"], {"ALLOW", "REVIEW"})
                    self.assertEqual(first["violated_invariants"], [])
                    second = pipeline.check({"event_id": f"e-{label}-2", "call_id": f"c-{label}", "seq": 2,
                                             "ts": "2026-12-06T12:02:00+05:30", "speaker": "agent", "text": "Please pay your overdue loan amount."})
                    self.assertEqual(second["decision"], "HANDOFF")
                    self.assertIn(expected_id, second["violated_invariants"])
                finally:
                    pipeline.close()


if __name__ == "__main__":
    unittest.main()
