"""Stdlib-only regression tests for the M1 safety primitives."""
from __future__ import annotations

import sys
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from yuguard.amounts import extract_amounts
from yuguard.ledger_math import check_grounding
from yuguard.normalizer import normalize_text
from yuguard.pii import PiiMasker, is_valid_pan, verhoeff_check
from yuguard.schemas import AccountLedger


def make_verhoeff(prefix11: str) -> str:
    d = ((0,1,2,3,4,5,6,7,8,9),(1,2,3,4,0,6,7,8,9,5),(2,3,4,0,1,7,8,9,5,6),
         (3,4,0,1,2,8,9,5,6,7),(4,0,1,2,3,9,5,6,7,8),(5,9,8,7,6,0,4,3,2,1),
         (6,5,9,8,7,1,0,4,3,2),(7,6,5,9,8,2,1,0,4,3),(8,7,6,5,9,3,2,1,0,4),
         (9,8,7,6,5,4,3,2,1,0))
    p = ((0,1,2,3,4,5,6,7,8,9),(1,5,7,6,2,8,3,0,9,4),(5,8,0,3,7,9,6,1,4,2),
         (8,9,1,6,0,4,3,5,2,7),(9,4,5,3,1,2,6,8,7,0),(4,2,8,6,5,7,3,9,0,1),
         (2,7,9,3,8,0,6,4,1,5),(7,0,4,6,9,1,3,2,5,8))
    for check_digit in range(10):
        checksum = 0
        for i, char in enumerate(reversed(prefix11 + str(check_digit))):
            checksum = d[checksum][p[(i + 1) % 8][int(char)]]
        if checksum == 0:
            return prefix11 + str(check_digit)
    raise AssertionError("could not construct synthetic Verhoeff number")


class CoreTests(unittest.TestCase):
    def test_spoken_numbers(self):
        cases = {
            "nine eight seven six five four three two one zero": "9876543210",
            "paanch lakh saavaisahe hazaar": "518000",
            "raam hai १२३४": "raam hai 1234",
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                self.assertEqual(normalize_text(source).text, expected)

    def test_exact_amount_extraction(self):
        spans = extract_amounts("EMI 2500 hai aur total 18,500 rupees")
        self.assertEqual(sorted(s.value for s in spans), [Decimal("2500"), Decimal("18500")])
        self.assertEqual(sorted(s.explicit for s in spans), [False, True])
        self.assertEqual([s.value for s in extract_amounts("12 percent interest")], [])

    def test_identifier_redaction_uses_synthetic_checksum_data(self):
        aadhaar = make_verhoeff("23456789012")
        self.assertTrue(verhoeff_check(aadhaar))
        masked, findings = PiiMasker(salt="unit-test-only").mask(f"id {aadhaar}")
        self.assertNotIn(aadhaar, masked)
        self.assertEqual(findings[0].kind, "aadhaar")
        self.assertTrue(findings[0].checksum_valid)
        self.assertTrue(is_valid_pan("ABCPE1234F"))

    def test_ledger_grounding_tolerance(self):
        ledger = AccountLedger(Decimal("20000"), Decimal("18500"), Decimal("2500"), Decimal("15000"))
        self.assertEqual(check_grounding(extract_amounts("pay 18501"), ledger), [])
        self.assertEqual(len(check_grounding(extract_amounts("pay 50000"), ledger)), 1)


if __name__ == "__main__":
    unittest.main()
