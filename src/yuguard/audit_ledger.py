"""SQLite WAL append-only audit chain with hourly Merkle roots."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from threading import RLock
from typing import Any, Mapping

from .schemas import AuditRow, canonical_json

GENESIS = "0" * 64


def _hash(payload: str) -> str:
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _merkle_root(hashes: list[str]) -> str:
    if not hashes:
        return GENESIS
    level = list(hashes)
    while len(level) > 1:
        if len(level) % 2:
            level.append(level[-1])
        level = [_hash(level[i] + level[i + 1]) for i in range(0, len(level), 2)]
    return level[0]


class AuditLedger:
    """Global hash-chain writer; raw text must already be redacted by the caller."""
    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._chain_lock = RLock()
        self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA busy_timeout=5000")
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.execute("CREATE TABLE IF NOT EXISTS audit_rows (seq INTEGER PRIMARY KEY, event_id TEXT UNIQUE NOT NULL, hour_bucket TEXT NOT NULL DEFAULT '', payload TEXT NOT NULL, hash TEXT NOT NULL)")
        cols = {row[1] for row in self._db.execute("PRAGMA table_info(audit_rows)").fetchall()}
        if "hour_bucket" not in cols:
            self._db.execute("ALTER TABLE audit_rows ADD COLUMN hour_bucket TEXT NOT NULL DEFAULT ''")
        self._db.execute("CREATE INDEX IF NOT EXISTS idx_audit_hour_bucket ON audit_rows(hour_bucket, seq)")
        self._db.execute("CREATE TABLE IF NOT EXISTS merkle_roots (hour_bucket TEXT PRIMARY KEY, root TEXT NOT NULL, leaf_count INTEGER NOT NULL)")
        self._db.execute("CREATE TABLE IF NOT EXISTS event_verdicts (event_id TEXT PRIMARY KEY, call_id TEXT NOT NULL, verdict_json TEXT NOT NULL)")
        self._verify_cache: tuple[int, str, float, dict[str, Any]] | None = None

    def append(self, fields: Mapping[str, Any]) -> AuditRow:
        """Append one redacted row. Returns the existing row on event_id replay."""
        with self._chain_lock:
            event_id = str(fields["event_id"])
            existing = self._db.execute("SELECT payload, hash FROM audit_rows WHERE event_id=?", (event_id,)).fetchone()
            if existing:
                data = json.loads(existing[0]); data["hash"] = existing[1]
                return AuditRow(**data)
            previous = self._db.execute("SELECT seq, hash FROM audit_rows ORDER BY seq DESC LIMIT 1").fetchone()
            seq, prev_hash = (int(previous[0]) + 1, previous[1]) if previous else (1, GENESIS)
            row = AuditRow(
                seq=seq, event_id=event_id, call_id=str(fields.get("call_id", "")),
                borrower_id=str(fields.get("borrower_id", "")), ts=str(fields["ts"]),
                hour_bucket=str(fields.get("hour_bucket") or str(fields["ts"])[:13]),
                decision=str(fields["decision"]), violated=list(fields.get("violated", [])),
                fsm_state=str(fields.get("fsm_state", "NEW")), policy_hash=str(fields.get("policy_hash", "")),
                model_hash=str(fields.get("model_hash", "")), redacted_text=str(fields.get("redacted_text", "")),
                request_id=str(fields.get("request_id", "")), prev_hash=prev_hash,
            )
            digest = _hash(prev_hash + canonical_json(row.chain_payload()))
            row.hash = digest
            payload = canonical_json(row.chain_payload())
            self._db.execute("BEGIN IMMEDIATE")
            try:
                self._db.execute(
                    "INSERT INTO audit_rows(seq,event_id,hour_bucket,payload,hash) VALUES (?,?,?,?,?)",
                    (seq, event_id, row.hour_bucket[:13], payload, digest),
                )
                self._refresh_merkle(row.hour_bucket)
                self._db.execute("COMMIT")
                self._verify_cache = None
            except Exception:
                self._db.execute("ROLLBACK")
                raise
            return row

    def _refresh_merkle(self, hour_bucket: str) -> None:
        bucket = hour_bucket[:13]
        rows = self._db.execute("SELECT hash FROM audit_rows WHERE hour_bucket=? ORDER BY seq", (bucket,)).fetchall()
        leaves = [r[0] for r in rows]
        root = _merkle_root(leaves)
        self._db.execute("INSERT INTO merkle_roots VALUES (?, ?, ?) ON CONFLICT(hour_bucket) DO UPDATE SET root=excluded.root, leaf_count=excluded.leaf_count", (bucket, root, len(leaves)))

    def height(self) -> int:
        with self._chain_lock:
            row = self._db.execute("SELECT seq FROM audit_rows ORDER BY seq DESC LIMIT 1").fetchone()
            return int(row[0]) if row else 0

    def head_hash(self) -> str:
        with self._chain_lock:
            row = self._db.execute("SELECT hash FROM audit_rows ORDER BY seq DESC LIMIT 1").fetchone()
            return str(row[0]) if row else GENESIS

    def health(self) -> dict[str, Any]:
        with self._chain_lock:
            row = self._db.execute("SELECT seq, hash FROM audit_rows ORDER BY seq DESC LIMIT 1").fetchone()
            h = int(row[0]) if row else 0
            head = str(row[1]) if row else GENESIS
            return {"valid": True, "height": h, "head_hash": head}

    def verify(self, force: bool = True) -> dict[str, Any]:
        with self._chain_lock:
            if not force and self._verify_cache is not None:
                c_height, c_head, c_ts, c_res = self._verify_cache
                row = self._db.execute("SELECT seq, hash FROM audit_rows ORDER BY seq DESC LIMIT 1").fetchone()
                cur_h = int(row[0]) if row else 0
                cur_head = str(row[1]) if row else GENESIS
                if cur_h == c_height and cur_head == c_head and (time.monotonic() - c_ts) < 30.0:
                    return dict(c_res)
            rows = self._db.execute("SELECT seq,event_id,payload,hash FROM audit_rows ORDER BY seq").fetchall()
            previous = GENESIS
            leaves_by_hour: dict[str, list[str]] = {}
            for expected_seq, (seq, event_id, payload, stored_hash) in enumerate(rows, 1):
                data = json.loads(payload)
                if seq != expected_seq or data.get("seq") != seq:
                    return {"valid": False, "event_id": event_id, "reason": "sequence_mismatch"}
                if data.get("prev_hash") != previous:
                    return {"valid": False, "event_id": event_id, "reason": "previous_hash_mismatch"}
                computed = _hash(previous + canonical_json(data))
                if computed != stored_hash:
                    return {"valid": False, "event_id": event_id, "reason": "hash_mismatch"}
                previous = stored_hash
                bucket = str(data.get("hour_bucket", ""))[:13]
                leaves_by_hour.setdefault(bucket, []).append(stored_hash)
            for bucket, leaves in leaves_by_hour.items():
                stored = self._db.execute("SELECT root,leaf_count FROM merkle_roots WHERE hour_bucket=?", (bucket,)).fetchone()
                if stored is None or stored[0] != _merkle_root(leaves) or stored[1] != len(leaves):
                    return {"valid": False, "event_id": None, "reason": "merkle_mismatch", "hour_bucket": bucket}
            res = {"valid": True, "height": len(rows), "head_hash": previous, "merkle_buckets": len(leaves_by_hour)}
            self._verify_cache = (len(rows), previous, time.monotonic(), res)
            return dict(res)

    def store_verdict(self, event_id: str, call_id: str, verdict: Mapping[str, Any]) -> None:
        encoded = canonical_json(verdict)
        with self._chain_lock:
            self._db.execute("INSERT OR IGNORE INTO event_verdicts(event_id,call_id,verdict_json) VALUES (?,?,?)",
                             (event_id, call_id, encoded))

    def get_event_verdict(self, event_id: str) -> tuple[str, dict[str, Any]] | None:
        with self._chain_lock:
            row = self._db.execute("SELECT call_id,verdict_json FROM event_verdicts WHERE event_id=?", (event_id,)).fetchone()
        return (row[0], json.loads(row[1])) if row else None

    def rows(self) -> list[dict[str, Any]]:
        with self._chain_lock:
            return [json.loads(row[0]) | {"hash": row[1]} for row in self._db.execute("SELECT payload,hash FROM audit_rows ORDER BY seq")]

    def close(self) -> None:
        with self._chain_lock:
            self._db.close()
