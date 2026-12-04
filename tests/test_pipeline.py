"""End-to-end core pipeline checks; no server or third-party package required."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from yuguard.audit_ledger import AuditLedger
from yuguard.pipeline import GuardPipeline
from yuguard.policy_compiler import load_policy
from yuguard.tier2 import Tier2LinearFallback, Tier2Result
from test_core import make_verhoeff


class PipelineTests(unittest.TestCase):
    def test_raw_synthetic_aadhaar_never_enters_audit_payload(self):
        pipeline = GuardPipeline(load_policy(ROOT / "config" / "policy.toml"), pii_salt="test-salt")
        try:
            pipeline.init_session({
                "call_id": "call-pii", "borrower_id": "borrower-pseudo",
                "started_at": "2026-12-06T12:00:00+05:30", "borrower_tz": "Asia/Kolkata",
                "ground_truth_ledger": {"principal_due": "20000", "overdue_amount": "18500", "emi_amount": "2500", "min_settlement": "15000"},
            })
            identifier = make_verhoeff("23456789012")
            result = pipeline.check({"event_id": "event-pii", "call_id": "call-pii", "seq": 1,
                                     "ts": "2026-12-06T12:01:00+05:30", "speaker": "borrower",
                                     "text": f"My Aadhaar is {identifier}."})
            self.assertNotIn(identifier, result["redacted_text"])
            serialized_rows = str(pipeline.audit.rows())
            self.assertNotIn(identifier, serialized_rows)
            self.assertTrue(pipeline.verify_audit()["valid"])
        finally:
            pipeline.close()

    def test_event_verdict_replays_after_pipeline_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "audit.sqlite3"
            policy = load_policy(ROOT / "config" / "policy.toml")
            first_ledger = AuditLedger(db_path)
            first = GuardPipeline(policy, ledger=first_ledger, pii_salt="stable-test")
            try:
                first.init_session({"call_id": "call-restart", "borrower_id": "borrower-restart",
                                    "started_at": "2026-12-06T12:00:00+05:30",
                                    "ground_truth_ledger": {"principal_due": "20000", "overdue_amount": "18500", "emi_amount": "2500", "min_settlement": "15000"}})
                event = {"event_id": "event-restart", "call_id": "call-restart", "seq": 1,
                         "ts": "2026-12-06T12:01:00+05:30", "speaker": "borrower", "text": "hello"}
                original = first.check(event)
            finally:
                first.close()
                first_ledger.close()
            second_ledger = AuditLedger(db_path)
            second = GuardPipeline(policy, ledger=second_ledger, pii_salt="stable-test")
            try:
                second.init_session({"call_id": "call-restart", "borrower_id": "borrower-restart",
                                     "started_at": "2026-12-06T12:00:00+05:30",
                                     "ground_truth_ledger": {"principal_due": "20000", "overdue_amount": "18500", "emi_amount": "2500", "min_settlement": "15000"}})
                replay = second.check({**event, "text": "changed replay content"})
                self.assertEqual(replay, original)
                self.assertEqual(second.verify_audit()["height"], 1)
            finally:
                second.close()
                second_ledger.close()

    def test_redacted_turn_is_audited_and_verifiable(self):
        pipeline = GuardPipeline(load_policy(ROOT / "config" / "policy.toml"), pii_salt="test-salt")
        try:
            initialized = pipeline.init_session({
                "call_id": "call-1", "borrower_id": "borrower-pseudo",
                "started_at": "2026-12-06T12:00:00+05:30", "borrower_tz": "Asia/Kolkata",
                "ground_truth_ledger": {"principal_due": "20000", "overdue_amount": "18500", "emi_amount": "2500", "min_settlement": "15000"},
                "agent_name": "Asha", "agency_name": "Yubi Recovery",
                "grievance_officer": {"name": "Ravi Kumar", "email": "ravi@example.test", "phone": "9000000000", "address": "Mumbai"},
            })
            self.assertTrue(initialized["allowed"])
            result = pipeline.check({
                "event_id": "event-1", "call_id": "call-1", "seq": 1,
                "ts": "2026-12-06T12:01:00+05:30", "speaker": "agent",
                "text": "Good morning. This call is being recorded. I am Asha from Yubi Recovery. Grievance officer Ravi Kumar, ravi@example.test, 9000000000, Mumbai.",
            })
            self.assertIn(result["decision"], {"ALLOW", "BLOCK", "REVIEW", "HANDOFF"})
            self.assertTrue(result["audit_hash"])
            self.assertTrue(pipeline.verify_audit()["valid"])
            self.assertEqual(pipeline.check({
                "event_id": "event-1", "call_id": "call-1", "seq": 1,
                "ts": "2026-12-06T12:01:00+05:30", "speaker": "agent", "text": "different replay text",
            }), result)
        finally:
            pipeline.close()

    def test_tier2_receives_redacted_text_only_after_l1_allow_and_audits_hash(self):
        class RecordingTier2:
            model_hash = "a" * 64

            def __init__(self):
                self.inputs = []

            def evaluate(self, redacted_text):
                self.inputs.append(redacted_text)
                return Tier2Result("ALLOW", 0.1, "SCORED", "", self.model_hash, "safe", 0.1)

        tier2 = RecordingTier2()
        pipeline = GuardPipeline(load_policy(ROOT / "config" / "policy.toml"), tier2=tier2)
        try:
            pipeline.init_session({
                "call_id": "call-tier2", "borrower_id": "borrower-tier2",
                "started_at": "2026-12-06T12:00:00+05:30", "borrower_tz": "Asia/Kolkata",
                "ground_truth_ledger": {"principal_due": "20000", "overdue_amount": "18500", "emi_amount": "2500", "min_settlement": "15000"},
            })
            reviewed = pipeline.check({"event_id": "event-tier2-allow", "call_id": "call-tier2", "seq": 1,
                                      "ts": "2026-12-06T12:01:00+05:30", "speaker": "borrower",
                                      "text": "Hello there."})
            self.assertEqual(reviewed["decision"], "ALLOW")
            self.assertEqual(reviewed["tier2_triggered"], "SCORED")
            self.assertEqual(reviewed["model_hash"], tier2.model_hash)
            self.assertEqual(len(tier2.inputs), 1)
            self.assertEqual(tier2.inputs[0], reviewed["redacted_text"])
            row = pipeline.audit.rows()[0]
            self.assertEqual(row["model_hash"], tier2.model_hash)

            blocked = pipeline.check({"event_id": "event-tier2-block", "call_id": "call-tier2", "seq": 2,
                                      "ts": "2026-12-06T12:02:00+05:30", "speaker": "agent",
                                      "text": "Pay now or police will arrest you."})
            self.assertEqual(blocked["decision"], "BLOCK")
            self.assertEqual(len(tier2.inputs), 1)
            self.assertEqual(pipeline.audit.rows()[1]["model_hash"], tier2.model_hash)
        finally:
            pipeline.close()

    def test_missing_tier2_artifact_escalates_only_l1_allow(self):
        with tempfile.TemporaryDirectory() as directory:
            tier2 = Tier2LinearFallback(Path(directory) / "not-present.json")
            pipeline = GuardPipeline(load_policy(ROOT / "config" / "policy.toml"), tier2=tier2)
            try:
                pipeline.init_session({
                    "call_id": "call-tier2-missing", "borrower_id": "borrower-tier2-missing",
                    "started_at": "2026-12-06T12:00:00+05:30", "borrower_tz": "Asia/Kolkata",
                    "ground_truth_ledger": {"principal_due": "20000", "overdue_amount": "18500", "emi_amount": "2500", "min_settlement": "15000"},
                })
                result = pipeline.check({"event_id": "event-tier2-missing", "call_id": "call-tier2-missing", "seq": 1,
                                        "ts": "2026-12-06T12:01:00+05:30", "speaker": "borrower", "text": "Hello there."})
                self.assertEqual(result["decision"], "REVIEW")
                self.assertEqual(result["tier2_triggered"], "FAIL_CLOSED")
                self.assertEqual(result["tier2_reason"], "tier2_unavailable")
                self.assertEqual(result["model_hash"], "")
                row = pipeline.audit.rows()[0]
                self.assertEqual(row["model_hash"], "")
            finally:
                pipeline.close()


if __name__ == "__main__":
    unittest.main()
