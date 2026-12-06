"""Dashboard regression tests via FastAPI TestClient against a temp DB."""
import time

import pytest
from fastapi.testclient import TestClient

import config
import db
from collectors.base import Complaint, Snapshot


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "dash.db"))
    conn = db.ensure_db()
    now = int(time.time())

    # snapshot series for the trends chart
    db.insert_snapshots(conn, [
        Snapshot("steam", "100", "Sample Game", "game", "Cozy", "review_count",
                 100.0, None, now - 2 * 86400),
        Snapshot("steam", "100", "Sample Game", "game", "Cozy", "review_count",
                 150.0, None, now),
        Snapshot("gplay", "com.x", "Sample App", "app", "Productivity", "installs",
                 1_000_000.0, None, now),
    ])
    db.insert_complaints(conn, [
        Complaint("gplay", "com.x", "offline mode never works", 1, now),
        Complaint("gplay", "com.x", "offline sync keeps failing", 2, now),
    ])

    # a report with one idea, plus a run_log row
    cur = conn.execute(
        "insert into report (report_date, summary_md, raw_json, model, created_at) "
        "values ('2026-12-07', 'summary text', '{}', 'test-model', ?)", (now,))
    rid = cur.lastrowid
    cur = conn.execute(
        "insert into idea (report_id, title, domain, pitch, evidence, "
        "score_demand, score_gap, score_feasibility, mvp_weeks, status) "
        "values (?, 'Cozy Harvest', 'game', 'pitch text', '[\"steam:100\"]', 4, 3, 5, 3, 'new')",
        (rid,))
    iid = cur.lastrowid
    db.log_run(conn, "collect:steam", now - 100, now, "ok", 12)
    db.log_run(conn, "scout:weekly", now - 200, now - 150, "ok", 11)
    conn.commit()
    conn.close()

    from dashboard.app import app
    return TestClient(app), iid, rid


def test_pages_render(client):
    c, _, _ = client
    for path in ("/", "/trends", "/reports", "/health", "/reports/2026-12-07",
                 "/static/style.css"):
        r = c.get(path)
        assert r.status_code == 200, f"{path}: {r.status_code}"


def test_api_health_and_reports(client):
    c, _, _ = client
    j = c.get("/api/health").json()
    assert {job["job"] for job in j["jobs"]} == {"collect:steam", "scout:weekly"}
    reports = c.get("/api/reports").json()["reports"]
    assert len(reports) == 1 and reports[0]["report_date"] == "2026-12-07"


def test_api_ideas_and_feedback_json(client):
    c, iid, _ = client
    assert c.get("/api/ideas?status=new").json()["ideas"][0]["title"] == "Cozy Harvest"
    r = c.post(f"/api/ideas/{iid}/feedback",
               json={"status": "liked", "note": "want this"})
    assert r.status_code == 200 and r.json()["status"] == "liked"

    conn = db.connect()
    assert conn.execute("select status from idea where id=?", (iid,)).fetchone()["status"] == "liked"
    assert conn.execute("select count(*) from feedback").fetchone()[0] == 1
    conn.close()


def test_feedback_htmx_form(client):
    c, iid, _ = client
    r = c.post(f"/ideas/{iid}/feedback", data={"status": "building", "note": "started"})
    assert r.status_code == 200
    assert 'id="card-' in r.text
    conn = db.connect()
    assert conn.execute("select status from idea where id=?", (iid,)).fetchone()["status"] == "building"
    assert conn.execute("select note from feedback").fetchone()["note"] == "started"
    conn.close()


def test_trends_series(client):
    c, _, _ = client
    j = c.get("/api/trends/series", params={"ref": "steam:100", "metric": "review_count"}).json()
    assert len(j["points"]) == 2
    assert j["points"][-1]["v"] == 150.0


def test_health_page_readable_dates(client):
    c, _, _ = client
    html = c.get("/health").text
    assert "started (WIB)" in html
    # raw unix epoch must not appear in the started column (regression)
    assert "started_at" not in html
    assert "2026-12-07" in html  # formatted local date from the seeded run_log


def test_trends_page_shows_sample_ref(client):
    c, _, _ = client
    html = c.get("/trends").text
    assert "data-ref=" in html  # sparkline canvases are wired
    # regression: dict keys named like builtins (c.items) must not render the
    # bound method repr in place of the count
    assert "items of dict" not in html
    assert "<td>1</td>" in html  # n_items count cell is a number (one seeded item)