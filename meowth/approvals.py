"""Owner approvals for orders, stored in their own SQLite file.

An approval is pending until the owner approves or denies it (exactly once) or until it is older
than ttl_seconds, when it reads as expired. An approved approval can be consumed exactly once;
the engine consumes it immediately before it sends the order.
"""

from __future__ import annotations

import json
import math
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .util import parse_ts, utc_now

_SCHEMA = """
CREATE TABLE IF NOT EXISTS approvals (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    order_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    decided_at TEXT,
    decided_by TEXT,
    consumed INTEGER NOT NULL DEFAULT 0,
    consumed_at TEXT
);
"""


def _when(now: str | None) -> datetime:
    return utc_now() if now is None else parse_ts(now)


class ApprovalStore:
    """Pending, approved, denied and expired order approvals."""

    def __init__(self, db_path: str | os.PathLike, ttl_seconds: int = 86400) -> None:
        if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, (int, float)):
            raise ValueError("ttl_seconds must be a number of seconds")
        if not math.isfinite(ttl_seconds) or ttl_seconds < 0:
            raise ValueError("ttl_seconds must be a finite number of zero or more")
        self.ttl_seconds = ttl_seconds
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), timeout=30.0, isolation_level=None, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=FULL")
        self._conn.executescript(_SCHEMA)

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:  # pragma: no cover
                pass

    # ------------------------------------------------------------------ helpers

    def _expired(self, created_at: str, at: datetime) -> bool:
        return (at - parse_ts(created_at)).total_seconds() > self.ttl_seconds

    def _to_dict(self, row: sqlite3.Row, at: datetime) -> dict:
        status = row["status"]
        if status == "pending" and self._expired(row["created_at"], at):
            status = "expired"
        expires = parse_ts(row["created_at"]) + timedelta(seconds=float(self.ttl_seconds))
        return {
            "id": row["id"],
            "status": status,
            "order": json.loads(row["order_json"]),
            "created_at": row["created_at"],
            "expires_at": expires.isoformat(),
            "decided_at": row["decided_at"],
            "decided_by": row["decided_by"],
            "consumed": bool(row["consumed"]),
        }

    def _row(self, approval_id: Any) -> sqlite3.Row | None:
        if not isinstance(approval_id, str) or not approval_id:
            return None
        return self._conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()

    def _decide(self, approval_id: str, by: str, now: str | None, status: str) -> bool:
        if not isinstance(by, str) or not by.strip():
            raise ValueError("by must name who decided (a non-empty string)")
        at = _when(now)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._row(approval_id)
                decided = False
                if row is not None and row["status"] == "pending" and not self._expired(row["created_at"], at):
                    cursor = self._conn.execute(
                        "UPDATE approvals SET status = ?, decided_at = ?, decided_by = ? WHERE id = ? AND status = 'pending'",
                        (status, at.isoformat(), by.strip(), approval_id),
                    )
                    decided = cursor.rowcount == 1
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")
        return decided

    # ------------------------------------------------------------------ public API

    def request(self, order: dict, now: str | None = None) -> str:
        """Create a pending approval for `order` and return its id."""
        if not isinstance(order, dict):
            raise ValueError("order must be a dict")
        try:
            payload = json.dumps(order, sort_keys=True, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"order must be JSON-serialisable with finite numbers: {exc}") from exc
        approval_id = uuid.uuid4().hex
        created = _when(now).isoformat()
        with self._lock:
            self._conn.execute(
                "INSERT INTO approvals (id, created_at, order_json) VALUES (?, ?, ?)", (approval_id, created, payload)
            )
        return approval_id

    def approve(self, approval_id: str, by: str, now: str | None = None) -> bool:
        """Approve a pending approval. True once; False when already decided, expired or unknown."""
        return self._decide(approval_id, by, now, "approved")

    def deny(self, approval_id: str, by: str, now: str | None = None) -> bool:
        """Deny a pending approval. True once; False when already decided, expired or unknown."""
        return self._decide(approval_id, by, now, "denied")

    def get(self, approval_id: str, now: str | None = None) -> dict:
        """The approval with status pending, approved, denied or expired. KeyError when unknown."""
        at = _when(now)
        with self._lock:
            row = self._row(approval_id)
        if row is None:
            raise KeyError(approval_id)
        return self._to_dict(row, at)

    def pending(self, now: str | None = None) -> list:
        """Approvals still waiting for a decision, oldest first."""
        return [item for item in self.all(now) if item["status"] == "pending"]

    def all(self, now: str | None = None) -> list:
        """Every approval, oldest first, with its status as of `now`."""
        at = _when(now)
        with self._lock:
            rows = self._conn.execute("SELECT * FROM approvals ORDER BY created_at, rowid").fetchall()
        return [self._to_dict(row, at) for row in rows]

    def consume(self, approval_id: str) -> bool:
        """Use up an approved approval. True exactly once; False otherwise."""
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE approvals SET consumed = 1, consumed_at = ? WHERE id = ? AND status = 'approved' AND consumed = 0",
                (utc_now().isoformat(), approval_id if isinstance(approval_id, str) else ""),
            )
            return cursor.rowcount == 1
