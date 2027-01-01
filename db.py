"""SQLite (WAL) access shared by collectors, the weekly skill, and the dashboard.

The schema file is the source of truth; init_db() is idempotent. Timestamps
are Unix seconds (UTC).
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from pathlib import Path

from collectors.base import Complaint, Snapshot

import config


def connect(db_path: str | Path | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path if db_path is not None else config.DB_PATH),
                           check_same_thread=False)
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.row_factory = sqlite3.Row
    return conn


def init_db(conn: sqlite3.Connection, schema_path: str | Path | None = None) -> None:
    conn.executescript(Path(schema_path if schema_path is not None else config.SCHEMA_PATH).read_text())
    conn.commit()


def migrate(conn: sqlite3.Connection) -> None:
    """Apply pending migrations from schema/migrations/*.sql.

    Tracked by a `schema_version` table (migrations are versioned by the leading
    integer of the filename). Runs once per version; never re-applies. Safe to
    call on every connection open (no-op once current).
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_version "
        "(version INTEGER PRIMARY KEY, applied_at INTEGER NOT NULL)")
    applied = {r[0] for r in conn.execute("SELECT version FROM schema_version").fetchall()}
    mig_dir = Path(config.SCHEMA_PATH).parent / "migrations"
    if not mig_dir.is_dir():
        return
    for f in sorted(mig_dir.glob("*.sql")):
        try:
            version = int(f.name.split("_")[0])
        except ValueError:
            continue
        if version in applied:
            continue
        conn.executescript(f.read_text())
        conn.execute(
            "INSERT INTO schema_version (version, applied_at) VALUES (?,?)",
            (version, int(time.time())))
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


def sync_steam_watchlist(conn: sqlite3.Connection, pinned_tags: list[str],
                         seen_tags: list[str], ttl_days: int, now: int) -> list[str]:
    """Maintain the steam_watchlist and return the tags to track (active).

    * Pinned tags always exist & stay active (source='pinned').
    * Tags newly seen this run (e.g. from top sellers' appdetails) are inserted
      with source='discovered'.
    * last_seen is bumped to now for pinned + seen tags.
    * A discovered tag is deactivated (active=0, kept for history) once its
      last_seen is older than ttl_days.
    Returns the currently-active tag names (lowercased).
    """
    pinned = {t.lower() for t in pinned_tags}
    seen = {t.lower() for t in seen_tags}
    for t in pinned:
        conn.execute(
            "INSERT OR IGNORE INTO steam_watchlist "
            "(tag, source, first_seen, last_seen, active) VALUES (?, 'pinned', ?, ?, 1)",
            (t, now, now))
        conn.execute("UPDATE steam_watchlist SET last_seen=? WHERE tag=?", (now, t))
    for t in seen - pinned:
        conn.execute(
            "INSERT OR IGNORE INTO steam_watchlist "
            "(tag, source, first_seen, last_seen, active) VALUES (?, 'discovered', ?, ?, 1)",
            (t, now, now))
        conn.execute("UPDATE steam_watchlist SET last_seen=? WHERE tag=?", (now, t))
    conn.execute(
        "UPDATE steam_watchlist SET active=0 "
        "WHERE source='discovered' AND active=1 AND last_seen < ?",
        (now - ttl_days * 86400,))
    conn.commit()
    return [r["tag"] for r in
            conn.execute("SELECT tag FROM steam_watchlist WHERE active=1").fetchall()]


def enqueue_doc_job(conn, idea_id: int, kind: str = "generate") -> bool:
    """Insert a queued spec-generation job for idea_id unless one is already
    queued or running (atomic). Returns True if a row was inserted."""
    cur = conn.execute(
        """INSERT INTO doc_job (idea_id, kind, status, requested_at)
           SELECT ?, ?, 'queued', ?
           WHERE NOT EXISTS (
             SELECT 1 FROM doc_job
             WHERE idea_id = ? AND status IN ('queued','running'))""",
        (idea_id, kind, int(time.time()), idea_id))
    return cur.rowcount > 0


def log_run(conn: sqlite3.Connection, job: str, started_at: int, finished_at: int,
            status: str, rows_written: int = 0, error: str | None = None) -> None:
    """Append a run_log row. Job is e.g. 'collect:steam' or 'scout:weekly'.
    Status is one of ok|partial|failed|skipped (validated by the CHECK)."""
    conn.execute(
        """INSERT INTO run_log (job, started_at, finished_at, status, rows_written, error)
           VALUES (?,?,?,?,?,?)""",
        (job, started_at, finished_at, status, rows_written, error),
    )
    conn.commit()


def save_note(conn: sqlite3.Connection, idea_id: int, note: str) -> int:
    """Set idea.note (replace) and append a versioned row to idea_note so the
    note history is preserved (mirrors idea_doc versioning). No-op when note is
    empty. Returns the new version number."""
    note = (note or "").strip()
    if not note:
        return 0
    conn.execute("UPDATE idea SET note = ? WHERE id = ?", (note, idea_id))
    version = conn.execute(
        "SELECT COALESCE(MAX(version), 0) FROM idea_note WHERE idea_id = ?",
        (idea_id,)).fetchone()[0] + 1
    conn.execute(
        "INSERT INTO idea_note (idea_id, version, note, created_at) VALUES (?,?,?,?)",
        (idea_id, version, note, int(time.time())))
    conn.commit()
    return version


def create_idea(conn: sqlite3.Connection, title: str, domain: str, pitch: str,
                evidence: list[str] | None = None, mvp_weeks: int | None = None,
                status: str = "new") -> int:
    """Insert a user-submitted idea (source='manual'), hanging it on the most
    recent report. Returns the new idea's id. Raises RuntimeError if there is
    no report yet (an idea row requires a report_id FK)."""
    row = conn.execute("SELECT id FROM report ORDER BY id DESC LIMIT 1").fetchone()
    if not row:
        raise RuntimeError("cannot create an idea with no report in the database")
    cur = conn.execute(
        "INSERT INTO idea (report_id, title, domain, pitch, evidence, mvp_weeks, status, source) "
        "VALUES (?,?,?,?,?,?,?,'manual')",
        (row["id"], title, domain, pitch, json.dumps(evidence or []), mvp_weeks, status))
    conn.commit()
    idea_id = cur.lastrowid
    if idea_id is None:
        raise RuntimeError("idea insert failed")
    return idea_id


def update_idea(conn: sqlite3.Connection, idea_id: int, *, title: str, domain: str,
                pitch: str, evidence: list[str] | None = None,
                mvp_weeks: int | None = None,
                score_demand: int | None = None, score_gap: int | None = None,
                score_feasibility: int | None = None) -> None:
    """Update a *manual* (user-authored) idea's editable fields + optional
    scores. Raises ValueError if the idea isn't found or isn't manual (LLM
    ideas are locked — their fields are derived from the weekly report)."""
    row = conn.execute(
        "SELECT id FROM idea WHERE id=? AND source='manual'", (idea_id,)).fetchone()
    if not row:
        raise ValueError("only manual ideas are editable")
    conn.execute(
        """UPDATE idea SET title=?, domain=?, pitch=?, evidence=?,
            mvp_weeks=?, score_demand=?, score_gap=?, score_feasibility=?
           WHERE id=?""",
        (title, domain, pitch, json.dumps(evidence or []), mvp_weeks,
         score_demand, score_gap, score_feasibility, idea_id))
    conn.commit()


def mark_idea_done(conn: sqlite3.Connection, idea_id: int, *,
                   product_url: str | None = None,
                   completed_at: str | None = None,
                   shipped_note: str | None = None) -> None:
    """Mark ANY idea (any source, any prior status) as done, capturing the
    finish info. Raises ValueError if the idea isn't found."""
    row = conn.execute("SELECT id FROM idea WHERE id=?", (idea_id,)).fetchone()
    if not row:
        raise ValueError("idea not found")
    conn.execute(
        "INSERT INTO feedback (idea_id, status, note, created_at) VALUES (?,?,?,?)",
        (idea_id, "done", shipped_note or None, int(time.time())))
    conn.execute(
        """UPDATE idea SET status='done', product_url=?, completed_at=?, shipped_note=?
           WHERE id=?""",
        (product_url, completed_at, shipped_note, idea_id))
    conn.commit()


def reopen_idea(conn: sqlite3.Connection, idea_id: int) -> None:
    """Move a done idea back to building so work can resume. Does NOT enqueue
    a spec job (the spec already exists from the first Building pass). Raises
    ValueError if the idea isn't found or isn't done."""
    row = conn.execute(
        "SELECT id FROM idea WHERE id=? AND status='done'", (idea_id,)).fetchone()
    if not row:
        raise ValueError("idea not found or not done")
    conn.execute(
        "INSERT INTO feedback (idea_id, status, note, created_at) VALUES (?,?,?,?)",
        (idea_id, "building", "reopened from done", int(time.time())))
    conn.execute("UPDATE idea SET status='building' WHERE id=?", (idea_id,))
    conn.commit()


def ensure_db(db_path: str | Path | None = None) -> sqlite3.Connection:
    """Open (creating if needed), initialize the base schema, and apply any
    pending migrations. Convenience for entry points and tests."""
    path = Path(db_path if db_path is not None else config.DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path)
    init_db(conn)
    migrate(conn)
    return conn