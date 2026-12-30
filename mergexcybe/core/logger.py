"""SQLite-backed action logging for MergeXcybe."""
from __future__ import annotations

import hashlib
import os
import sqlite3
import time
from pathlib import Path

DB_PATH = Path(os.environ.get("MERGEXCYBE_HOME", "/opt/mergexcybe")) / "logs" / "mergexcybe.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp REAL NOT NULL,
    action TEXT NOT NULL,
    target TEXT NOT NULL,
    status TEXT NOT NULL,
    exit_code INTEGER,
    duration REAL
);
"""


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.execute(_SCHEMA)
    return conn


def log_action(action: str, target: str, status: str, exit_code: int, duration: float = 0.0) -> None:
    try:
        with _connect() as conn:
            conn.execute(
                "INSERT INTO actions (timestamp, action, target, status, exit_code, duration) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (time.time(), action, target, status, exit_code, duration),
            )
    except (sqlite3.Error, OSError) as exc:
        # OSError covers an unwritable/missing log directory (e.g. /opt/mergexcybe
        # for a non-root user). Auditing is best-effort: it must never abort a run
        # or discard the tool's output.
        print(f"[mergexcybe][warn] could not write log entry: {exc}")


def hash_output(text: str) -> str:
    """Used so logs can record that output existed without storing raw contents."""
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()
