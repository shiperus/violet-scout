"""Tests for schema migrations."""
import pytest
import sqlite3

import db


def _v1_conn(tmp_path):
    """A DB initialized to the base v1 schema (no migrations applied)."""
    conn = db.connect(tmp_path / "v1.db")
    db.init_db(conn)
    return conn


def test_v1_run_log_rejects_skipped(tmp_path):
    conn = _v1_conn(tmp_path)
    with pytest.raises(sqlite3.IntegrityError):
        db.log_run(conn, "collect:steam", 1, 2, "skipped")
    conn.close()


def test_migration_applies_v2_and_preserves_rows(tmp_path):
    conn = _v1_conn(tmp_path)
    # seed a run_log row in the v1 table (must survive the rebuild)
    db.log_run(conn, "collect:steam", 1000, 1001, "ok", 5)
    n_before = conn.execute("SELECT COUNT(*) FROM run_log").fetchone()[0]

    db.migrate(conn)

    # run_log now accepts 'skipped'
    db.log_run(conn, "collect:reddit", 1002, 1003, "skipped", 0, "no creds")
    n_after = conn.execute("SELECT COUNT(*) FROM run_log").fetchone()[0]
    assert n_after == n_before + 1  # old row preserved, new skipped row added
    assert conn.execute(
        "SELECT status FROM run_log WHERE status='skipped'").fetchone()[0] == "skipped"

    # new v2 schema objects exist
    assert conn.execute(
        "SELECT name FROM sqlite_master WHERE name='steam_watchlist'").fetchone()
    idea_cols = {r["name"] for r in
                 conn.execute("PRAGMA table_info(idea)").fetchall()}
    assert {"rank", "score_reasons"} <= idea_cols

    # migration is recorded once
    assert conn.execute(
        "SELECT version FROM schema_version").fetchall()[0]["version"] == 2
    conn.close()


def test_migration_applies_v3(tmp_path):
    conn = _v1_conn(tmp_path)
    db.migrate(conn)
    assert conn.execute("SELECT version FROM schema_version").fetchall()[-1]["version"] == 7
    assert {"doc_job", "idea_doc", "idea_note"} <= {r["name"] for r in
        conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert {"html"} <= {r["name"] for r in conn.execute("PRAGMA table_info(idea_doc)").fetchall()}
    # v5: idea.source (origin tag, backfilled 'llm')
    idea_cols = {r["name"] for r in conn.execute("PRAGMA table_info(idea)").fetchall()}
    assert "source" in idea_cols
    # v6: idea.status accepts 'done' + finish-capture columns
    assert {"product_url", "completed_at", "shipped_note"} <= idea_cols
    # v7: per-idea note column + versioned idea_note table
    assert "note" in idea_cols
    assert {r["name"] for r in conn.execute("PRAGMA table_info(idea_note)").fetchall()} >= \
        {"idea_id", "version", "note", "created_at"}
    conn.execute("INSERT INTO report (report_date, summary_md, raw_json, created_at) "
                 "VALUES ('2026-01-01', 's', '{}', 1)")
    conn.execute("INSERT INTO idea (report_id, title, domain, pitch, evidence, status) "
                 "VALUES (1, 't', 'game', 'p', '[]', 'done')")
    conn.close()


def test_migration_is_idempotent(tmp_path):
    conn = _v1_conn(tmp_path)
    db.migrate(conn)
    db.migrate(conn)  # second run must be a no-op
    assert conn.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0] == 6
    conn.close()
