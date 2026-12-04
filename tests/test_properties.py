"""Seeded stdlib property checks; deterministic and dependency-free."""
from __future__ import annotations

import random
import sys
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from yuguard.amounts import extract_amounts
from yuguard.normalizer import normalize_text
from yuguard.pii import PiiMasker


class PropertyTests(unittest.TestCase):
    def test_normalization_is_idempotent_for_generated_unicode_digits(self):
        rng = random.Random(20261204)
        for _ in range(300):
            digits = "".join(str(rng.randrange(10)) for _ in range(rng.randrange(1, 18)))
            devanagari = "".join(chr(0x0966 + int(ch)) for ch in digits)
            normalized = normalize_text(devanagari).text
            self.assertEqual(normalize_text(normalized).text, normalized)
            self.assertEqual(normalized, digits)

    def test_amount_parser_is_deterministic(self):
        rng = random.Random(44)
        for _ in range(200):
            value = rng.randrange(100, 10_000_000)
            text = f"balance ₹{value:,}"
            first = extract_amounts(text)
            second = extract_amounts(text)
            self.assertEqual([(x.value, x.start, x.end) for x in first], [(x.value, x.start, x.end) for x in second])
            self.assertEqual(first[0].value, Decimal(value))

    def test_masking_is_idempotent(self):
        masker = PiiMasker(salt="property-check")
        masked, findings = masker.mask("contact me at alex.person@example.test")
        remasked, second_findings = masker.mask(masked)
        self.assertTrue(findings)
        self.assertEqual(remasked, masked)
        self.assertEqual(second_findings, [])


if __name__ == "__main__":
    unittest.main()
