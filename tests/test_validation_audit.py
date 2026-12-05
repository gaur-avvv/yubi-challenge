"""Strict input validation and audit-ledger migration/scale regressions."""
from __future__ import annotations

import hashlib
import sqlite3
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from yuguard.audit_ledger import (
    GENESIS,
    AuditLedger,
    _merkle_root,
    _push_merkle_leaf,
    _root_from_stack,
)
from yuguard.schemas import AccountLedger, SessionInit, TurnEvent, ValidationError, canonical_json


def _event(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "event_id": "e-1", "call_id": "c-1", "seq": 1,
        "ts": "2026-12-06T12:01:00+05:30", "speaker": "agent",
        "text": "Hello.",
    }
    payload.update(overrides)
    return payload


def _session(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "call_id": "c-1", "borrower_id": "b-1",
        "started_at": "2026-12-06T12:00:00+05:30",
        "ground_truth_ledger": {
            "principal_due": "20000", "overdue_amount": "18500",
            "emi_amount": "2500", "min_settlement": "15000",
        },
    }
    payload.update(overrides)
    return payload


class SchemaValidationTests(unittest.TestCase):
    def test_empty_identifiers_and_text_are_rejected(self) -> None:
        for field in ("event_id", "call_id", "text"):
            with self.subTest(field=field):
                with self.assertRaises(ValidationError):
                    TurnEvent.from_dict(_event(**{field: "   "}))

    def test_negative_ledger_values_are_rejected(self) -> None:
        for field in ("principal_due", "overdue_amount", "emi_amount", "min_settlement"):
            with self.subTest(field=field):
                ledger = {
                    "principal_due": "20000", "overdue_amount": "18500",
                    "emi_amount": "2500", "min_settlement": "15000",
                }
                ledger[field] = "-1"
                with self.assertRaises(ValidationError):
                    AccountLedger.from_dict(ledger)

    def test_booleans_and_nonfinite_numbers_are_not_money(self) -> None:
        for value in (True, "NaN", "Infinity"):
            with self.subTest(value=value):
                with self.assertRaises(ValidationError):
                    AccountLedger.from_dict({
                        "principal_due": value, "overdue_amount": "18500",
                        "emi_amount": "2500", "min_settlement": "15000",
                    })

    def test_asr_confidence_rejects_booleans_and_out_of_range(self) -> None:
        for value in (True, -0.1, 1.1, "NaN"):
            with self.subTest(value=value):
                with self.assertRaises(ValidationError):
                    TurnEvent.from_dict(_event(asr_conf=value))
        self.assertEqual(TurnEvent.from_dict(_event(asr_conf=0.5)).asr_conf, 0.5)

    def test_max_attempts_must_be_a_positive_integer(self) -> None:
        for value in (0, -1, True, "3"):
            with self.subTest(value=value):
                with self.assertRaises(ValidationError):
                    SessionInit.from_dict(_session(max_attempts_per_day=value))

    def test_ledger_accepts_zero_and_decimal_strings(self) -> None:
        ledger = AccountLedger.from_dict({
            "principal_due": "0", "overdue_amount": "18500.50",
            "emi_amount": Decimal("2500"), "min_settlement": "15000",
        })
        self.assertEqual(ledger.overdue_amount, Decimal("18500.50"))


class MerkleFrontierTests(unittest.TestCase):
    def test_incremental_frontier_matches_batch_merkle_root(self) -> None:
        leaves = [hashlib.sha256(f"leaf-{index}".encode()).hexdigest() for index in range(1, 130)]
        stack: list[tuple[int, str]] = []
        for index, leaf in enumerate(leaves, 1):
            _push_merkle_leaf(stack, leaf)
            self.assertEqual(_root_from_stack(stack), _merkle_root(leaves[:index]))


class AuditMigrationTests(unittest.TestCase):
    def _write_legacy_rows(self, path: Path) -> None:
        db = sqlite3.connect(path)
        try:
            db.execute(
                "CREATE TABLE audit_rows (seq INTEGER PRIMARY KEY, event_id TEXT UNIQUE NOT NULL, "
                "payload TEXT NOT NULL, hash TEXT NOT NULL)"
            )
            previous = GENESIS
            for seq in (1, 2):
                data = {
                    "seq": seq, "event_id": f"legacy-{seq}", "call_id": "legacy-call",
                    "borrower_id": "legacy-borrower", "ts": f"2026-12-06T12:0{seq}:00+05:30",
                    "decision": "ALLOW", "violated": [], "fsm_state": "NEW",
                    "policy_hash": "p" * 64, "model_hash": "m" * 64,
                    "redacted_text": "ok", "request_id": f"r-{seq}", "prev_hash": previous,
                }
                payload = canonical_json(data)
                digest = hashlib.sha256((previous + payload).encode("utf-8")).hexdigest()
                db.execute(
                    "INSERT INTO audit_rows(seq,event_id,payload,hash) VALUES (?,?,?,?)",
                    (seq, data["event_id"], payload, digest),
                )
                previous = digest
            db.commit()
        finally:
            db.close()

    def test_legacy_rows_without_hour_bucket_still_verify(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.sqlite3"
            self._write_legacy_rows(path)
            ledger = AuditLedger(path)
            try:
                migrated = ledger._db.execute(
                    "SELECT hour_bucket FROM audit_rows ORDER BY seq"
                ).fetchall()
                self.assertEqual([row[0] for row in migrated], ["2026-12-06T12", "2026-12-06T12"])
                result = ledger.verify()
                self.assertTrue(result["valid"], result)
                self.assertEqual(result["height"], 2)
                replay = ledger.append({
                    "event_id": "legacy-1", "ts": "2026-12-06T12:01:00+05:30",
                    "decision": "ALLOW",
                })
                self.assertEqual(replay.seq, 1)
                self.assertEqual(replay.hour_bucket, "2026-12-06T12")
                ledger.append({
                    "event_id": "post-migration", "ts": "2026-12-06T12:03:00+05:30",
                    "decision": "ALLOW", "redacted_text": "ok",
                })
                self.assertTrue(ledger.verify()["valid"])
            finally:
                ledger.close()


if __name__ == "__main__":
    unittest.main()
