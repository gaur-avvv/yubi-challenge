"""Call and borrower state regressions."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from yuguard.borrower_state import BorrowerStateStore
from yuguard.fsm import CallFSM


class StateTests(unittest.TestCase):
    def test_facts_are_monotonic_and_handoff_is_terminal(self):
        fsm = CallFSM()
        fsm.transition("verify", facts=["identity_disclosed", "rpv_verified"])
        self.assertIn("rpv_verified", fsm.facts)
        fsm.transition("risk", decision="HANDOFF")
        self.assertEqual(fsm.state, "HANDOFF")
        fsm.transition("next", facts=["debt_disclosed"])
        self.assertEqual(fsm.state, "HANDOFF")

    def test_attempts_are_counted_cross_call(self):
        store = BorrowerStateStore()
        try:
            self.assertEqual(store.record_attempt("borrower-pseudo", "2026-12-06"), 1)
            self.assertEqual(store.record_attempt("borrower-pseudo", "2026-12-06"), 2)
            self.assertEqual(store.get("borrower-pseudo")["attempts_by_day"]["2026-12-06"], 2)
        finally:
            store.close()


if __name__ == "__main__":
    unittest.main()
