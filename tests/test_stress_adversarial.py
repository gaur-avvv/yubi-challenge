"""Adversarial, out-of-sample, and concurrent stress tests for safety invariants."""
from __future__ import annotations

import random
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from test_core import make_verhoeff  # noqa: E402
from yuguard.pipeline import GuardPipeline  # noqa: E402
from yuguard.policy_compiler import load_policy  # noqa: E402


class StressAdversarialTests(unittest.TestCase):
    def test_adversarial_unicode_and_pii_never_leak_or_break_audit(self):
        policy = load_policy(ROOT / "config" / "policy.toml")
        pipeline = GuardPipeline(policy, pii_salt="stress-salt")
        rng = random.Random(2026)
        try:
            pipeline.init_session({
                "call_id": "stress-call-1",
                "borrower_id": "stress-borrower-1",
                "started_at": "2026-12-06T12:00:00+05:30",
                "borrower_tz": "Asia/Kolkata",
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
            })
            synthetic_aadhaars: list[str] = []
            noise_tokens = [
                "namaste", "hello", "pay", "police", "arrest", "spouse",
                "rupees", "99999", "18500", "\u200b", "\u200d", "а", "е", "о",
            ]
            for seq in range(1, 61):
                aadhaar = make_verhoeff(f"{20000000000 + seq:011d}")
                synthetic_aadhaars.append(aadhaar)
                words = [rng.choice(noise_tokens) for _ in range(6)]
                if seq % 3 == 0:
                    words.append(aadhaar)
                verdict = pipeline.check({
                    "event_id": f"stress-evt-{seq}",
                    "call_id": "stress-call-1",
                    "seq": seq,
                    "ts": "2026-12-06T12:05:00+05:30",
                    "speaker": "borrower" if seq % 2 else "agent",
                    "text": " ".join(words),
                })
                self.assertIn(verdict["decision"], {"ALLOW", "REDACT", "BLOCK", "HANDOFF", "REVIEW"})
                if verdict["decision"] in {"BLOCK", "HANDOFF"}:
                    self.assertNotEqual(verdict["adjudicator"], "tier2")
            serialized = str(pipeline.audit.rows())
            for aadhaar in synthetic_aadhaars:
                self.assertNotIn(aadhaar, serialized)
            audit = pipeline.verify_audit()
            self.assertTrue(audit["valid"])
            self.assertEqual(audit["height"], 60)
        finally:
            pipeline.close()

    def test_concurrent_sessions_and_turns_preserve_cap_and_chain(self):
        policy = load_policy(ROOT / "config" / "policy.toml")
        pipeline = GuardPipeline(policy, pii_salt="concurrent-salt")
        try:
            def worker(idx: int) -> tuple[bool, str]:
                call_id = f"conc-call-{idx}"
                init = pipeline.init_session({
                    "call_id": call_id,
                    "borrower_id": "shared-borrower",
                    "started_at": "2026-12-06T12:00:00+05:30",
                    "borrower_tz": "Asia/Kolkata",
                    "rpv_matched_factors": 2,
                    "ground_truth_ledger": {
                        "principal_due": "20000",
                        "overdue_amount": "18500",
                        "emi_amount": "2500",
                        "min_settlement": "15000",
                    },
                })
                verdict = pipeline.check({
                    "event_id": f"conc-evt-{idx}",
                    "call_id": call_id,
                    "seq": 1,
                    "ts": "2026-12-06T12:01:00+05:30",
                    "speaker": "borrower",
                    "text": "Hello, checking my account.",
                })
                return bool(init["allowed"]), str(verdict["decision"])

            with ThreadPoolExecutor(max_workers=8) as pool:
                results = list(pool.map(worker, range(12)))
            allowed_count = sum(1 for allowed, _ in results if allowed)
            self.assertEqual(allowed_count, 3)
            self.assertTrue(pipeline.verify_audit()["valid"])
        finally:
            pipeline.close()


if __name__ == "__main__":
    unittest.main()
