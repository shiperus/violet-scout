"""Offline tests for the v3 spec dispatcher (bin/spec_dispatch.py)."""
import time

import config
import db
from bin import spec_dispatch as sd


def _seed(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "d.db"))
    conn = db.ensure_db()
    cur = conn.execute(
        "insert into report (report_date, summary_md, raw_json, created_at) "
        "values ('2026-12-07', 's', '{}', ?)", (int(time.time()),))
    rid = cur.lastrowid
    cur = conn.execute(
        "insert into idea (report_id, title, domain, pitch, evidence, status) "
        "values (?, 'Idea', 'game', 'p', '[]', 'building')", (rid,))
    iid = cur.lastrowid
    conn.commit()
    conn.close()
    return iid


def _queue(conn, iid, requested_at):
    conn.execute(
        "insert into doc_job (idea_id, kind, status, requested_at) "
        "values (?, 'generate', 'queued', ?)", (iid, requested_at))
    conn.commit()


def test_empty_queue_exits_fast_without_hermes(tmp_path, monkeypatch):
    _seed(tmp_path, monkeypatch)
    def bomb(*a, **k):
        raise AssertionError("hermes must not be called on an empty queue")
    monkeypatch.setattr(sd.subprocess, "run", bomb)
    t0 = time.time()
    assert sd.main() == 0
    assert (time.time() - t0) < 1.0


def test_claim_picks_oldest(tmp_path, monkeypatch):
    iid = _seed(tmp_path, monkeypatch)
    conn = db.connect()
    now = int(time.time())
    older = conn.execute(
        "insert into doc_job (idea_id, kind, status, requested_at) "
        "values (?, 'generate', 'queued', ?)", (iid, now - 1000)).lastrowid
    conn.execute(
        "insert into doc_job (idea_id, kind, status, requested_at) "
        "values (?, 'generate', 'queued', ?)", (iid, now))
    conn.commit()
    job = sd.claim(conn)
    assert job and job["id"] == older
    assert conn.execute("select status from doc_job where id=?", (older,)).fetchone()["status"] == "running"
    conn.close()


def test_timeout_marks_failed_and_logs_run(tmp_path, monkeypatch):
    iid = _seed(tmp_path, monkeypatch)
    conn = db.connect()
    _queue(conn, iid, int(time.time()))
    conn.close()
    def boom(*a, **k):
        raise sd.subprocess.TimeoutExpired("hermes", 900)
    monkeypatch.setattr(sd.subprocess, "run", boom)
    assert sd.main() == 1
    conn = db.connect()
    j = conn.execute("select status, error from doc_job").fetchone()
    run = conn.execute("select job, status from run_log").fetchone()
    conn.close()
    assert j["status"] == "failed" and "timeout" in j["error"]
    assert run["job"] == f"spec:{iid}" and run["status"] == "failed"


def test_dispatch_runs_idea_concept_skill(tmp_path, monkeypatch):
    iid = _seed(tmp_path, monkeypatch)
    conn = db.connect()
    _queue(conn, iid, int(time.time()))
    conn.close()
    captured = {}

    def fake_run(cmd, timeout=None, check=False):
        captured["cmd"] = cmd
        raise sd.subprocess.TimeoutExpired("hermes", 900)

    monkeypatch.setattr(sd.subprocess, "run", fake_run)
    assert sd.main() == 1  # timeout path, just so we can inspect the command
    assert any("idea-concept" in str(a) for a in captured["cmd"])


def test_stale_running_job_reset_to_failed(tmp_path, monkeypatch):
    _seed(tmp_path, monkeypatch)
    conn = db.connect()
    conn.execute(
        "insert into doc_job (idea_id, kind, status, requested_at, started_at) "
        "values ((select max(id) from idea), 'generate', 'running', ?, ?)",
        (int(time.time()) - 21 * 60, int(time.time()) - 21 * 60))
    conn.commit()
    sd.reset_stale(conn)
    j = conn.execute("select status, error from doc_job").fetchone()
    conn.close()
    assert j["status"] == "failed" and j["error"] == "stale"