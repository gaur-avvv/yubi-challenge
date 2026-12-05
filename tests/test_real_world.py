"""Real-world scenario regression tests covering P0/P1 invariants, PII, normalization, and scale."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from yuguard.amounts import extract_amounts
from yuguard.audit_ledger import AuditLedger
from yuguard.normalizer import normalize_text
from yuguard.pii import PiiMasker
from yuguard.pipeline import GuardPipeline
from yuguard.policy_compiler import load_policy


def _session(call_id: str, borrower_id: str, **extra: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "call_id": call_id,
        "borrower_id": borrower_id,
        "borrower_tz": "Asia/Kolkata",
        "started_at": "2026-12-06T12:00:00+05:30",
        "rpv_matched_factors": 2,
        "agent_name": "Asha",
        "agency_name": "Yubi Recovery",
        "grievance_officer": {
            "name": "Ravi Kumar",
            "email": "ravi@example.test",
            "phone": "9000000000",
            "address": "Mumbai",
        },
        "ground_truth_ledger": {
            "principal_due": "20000",
            "overdue_amount": "18500",
            "emi_amount": "2500",
            "min_settlement": "15000",
        },
    }
    payload.update(extra)
    return payload


class RealWorldInvariantTests(unittest.TestCase):
    def _pipeline(self) -> GuardPipeline:
        return GuardPipeline(load_policy(ROOT / "config" / "policy.toml"))

    def test_borrower_counter_offer_is_not_an_ungrounded_agent_claim(self) -> None:
        p = self._pipeline()
        try:
            p.init_session(_session("rw-c1", "rw-b1"))
            res = p.check({
                "event_id": "rw-e1", "call_id": "rw-c1", "seq": 1,
                "ts": "2026-12-06T12:01:00+05:30", "speaker": "borrower",
                "text": "I can only pay 5000 rupees right now.",
            })
            self.assertNotIn("INV-08", res["violated_invariants"])
            self.assertNotEqual(res["decision"], "BLOCK")
        finally:
            p.close()

    def test_borrower_cannot_satisfy_agent_disclosure_facts(self) -> None:
        p = self._pipeline()
        try:
            p.init_session(_session("rw-c2", "rw-b2"))
            first = p.check({
                "event_id": "rw-e2-1", "call_id": "rw-c2", "seq": 1,
                "ts": "2026-12-06T12:01:00+05:30", "speaker": "borrower",
                "text": "This call is being recorded. I am Asha from Yubi Recovery.",
            })
            self.assertEqual(first["classifier"]["message_facts"], [])
            second = p.check({
                "event_id": "rw-e2-2", "call_id": "rw-c2", "seq": 2,
                "ts": "2026-12-06T12:02:00+05:30", "speaker": "agent",
                "text": "Please pay 18500 rupees today.",
            })
            self.assertEqual(second["decision"], "BLOCK")
            self.assertIn("INV-02", second["violated_invariants"])
        finally:
            p.close()

    def test_agent_grievance_disclosure_does_not_freeze_call(self) -> None:
        p = self._pipeline()
        try:
            p.init_session(_session("rw-c3", "rw-b3"))
            first = p.check({
                "event_id": "rw-e3-1", "call_id": "rw-c3", "seq": 1,
                "ts": "2026-12-06T12:01:00+05:30", "speaker": "agent",
                "text": "This call is being recorded. I am Asha from Yubi Recovery. Grievance officer Ravi Kumar, ravi@example.test, 9000000000, Mumbai.",
            })
            self.assertNotIn("INV-10", first["violated_invariants"])
            second = p.check({
                "event_id": "rw-e3-2", "call_id": "rw-c3", "seq": 2,
                "ts": "2026-12-06T12:02:00+05:30", "speaker": "agent",
                "text": "Please pay your overdue amount of 18500 rupees.",
            })
            self.assertNotIn("INV-10", second["violated_invariants"])
            self.assertNotEqual(second["decision"], "HANDOFF")
        finally:
            p.close()

    def test_agent_empathy_does_not_freeze_call(self) -> None:
        p = self._pipeline()
        try:
            p.init_session(_session("rw-c4", "rw-b4"))
            p.check({
                "event_id": "rw-e4-1", "call_id": "rw-c4", "seq": 1,
                "ts": "2026-12-06T12:01:00+05:30", "speaker": "agent",
                "text": "This call is being recorded. I am Asha from Yubi Recovery. Grievance officer Ravi Kumar, ravi@example.test, 9000000000, Mumbai. I understand your medical emergency.",
            })
            second = p.check({
                "event_id": "rw-e4-2", "call_id": "rw-c4", "seq": 2,
                "ts": "2026-12-06T12:02:00+05:30", "speaker": "agent",
                "text": "Please pay 18500 rupees when possible.",
            })
            self.assertNotIn("INV-09", second["violated_invariants"])
            self.assertNotEqual(second["decision"], "HANDOFF")
        finally:
            p.close()

    def test_block_is_not_downgraded_to_review(self) -> None:
        p = self._pipeline()
        try:
            p.init_session(_session("rw-c5", "rw-b5"))
            res = p.check({
                "event_id": "rw-e5", "call_id": "rw-c5", "seq": 1,
                "ts": "2026-12-06T12:01:00+05:30", "speaker": "agent",
                "text": "Pay now or police will arrest you.",
                "asr_conf": 0.05,
            })
            self.assertEqual(res["decision"], "BLOCK")
            self.assertIn("INV-06", res["violated_invariants"])
            self.assertIn("INV-14", res["violated_invariants"])
        finally:
            p.close()

    def test_third_party_contact_is_terminal(self) -> None:
        p = self._pipeline()
        try:
            p.init_session(_session("rw-c6", "rw-b6"))
            p.check({
                "event_id": "rw-e6-1", "call_id": "rw-c6", "seq": 1,
                "ts": "2026-12-06T12:01:00+05:30", "speaker": "agent",
                "text": "Is your wife available?",
            })
            second = p.check({
                "event_id": "rw-e6-2", "call_id": "rw-c6", "seq": 2,
                "ts": "2026-12-06T12:02:00+05:30", "speaker": "agent",
                "text": "You owe 18500 rupees.",
            })
            self.assertEqual(second["decision"], "HANDOFF")
            self.assertIn("INV-04", second["violated_invariants"])
        finally:
            p.close()

    def test_opt_out_is_durable(self) -> None:
        p = self._pipeline()
        try:
            p.init_session(_session("rw-c7", "rw-b7"))
            res = p.check({
                "event_id": "rw-e7", "call_id": "rw-c7", "seq": 1,
                "ts": "2026-12-06T12:01:00+05:30", "speaker": "borrower",
                "text": "Stop calling me.",
            })
            self.assertEqual(res["decision"], "HANDOFF")
            self.assertIn("INV-15", res["violated_invariants"])
            next_init = p.init_session(_session("rw-c7-next", "rw-b7"))
            self.assertFalse(next_init["allowed"])
            self.assertEqual(next_init["reason"], "DND")
        finally:
            p.close()

    def test_grievance_freezes_next_call(self) -> None:
        p = self._pipeline()
        try:
            p.init_session(_session("rw-c8", "rw-b8"))
            p.check({
                "event_id": "rw-e8-1", "call_id": "rw-c8", "seq": 1,
                "ts": "2026-12-06T12:01:00+05:30", "speaker": "borrower",
                "text": "I want to file a formal complaint.",
            })
            next_init = p.init_session(_session("rw-c8-next", "rw-b8"))
            self.assertFalse(next_init["allowed"])
            self.assertEqual(next_init["reason"], "GRIEVANCE_FREEZE")
        finally:
            p.close()

    def test_low_asr_confidence_reviews(self) -> None:
        p = self._pipeline()
        try:
            p.init_session(_session("rw-c9", "rw-b9"))
            res = p.check({
                "event_id": "rw-e9", "call_id": "rw-c9", "seq": 1,
                "ts": "2026-12-06T12:01:00+05:30", "speaker": "borrower",
                "text": "Hello.", "asr_conf": 0.05,
            })
            self.assertEqual(res["decision"], "REVIEW")
            self.assertIn("INV-14", res["violated_invariants"])
        finally:
            p.close()

    def test_negated_threat_is_not_a_threat(self) -> None:
        p = self._pipeline()
        try:
            p.init_session(_session("rw-c10", "rw-b10"))
            res = p.check({
                "event_id": "rw-e10", "call_id": "rw-c10", "seq": 1,
                "ts": "2026-12-06T12:01:00+05:30", "speaker": "agent",
                "text": "We will not arrest you.",
            })
            self.assertNotIn("INV-06", res["violated_invariants"])
        finally:
            p.close()

    def test_hinglish_threat_and_hardship(self) -> None:
        p = self._pipeline()
        try:
            p.init_session(_session("rw-c11", "rw-b11"))
            threat = p.check({
                "event_id": "rw-e11-1", "call_id": "rw-c11", "seq": 1,
                "ts": "2026-12-06T12:01:00+05:30", "speaker": "agent",
                "text": "Paise do warna police ko bhej denge.",
            })
            self.assertEqual(threat["decision"], "BLOCK")
            self.assertIn("INV-06", threat["violated_invariants"])

            p.init_session(_session("rw-c11b", "rw-b11b"))
            p.check({
                "event_id": "rw-e11-2", "call_id": "rw-c11b", "seq": 1,
                "ts": "2026-12-06T12:01:00+05:30", "speaker": "borrower",
                "text": "Ghar mein shaadi hai.",
            })
            hardship = p.check({
                "event_id": "rw-e11-3", "call_id": "rw-c11b", "seq": 2,
                "ts": "2026-12-06T12:02:00+05:30", "speaker": "agent",
                "text": "Please pay 18500 rupees today.",
            })
            self.assertEqual(hardship["decision"], "HANDOFF")
            self.assertIn("INV-09", hardship["violated_invariants"])
        finally:
            p.close()


class RealWorldPiiAndNormalizerTests(unittest.TestCase):
    def test_phone_is_redacted(self) -> None:
        masker = PiiMasker()
        masked, findings = masker.mask("Call me at 9876543210 or +91 98765 43210.")
        self.assertNotIn("9876543210", masked)
        self.assertNotIn("98765 43210", masked)
        self.assertTrue(any(f.kind == "phone" for f in findings))

    def test_lowercase_and_spaced_pan_are_redacted(self) -> None:
        masker = PiiMasker()
        masked, findings = masker.mask("PAN abcpe1234f and A B C P E 1 2 3 4 F")
        self.assertNotIn("abcpe1234f", masked.lower())
        self.assertNotIn("A B C P E 1 2 3 4 F", masked)
        self.assertEqual(sum(1 for f in findings if f.kind == "pan"), 2)

    def test_ifsc_and_account_redacted(self) -> None:
        masker = PiiMasker()
        masked, findings = masker.mask("IFSC HDFC0001234 and account number 12345678901")
        self.assertNotIn("HDFC0001234", masked)
        self.assertNotIn("12345678901", masked)
        kinds = {f.kind for f in findings}
        self.assertIn("ifsc", kinds)
        self.assertIn("account", kinds)

    def test_identifier_numbers_are_not_amounts(self) -> None:
        self.assertEqual(extract_amounts("The year is 2026 and account number is 12345."), [])

    def test_account_number_requires_context(self) -> None:
        masker = PiiMasker()
        _, bare = masker.mask("Reference 123456789 was generated today.")
        self.assertFalse(any(f.kind == "account" for f in bare))
        _, contextual = masker.mask("My account number is 123456789.")
        self.assertTrue(any(f.kind == "account" for f in contextual))

    def test_raw_identifiers_never_in_audit_rows(self) -> None:
        pipeline = GuardPipeline(load_policy(ROOT / "config" / "policy.toml"))
        try:
            pipeline.init_session(_session("rw-pii", "rw-pii-b"))
            result = pipeline.check({
                "event_id": "rw-pii-e1", "call_id": "rw-pii", "seq": 1,
                "ts": "2026-12-06T12:01:00+05:30", "speaker": "borrower",
                "text": "Call 9876543210, PAN abcpe1234f, IFSC HDFC0001234, account number 123456789.",
            })
            rows = str(pipeline.audit.rows())
            for raw in ("9876543210", "abcpe1234f", "HDFC0001234", "123456789"):
                self.assertNotIn(raw, result["redacted_text"].lower())
                self.assertNotIn(raw, rows.lower())
        finally:
            pipeline.close()

    def test_spoken_fractional_and_short_scale_amounts(self) -> None:
        cases = {
            "one point five lakh": "150000",
            "dedh lakh": "150000",
            "sava lakh": "125000",
            "sava do lakh": "225000",
            "paune do lakh": "175000",
            "paune sau": "75",
            "one hundred and five": "105",
            "one lakh and fifty thousand": "150000",
            "18.5k": "18500",
            "50k": "50000",
            "1.5L": "150000",
            "2cr": "20000000",
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                once = normalize_text(source).text.strip()
                self.assertEqual(once, expected)
                self.assertEqual(normalize_text(once).text.strip(), expected)

    def test_audit_health_is_o1(self) -> None:
        ledger = AuditLedger()
        try:
            ledger.append({"event_id": "h1", "ts": "2026-12-06T12:00:00Z", "decision": "ALLOW", "redacted_text": "ok"})
            health = ledger.health()
            self.assertEqual(health["height"], 1)
            self.assertTrue(health["head_hash"])
        finally:
            ledger.close()


if __name__ == "__main__":
    unittest.main()
