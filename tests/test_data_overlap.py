"""Check independent synthetic generators and their lexical-overlap thresholds."""
from __future__ import annotations
import sys
import unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.extend([str(ROOT / "src"), str(ROOT / "data"), str(ROOT / "tools")])
import gen_train
import gen_eval
from overlap_audit import measure_texts

class GeneratorTests(unittest.TestCase):
    def test_distinct_generators_stay_below_overlap_limits(self):
        train = gen_train.generate(seed=301)
        heldout = gen_eval.generate(seed=1907)
        result = measure_texts([row["text"] for row in train], [row["text"] for row in heldout])
        self.assertTrue(result["pass"], result)
        self.assertLessEqual(result["token_jaccard"], 0.15)
        self.assertLessEqual(result["fivegram_containment"], 0.30)
        self.assertEqual({row["generator"] for row in train}, {"A"})
        self.assertEqual({row["generator"] for row in heldout}, {"B"})

if __name__ == "__main__":
    unittest.main()
