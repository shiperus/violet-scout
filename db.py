"""SQLite (WAL) access shared by collectors, the weekly skill, and the dashboard.

The schema file is the source of truth; init_db() is idempotent. Timestamps
are Unix seconds (UTC).
"""
from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

from collectors.base import Complaint, Snapshot

import config


def connect(db_path: str | Path | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path if db_path is not None else config.DB_PATH))
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.row_factory = sqlite3.Row
    return conn


def init_db(conn: sqlite3.Connection, schema_path: str | Path | None = None) -> None:
    conn.executescript(Path(schema_path if schema_path is not None else config.SCHEMA_PATH).read_text())
    conn.commit()


def insert_snapshots(conn: sqlite3.Connection, snapshots: list[Snapshot]) -> int:
    if not snapshots:
        return 0
    rows = [
        (s.source, s.item_id, s.name, s.domain, s.category, s.metric,
         s.value, s.url, s.captured_at)
        for s in snapshots
    ]
    cur = conn.executemany(
        """INSERT OR IGNORE INTO snapshot
           (source, item_id, name, domain, category, metric, value, url, captured_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        rows,
    )
    conn.commit()
    return cur.rowcount


def _complaint_hash(source: str, item_id: str, text: str) -> str:
    return hashlib.sha256(f"{source}:{item_id}:{text}".encode()).hexdigest()


def insert_complaints(conn: sqlite3.Connection, complaints: list[Complaint]) -> int:
    if not complaints:
        return 0
    rows = [
        (c.source, c.item_id, c.text, _complaint_hash(c.source, c.item_id, c.text),
         c.rating, c.captured_at)
        for c in complaints
    ]
    cur = conn.executemany(
        """INSERT OR IGNORE INTO complaint (source, item_id, text, text_hash, rating, captured_at)
           VALUES (?,?,?,?,?,?)""",
        rows,
    )
    conn.commit()
    return cur.rowcount


def log_run(conn: sqlite3.Connection, job: str, started_at: int, finished_at: int,
            status: str, rows_written: int = 0, error: str | None = None) -> None:
    """Append a run_log row. Job is e.g. 'collect:steam' or 'scout:weekly'.
    Status is one of ok|partial|failed (validated by the CHECK constraint)."""
    conn.execute(
        """INSERT INTO run_log (job, started_at, finished_at, status, rows_written, error)
           VALUES (?,?,?,?,?,?)""",
        (job, started_at, finished_at, status, rows_written, error),
    )
    conn.commit()


def ensure_db(db_path: str | Path | None = None) -> sqlite3.Connection:
    """Open (creating if needed) and initialize the schema. Convenience for
    entry points and tests."""
    path = Path(db_path if db_path is not None else config.DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path)
    init_db(conn)
    return conn