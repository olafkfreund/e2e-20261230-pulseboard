"""SQLite-backed persistence for monitors, checks and incidents."""

from __future__ import annotations

import os
import sqlite3
import threading
from typing import Any

from pulseboard.timeutil import utcnow_iso

_SCHEMA = """
CREATE TABLE IF NOT EXISTS monitors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL UNIQUE,
    url TEXT NOT NULL,
    interval_seconds INTEGER NOT NULL,
    timeout_seconds INTEGER NOT NULL,
    paused INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL DEFAULT 'unknown',
    last_checked_at TEXT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    monitor_id INTEGER NOT NULL REFERENCES monitors(id) ON DELETE CASCADE,
    at TEXT NOT NULL,
    ok INTEGER NOT NULL,
    status_code INTEGER NULL,
    duration_ms INTEGER NOT NULL,
    error TEXT NULL
);
CREATE INDEX IF NOT EXISTS idx_checks_monitor_id ON checks(monitor_id, id);
CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    monitor_id INTEGER NOT NULL REFERENCES monitors(id) ON DELETE CASCADE,
    started_at TEXT NOT NULL,
    ended_at TEXT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_incidents_one_open
    ON incidents(monitor_id) WHERE ended_at IS NULL;
"""

_MONITOR_COLS = (
    "id, name, url, interval_seconds, timeout_seconds, paused, state, last_checked_at"
)


class DuplicateNameError(Exception):
    """Raised when a monitor name already exists (ignoring case and outer spaces)."""


def _name_key(name: str) -> str:
    return name.strip().casefold()


def _monitor(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "url": row["url"],
        "interval_seconds": row["interval_seconds"],
        "timeout_seconds": row["timeout_seconds"],
        "paused": bool(row["paused"]),
        "state": row["state"],
        "last_checked_at": row["last_checked_at"],
    }


def _check(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "monitor_id": row["monitor_id"],
        "at": row["at"],
        "ok": bool(row["ok"]),
        "status_code": row["status_code"],
        "duration_ms": row["duration_ms"],
        "error": row["error"],
    }


def _incident(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "monitor_id": row["monitor_id"],
        "started_at": row["started_at"],
        "ended_at": row["ended_at"],
    }


class Repository:
    """Thread-safe repository over a single SQLite connection."""

    def __init__(self, path: str) -> None:
        directory = os.path.dirname(os.path.abspath(path))
        os.makedirs(directory, exist_ok=True)
        self._lock = threading.Lock()
        # isolation_level=None: autocommit; transactions are managed explicitly.
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(_SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -- internal helpers (caller must hold the lock) --------------------------

    def _get_monitor(self, monitor_id: int) -> dict[str, Any] | None:
        row = self._conn.execute(
            f"SELECT {_MONITOR_COLS} FROM monitors WHERE id = ?", (monitor_id,)
        ).fetchone()
        return _monitor(row) if row else None

    # -- monitors --------------------------------------------------------------

    def create_monitor(
        self, name: str, url: str, interval: int, timeout: int
    ) -> dict[str, Any]:
        clean = name.strip()
        with self._lock:
            try:
                cur = self._conn.execute(
                    "INSERT INTO monitors (name, name_key, url, interval_seconds,"
                    " timeout_seconds, paused, state, last_checked_at, created_at)"
                    " VALUES (?, ?, ?, ?, ?, 0, 'unknown', NULL, ?)",
                    (clean, _name_key(name), url, interval, timeout, utcnow_iso()),
                )
            except sqlite3.IntegrityError as exc:
                raise DuplicateNameError(clean) from exc
            monitor = self._get_monitor(cur.lastrowid)
        assert monitor is not None
        return monitor

    def list_monitors(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(f"SELECT {_MONITOR_COLS} FROM monitors").fetchall()
        monitors = [_monitor(r) for r in rows]
        monitors.sort(key=lambda m: (m["name"].casefold(), m["id"]))
        return monitors

    def get_monitor(self, monitor_id: int) -> dict[str, Any] | None:
        with self._lock:
            return self._get_monitor(monitor_id)

    def delete_monitor(self, monitor_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM monitors WHERE id = ?", (monitor_id,))
            return cur.rowcount > 0

    def set_paused(self, monitor_id: int, paused: bool) -> dict[str, Any] | None:
        with self._lock:
            self._conn.execute(
                "UPDATE monitors SET paused = ? WHERE id = ?", (int(paused), monitor_id)
            )
            return self._get_monitor(monitor_id)

    # -- checks & incidents ----------------------------------------------------

    def list_checks(self, monitor_id: int, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM checks WHERE monitor_id = ? ORDER BY id DESC LIMIT ?",
                (monitor_id, limit),
            ).fetchall()
        return [_check(r) for r in rows]

    def list_incidents(self, open_only: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM incidents"
        if open_only:
            sql += " WHERE ended_at IS NULL"
        sql += " ORDER BY started_at DESC, id DESC"
        with self._lock:
            rows = self._conn.execute(sql).fetchall()
        return [_incident(r) for r in rows]

    def summary(self) -> dict[str, int]:
        with self._lock:
            rows = self._conn.execute("SELECT paused, state FROM monitors").fetchall()
        result = {"total": len(rows), "up": 0, "down": 0, "unknown": 0, "paused": 0}
        for row in rows:
            if row["paused"]:
                result["paused"] += 1
            elif row["state"] in ("up", "down"):
                result[row["state"]] += 1
            else:
                result["unknown"] += 1
        return result

    def record_check(
        self,
        monitor_id: int,
        at: str,
        ok: bool,
        status_code: int | None,
        duration_ms: int,
        error: str | None,
    ) -> dict[str, Any] | None:
        """Store a check result and update state/incidents atomically.

        Returns the stored check, or None when the monitor no longer exists.
        """
        with self._lock:
            conn = self._conn
            conn.execute("BEGIN IMMEDIATE")
            try:
                exists = conn.execute(
                    "SELECT 1 FROM monitors WHERE id = ?", (monitor_id,)
                ).fetchone()
                if not exists:
                    conn.execute("ROLLBACK")
                    return None
                previous = conn.execute(
                    "SELECT at, ok FROM checks WHERE monitor_id = ? ORDER BY id DESC LIMIT 1",
                    (monitor_id,),
                ).fetchone()
                cur = conn.execute(
                    "INSERT INTO checks (monitor_id, at, ok, status_code, duration_ms, error)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (monitor_id, at, int(bool(ok)), status_code, duration_ms, error),
                )
                check_id = cur.lastrowid
                if ok:
                    conn.execute(
                        "UPDATE monitors SET last_checked_at = ?, state = 'up' WHERE id = ?",
                        (at, monitor_id),
                    )
                    conn.execute(
                        "UPDATE incidents SET ended_at = ?"
                        " WHERE monitor_id = ? AND ended_at IS NULL",
                        (at, monitor_id),
                    )
                elif previous is not None and not previous["ok"]:
                    conn.execute(
                        "UPDATE monitors SET last_checked_at = ?, state = 'down' WHERE id = ?",
                        (at, monitor_id),
                    )
                    conn.execute(
                        "INSERT INTO incidents (monitor_id, started_at, ended_at)"
                        " SELECT ?, ?, NULL WHERE NOT EXISTS ("
                        "  SELECT 1 FROM incidents WHERE monitor_id = ? AND ended_at IS NULL)",
                        (monitor_id, previous["at"], monitor_id),
                    )
                else:
                    conn.execute(
                        "UPDATE monitors SET last_checked_at = ? WHERE id = ?",
                        (at, monitor_id),
                    )
                row = conn.execute("SELECT * FROM checks WHERE id = ?", (check_id,)).fetchone()
                conn.execute("COMMIT")
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
        return _check(row)
