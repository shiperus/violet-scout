"""Tests for DB helpers: insert idempotency, complaint dedupe, run_log."""
import time

from collectors.base import Complaint, Snapshot


def _snap(source="steam", item="1"):
    return Snapshot(source=source, item_id=item, name="Game", domain="game",
                    category="Action", metric="rank", value=1.0,
                    url=None, captured_at=int(time.time()))


def test_snapshots_insert_once_and_dedupe(tmp_path):
    import db
    conn = db.connect(tmp_path / "t.db")
    db.init_db(conn)

    s = _snap()
    assert db.insert_snapshots(conn, [s]) == 1
    # Same (source, item, metric, time) → ignored.
    assert db.insert_snapshots(conn, [s]) == 0
    n = conn.execute("select count(*) from snapshot").fetchone()[0]
    assert n == 1


def test_complaints_dedupe_by_hash(tmp_path):
    import db
    conn = db.connect(tmp_path / "t.db")
    db.init_db(conn)

    ts = int(time.time())
    c = Complaint("gplay", "com.x", "I hate the subscription", 1, ts)
    assert db.insert_complaints(conn, [c]) == 1
    assert db.insert_complaints(conn, [c]) == 0  # identical text hash
    # Different text → new row.
    c2 = Complaint("gplay", "com.x", "It crashes every launch", 2, ts)
    assert db.insert_complaints(conn, [c2]) == 1
    assert conn.execute("select count(*) from complaint").fetchone()[0] == 2


def test_run_log_records_statuses(tmp_path):
    import db
    conn = db.connect(tmp_path / "t.db")
    db.init_db(conn)
    now = int(time.time())

    db.log_run(conn, "collect:steam", now, now + 1, "ok", 12)
    db.log_run(conn, "collect:gplay", now, now + 1, "partial", 8, "budget hit")
    db.log_run(conn, "collect:steam", now, now + 1, "failed", 0, "boom")

    rows = conn.execute("select job,status,rows_written,error from run_log "
                        "order by job").fetchall()
    assert [tuple(r) for r in rows] == [
        ("collect:gplay", "partial", 8, "budget hit"),
        ("collect:steam", "ok", 12, None),
        ("collect:steam", "failed", 0, "boom"),
    ]


def test_bad_status_rejected_by_check(tmp_path):
    import pytest

    import db
    conn = db.connect(tmp_path / "t.db")
    db.init_db(conn)
    with pytest.raises(Exception):
        db.log_run(conn, "collect:x", int(time.time()), int(time.time()),
                   "bogus", 0)


def test_create_idea_hangs_on_latest_report_and_marks_manual(tmp_path):
    import db
    conn = db.ensure_db(tmp_path / "t.db")
    assert conn.execute("select id from report").fetchone() is None

    for date in ("2026-12-01", "2026-12-08"):
        conn.execute("insert into report (report_date, summary_md, raw_json, created_at) "
                     "values (?, 's', '{}', 1)", (date,))
    conn.commit()

    idea_id = db.create_idea(conn, "My Idea", "game", "a pitch",
                             evidence=["steam:100"], mvp_weeks=2)
    row = conn.execute(
        "select source, status, domain, evidence, report_id, mvp_weeks "
        "from idea where id=?", (idea_id,)).fetchone()
    # hangs on the newest report (id 2 = 2026-12-08)
    assert row["report_id"] == 2
    assert row["source"] == "manual" and row["status"] == "new"
    assert row["domain"] == "game" and row["mvp_weeks"] == 2
    assert row["evidence"] == '["steam:100"]'


def test_create_idea_requires_a_report(tmp_path):
    import pytest

    import db
    conn = db.ensure_db(tmp_path / "t.db")  # no reports seeded
    with pytest.raises(RuntimeError):
        db.create_idea(conn, "orphan", "app", "nope")

def test_update_idea_mutates_manual_idea_incl_scores(tmp_path):
    import db
    conn = db.ensure_db(tmp_path / "t.db")
    conn.execute("insert into report (report_date, summary_md, raw_json, created_at) "
                 "values ('2026-12-08', 's', '{}', 1)")
    conn.commit()
    idea_id = db.create_idea(conn, "Before", "game", "old pitch", ["steam:1"])
    db.update_idea(conn, idea_id, title="After", domain="app", pitch="new pitch",
                   evidence=["gplay:com.x"], mvp_weeks=9,
                   score_demand=4, score_gap=2, score_feasibility=5)
    row = conn.execute(
        "select title, domain, pitch, evidence, mvp_weeks, "
        "score_demand, score_gap, score_feasibility from idea where id=?",
        (idea_id,)).fetchone()
    assert row["title"] == "After" and row["domain"] == "app"
    assert row["evidence"] == '["gplay:com.x"]' and row["mvp_weeks"] == 9
    assert (row["score_demand"], row["score_gap"], row["score_feasibility"]) == (4, 2, 5)


def test_update_idea_rejects_llm_or_missing(tmp_path):
    import pytest
    import db
    conn = db.ensure_db(tmp_path / "t.db")
    conn.execute("insert into report (report_date, summary_md, raw_json, created_at) "
                 "values ('2026-12-08', 's', '{}', 1)")
    rid = conn.execute("select id from report").fetchone()["id"]
    conn.execute("insert into idea (report_id, title, domain, pitch, evidence, status, source) "
                 "values (?, 'LLM idea', 'game', 'p', '[]', 'new', 'llm')", (rid,))
    conn.commit()
    llm_id = conn.execute("select id from idea").fetchone()["id"]
    with pytest.raises(ValueError):
        db.update_idea(conn, llm_id, title="nope", domain="game", pitch="p")
    with pytest.raises(ValueError):
        db.update_idea(conn, 9999, title="x", domain="game", pitch="p")
