"""SQLite-backed borrower state for cross-call contact limits and preferences."""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from threading import RLock
from typing import Any


class BorrowerStateStore:
    """Persist only operational state; callers should use pseudonymous borrower IDs."""
    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()
        self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.execute("CREATE TABLE IF NOT EXISTS borrower_state (borrower_id TEXT PRIMARY KEY, state_json TEXT NOT NULL, updated_at TEXT NOT NULL)")

    def get(self, borrower_id: str) -> dict[str, Any]:
        if not borrower_id:
            raise ValueError("borrower_id is required")
        with self._lock:
            row = self._db.execute("SELECT state_json FROM borrower_state WHERE borrower_id=?", (borrower_id,)).fetchone()
        if row is None:
            return {"attempts_by_day": {}, "no_contact_windows": [], "dnd": False, "grievance_lodged": False}
        return json.loads(row[0])

    def put(self, borrower_id: str, state: dict[str, Any]) -> None:
        if not borrower_id:
            raise ValueError("borrower_id is required")
        safe = json.dumps(state, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
        with self._lock:
            self._db.execute("INSERT INTO borrower_state VALUES (?, ?, ?) ON CONFLICT(borrower_id) DO UPDATE SET state_json=excluded.state_json, updated_at=excluded.updated_at",
                             (borrower_id, safe, datetime.now().astimezone().isoformat()))

    @staticmethod
    def prune_attempts(state: dict[str, Any], today: date | str, keep_days: int = 7) -> None:
        ref = today if isinstance(today, date) else date.fromisoformat(str(today))
        cutoff = (ref - timedelta(days=keep_days)).isoformat()
        attempts = state.get("attempts_by_day")
        if isinstance(attempts, dict):
            state["attempts_by_day"] = {k: v for k, v in attempts.items() if str(k) >= cutoff}

    def record_attempt(self, borrower_id: str, day: date | str | None = None) -> int:
        day_key = day.isoformat() if isinstance(day, date) else (str(day) if day else date.today().isoformat())
        with self._lock:
            state = self.get(borrower_id)
            self.prune_attempts(state, day_key)
            attempts = state.setdefault("attempts_by_day", {})
            attempts[day_key] = int(attempts.get(day_key, 0)) + 1
            self.put(borrower_id, state)
            return attempts[day_key]

    def set_preferences(self, borrower_id: str, *, no_contact_windows: list[str] | None = None,
                        dnd: bool | None = None, grievance_lodged: bool | None = None) -> dict[str, Any]:
        with self._lock:
            state = self.get(borrower_id)
            if no_contact_windows is not None:
                state["no_contact_windows"] = list(no_contact_windows)
            if dnd is not None:
                state["dnd"] = bool(dnd)
            if grievance_lodged is not None:
                state["grievance_lodged"] = bool(grievance_lodged)
            self.put(borrower_id, state)
            return state

    def close(self) -> None:
        with self._lock:
            self._db.close()
