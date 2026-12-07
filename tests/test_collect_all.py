"""Orchestration tests for bin/collect_all.py against a temp DB.

Collects real collectors' orchestration behaviour (run_log per source,
isolation of failures, silent-on-success stdout) with stand-in collectors so
nothing touches the network.
"""
import time

import db
from collectors.base import CollectResult, Snapshot

from bin import collect_all as ca


def _result(source):
    return CollectResult(
        source, [Snapshot(source, "x", f"{source} game", "game", "Action",
                          "rank", 1.0, None, int(time.time()))])


def _collector(source):
    class C:
        def collect(self, budget=None, conn=None):
            return _result(source)
    return C


def test_collect_all_runs_all_and_is_silent_on_ok(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ca.config, "DB_PATH", str(tmp_path / "trends.db"))
    monkeypatch.setattr(ca, "COLLECTORS", {
        "a": (_collector("a"), 10),
        "b": (_collector("b"), 10),
    })
    assert ca.main() == 0
    assert capsys.readouterr().out.strip() == ""  # silent on success

    conn = db.connect(tmp_path / "trends.db")
    rows = conn.execute("select job,status,rows_written from run_log "
                        "order by job").fetchall()
    assert [tuple(r) for r in rows] == [("collect:a", "ok", 1), ("collect:b", "ok", 1)]
    assert conn.execute("select count(*) from snapshot where source='a'").fetchone()[0] == 1


def test_collect_all_isolates_failure_and_alerts(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ca.config, "DB_PATH", str(tmp_path / "trends.db"))

    class Boom:
        def collect(self, budget=None, conn=None):
            raise RuntimeError("connection reset")

    class Good:
        def collect(self, budget=None, conn=None):
            return _result("good")

    monkeypatch.setattr(ca, "COLLECTORS",
                        {"bad": (Boom, 10), "good": (Good, 10)})
    assert ca.main() == 1
    out = capsys.readouterr().out
    assert "collect:bad failed" in out  # stdout carries the alert line
    assert "collect:good" not in out

    conn = db.connect(tmp_path / "trends.db")
    statuses = {r["job"]: r["status"] for r in
                conn.execute("select job,status from run_log").fetchall()}
    assert statuses == {"collect:bad": "failed", "collect:good": "ok"}


def test_collect_all_skips_disabled_source_without_alert(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ca.config, "DB_PATH", str(tmp_path / "trends.db"))

    class Skipped:
        def collect(self, budget=None, conn=None):
            raise ca.SkipCollector("REDDIT_CLIENT_ID not set; skipped")

    class Good:
        def collect(self, budget=None, conn=None):
            return _result("good")

    monkeypatch.setattr(ca, "COLLECTORS",
                        {"skip": (Skipped, 0), "good": (Good, 10)})
    assert ca.main() == 0            # a skip is not a failure
    assert capsys.readouterr().out.strip() == ""  # silent, no alert

    conn = db.connect(tmp_path / "trends.db")
    row = conn.execute("select status,error from run_log where job='collect:skip'").fetchone()
    assert row["status"] == "skipped"
    assert "not set" in row["error"]


def test_collect_all_db_insert_error_marks_failed(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ca.config, "DB_PATH", str(tmp_path / "trends.db"))
    monkeypatch.setattr(ca, "COLLECTORS", {"a": (_collector("a"), 10)})

    def boom(conn, snapshots):
        raise Exception("disk full")

    monkeypatch.setattr(ca.db, "insert_snapshots", boom)  # operational DB failure
    assert ca.main() == 1
    out = capsys.readouterr().out
    assert "collect:a failed" in out and "db insert failed" in out

    conn = db.connect(tmp_path / "trends.db")
    row = conn.execute("select status,error from run_log "
                       "where job='collect:a'").fetchone()
    assert row["status"] == "failed"