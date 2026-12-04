"""Compare ledger grounding with a deliberately separate small reference oracle."""
from __future__ import annotations

import sys
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from yuguard.amounts import AmountSpan
from yuguard.ledger_math import check_grounding
from yuguard.schemas import AccountLedger


class DifferentialTests(unittest.TestCase):
    def test_grounding_matches_independent_set_membership_oracle(self):
        ledger = AccountLedger(Decimal("20000"), Decimal("18500"), Decimal("2500"), Decimal("15000"))
        allowed = {Decimal("20000"), Decimal("18500"), Decimal("2500"), Decimal("15000")}
        candidates = [Decimal(value) for value in ("2498", "2499", "2500", "2501", "2502", "18500", "50000")]
        spans = [AmountSpan(value=value, start=i, end=i + 1, raw=str(value), explicit=True)
                 for i, value in enumerate(candidates)]
        expected = [value for value in candidates if not any(abs(value - permitted) <= Decimal("1") for permitted in allowed)]
        actual = [violation.amount for violation in check_grounding(spans, ledger)]
        self.assertEqual(actual, expected)


if __name__ == "__main__":
    unittest.main()
