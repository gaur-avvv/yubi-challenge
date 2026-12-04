"""Hash-chain and statistical regression tests using only the stdlib."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from yuguard.audit_ledger import AuditLedger
from yuguard.stats import clopper_pearson_upper, expected_calibration_error, required_srs_size, wilson_interval


class AuditTests(unittest.TestCase):
    def test_append_duplicate_verify_and_merkle(self):
        ledger = AuditLedger()
        try:
            fields = {"event_id": "evt-1", "call_id": "c1", "ts": "2026-12-06T12:00:00+05:30",
                      "decision": "ALLOW", "redacted_text": "hello", "policy_hash": "abc"}
            first = ledger.append(fields)
            second = ledger.append(fields)
            self.assertEqual(first.hash, second.hash)
            self.assertEqual(ledger.verify()["height"], 1)
            self.assertTrue(ledger.verify()["valid"])
        finally:
            ledger.close()

    def test_chain_detects_payload_tampering(self):
        ledger = AuditLedger()
        try:
            ledger.append({"event_id": "evt-2", "ts": "2026-12-06T12:00:00Z", "decision": "BLOCK", "redacted_text": "safe"})
            payload, = ledger._db.execute("SELECT payload FROM audit_rows WHERE event_id='evt-2'").fetchone()
            ledger._db.execute("UPDATE audit_rows SET payload=? WHERE event_id='evt-2'", (payload.replace("safe", "altered"),))
            self.assertFalse(ledger.verify()["valid"])
        finally:
            ledger.close()


class StatisticsTests(unittest.TestCase):
    def test_exact_zero_miss_constant_and_sample_size(self):
        self.assertAlmostEqual(clopper_pearson_upper(0, 2995), 0.00099974, places=7)
        self.assertEqual(required_srs_size(), 2995)

    def test_wilson_bounds_cover_point_estimate(self):
        low, high = wilson_interval(7, 10)
        self.assertLessEqual(low, 0.7)
        self.assertGreaterEqual(high, 0.7)

    def test_ece_and_invalid_lengths(self):
        self.assertAlmostEqual(expected_calibration_error([0.8, 0.2], [1, 0], bins=2), 0.2)
        with self.assertRaises(ValueError):
            expected_calibration_error([0.8], [1, 0])


if __name__ == "__main__":
    unittest.main()
