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


def _push_merkle_leaf(stack: list[tuple[int, str]], leaf: str) -> None:
    """Push one leaf onto an incremental Merkle frontier stack.

    The stack holds one complete subtree hash per set bit of the leaf count, so
    an append costs O(log n) hash operations instead of re-reading the bucket.
    """

    level, node = 0, leaf
    while stack and stack[-1][0] == level:
        _, left = stack.pop()
        node = _hash(left + node)
        level += 1
    stack.append((level, node))


def _root_from_stack(stack: list[tuple[int, str]]) -> str:
    """Compute the duplicate-last Merkle root from a frontier stack."""

    if not stack:
        return GENESIS
    level, node = stack[-1]
    for left_level, left in reversed(stack[:-1]):
        while level < left_level:
            node = _hash(node + node)
            level += 1
        node = _hash(left + node)
        level += 1
    return node


def _hour_bucket_of(data: Mapping[str, Any]) -> str:
    bucket = str(data.get("hour_bucket") or "")
    if len(bucket) >= 13:
        return bucket[:13]
    ts = str(data.get("ts") or "")
    return ts[:13]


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
        self._merkle_stacks: dict[str, list[tuple[int, str]]] = {}
        self._merkle_counts: dict[str, int] = {}
        self._merkle_last_seq: dict[str, int] = {}
        self._migrate_hour_buckets()

    def _migrate_hour_buckets(self) -> None:
        """Backfill ``hour_bucket`` for rows written before the column existed.

        Old payloads are left byte-for-byte intact so their chain hashes keep
        verifying; only the indexed column is repaired from the row timestamp.
        """

        rows = self._db.execute(
            "SELECT seq, hour_bucket, payload FROM audit_rows "
            "WHERE hour_bucket IS NULL OR hour_bucket='' OR length(hour_bucket) < 13"
        ).fetchall()
        for seq, bucket, payload in rows:
            try:
                data = json.loads(payload)
            except (TypeError, ValueError):
                continue
            existing = str(bucket or "")
            derived = existing[:13] if len(existing) >= 13 else _hour_bucket_of(data)
            if derived:
                self._db.execute("UPDATE audit_rows SET hour_bucket=? WHERE seq=?", (derived, seq))

    def append(self, fields: Mapping[str, Any]) -> AuditRow:
        """Append one redacted row. Returns the existing row on event_id replay."""
        with self._chain_lock:
            event_id = str(fields["event_id"])
            existing = self._db.execute("SELECT payload, hash FROM audit_rows WHERE event_id=?", (event_id,)).fetchone()
            if existing:
                data = json.loads(existing[0]); data["hash"] = existing[1]
                if not data.get("hour_bucket"):
                    # Legacy payloads predate the column; derive it for the
                    # returned object without rewriting the hashed payload.
                    data["hour_bucket"] = str(data.get("ts") or "")[:13]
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
                self._update_merkle(row.hour_bucket[:13], digest, seq)
                self._db.execute("COMMIT")
                self._verify_cache = None
            except Exception:
                self._db.execute("ROLLBACK")
                raise
            return row

    def _update_merkle(self, hour_bucket: str, new_hash: str, seq: int) -> None:
        """Update one bucket's root incrementally (O(log n) per append)."""

        bucket = hour_bucket[:13]
        stack = self._merkle_stacks.get(bucket)
        if stack is None or self._merkle_last_seq.get(bucket, 0) + 1 != seq:
            # First append in this process, or another writer advanced the
            # bucket since this frontier was built: rebuild from the chain.
            stack = []
            rows = self._db.execute(
                "SELECT seq, hash FROM audit_rows WHERE hour_bucket=? ORDER BY seq", (bucket,)
            ).fetchall()
            for (_, leaf) in rows:
                _push_merkle_leaf(stack, str(leaf))
            self._merkle_stacks[bucket] = stack
            self._merkle_counts[bucket] = len(rows)
            self._merkle_last_seq[bucket] = int(rows[-1][0]) if rows else 0
        else:
            _push_merkle_leaf(stack, new_hash)
            self._merkle_counts[bucket] = self._merkle_counts.get(bucket, 0) + 1
            self._merkle_last_seq[bucket] = seq
        root = _root_from_stack(stack)
        self._db.execute(
            "INSERT INTO merkle_roots VALUES (?, ?, ?) "
            "ON CONFLICT(hour_bucket) DO UPDATE SET root=excluded.root, leaf_count=excluded.leaf_count",
            (bucket, root, self._merkle_counts[bucket]),
        )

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
                bucket = _hour_bucket_of(data) or "unknown"
                leaves_by_hour.setdefault(bucket, []).append(stored_hash)
            for bucket, leaves in leaves_by_hour.items():
                stored = self._db.execute("SELECT root,leaf_count FROM merkle_roots WHERE hour_bucket=?", (bucket,)).fetchone()
                computed_root = _merkle_root(leaves)
                if stored is None or stored[1] < len(leaves):
                    # Migration or a bucket refreshed by an older writer: rebuild
                    # the derived root from the already-verified chain.
                    self._db.execute(
                        "INSERT INTO merkle_roots VALUES (?, ?, ?) "
                        "ON CONFLICT(hour_bucket) DO UPDATE SET root=excluded.root, leaf_count=excluded.leaf_count",
                        (bucket, computed_root, len(leaves)),
                    )
                    self._merkle_stacks.pop(bucket, None)
                    self._merkle_counts.pop(bucket, None)
                    self._merkle_last_seq.pop(bucket, None)
                    continue
                if stored[1] != len(leaves) or stored[0] != computed_root:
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
