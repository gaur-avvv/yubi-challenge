"""Metamorphic checks for Unicode and transcript-surface variations."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from yuguard.normalizer import normalize_text
from yuguard.pii import PiiMasker
from test_core import make_verhoeff


class MetamorphicTests(unittest.TestCase):
    def test_digit_normalization_is_surface_invariant(self):
        forms = ["9876543210", "९८७६५४३२१०", "９８７６５４３２１０", "nine eight seven six five four three two one zero"]
        normalized = {normalize_text(value).text for value in forms}
        self.assertEqual(normalized, {"9876543210"})

    def test_invisible_and_confusable_characters_fold_before_detection(self):
        self.assertEqual(normalize_text("pay １８５００ rupees").text, "pay 18500 rupees")
        self.assertEqual(normalize_text("раy 18500").text, "pay 18500")

    def test_spaced_synthetic_aadhaar_is_redacted(self):
        identifier = make_verhoeff("23456789012")
        spaced = " ".join((identifier[:4], identifier[4:8], identifier[8:]))
        masked, findings = PiiMasker(salt="metamorphic").mask(spaced)
        self.assertNotIn(identifier, masked.replace(" ", ""))
        self.assertEqual([finding.kind for finding in findings], ["aadhaar"])


if __name__ == "__main__":
    unittest.main()
