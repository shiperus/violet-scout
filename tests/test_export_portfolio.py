"""Offline tests for bin/export_portfolio.py (v6 done-idea -> portfolio.json)."""
import json
import time

import config
import db
from bin import export_portfolio


def _seed(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "e.db"))
    monkeypatch.setattr(config, "SPECS_DIR", tmp_path / "specs")
    monkeypatch.setattr(config, "PORTFOLIO_OUT", tmp_path / "out")
    conn = db.ensure_db()
    now = int(time.time())
    cur = conn.execute(
        "insert into report (report_date, summary_md, raw_json, created_at) "
        "values ('2026-12-07', 's', '{}', ?)", (now,))
    rid = cur.lastrowid

    def add_idea(title, status, **kw):
        cur = conn.execute(
            "insert into idea (report_id, title, domain, pitch, evidence, status, "
            "product_url, completed_at, shipped_note, score_demand, score_gap, "
            "score_feasibility, mvp_weeks, source) "
            "values (?,?,?,?,'[]',?,?,?,?,?,?,?,?,?)",
            (rid, title, kw.get("domain", "game"), kw.get("pitch", "p"), status,
             kw.get("product_url"), kw.get("completed_at"), kw.get("shipped_note"),
             kw.get("score_demand"), kw.get("score_gap"), kw.get("score_feasibility"),
             kw.get("mvp_weeks"), kw.get("source", "manual")))
        return cur.lastrowid

    done_id = add_idea(
        "Shift Work", "done", domain="app", pitch="meal kit for shift workers",
        product_url="https://shift.example", completed_at="2026-12-10",
        shipped_note="MVP + waitlist live", score_demand=4, score_gap=3,
        score_feasibility=5, mvp_weeks=6)
    add_idea("No Spec Yet", "done", completed_at="2026-12-11",
             shipped_note="done without a spec")
    add_idea("Still New", "new")   # must NOT appear (not done)

    # a stored spec doc for the first idea
    slug = export_portfolio._slug("Shift Work")
    spec_dir = tmp_path / "specs" / slug / "v1"
    spec_dir.mkdir(parents=True)
    (spec_dir / "DESIGN.html").write_text("<html><body>SPEC</body></html>")
    conn.execute(
        "insert into idea_doc (idea_id, version, decisions, markdown, html, created_at) "
        "values (?, 1, '{}', '# doc', ?, ?)", (done_id, "<html>SPEC</html>", now))
    conn.commit()
    conn.close()
    return done_id


def test_export_writes_json_and_copies_spec(tmp_path, monkeypatch):
    _seed(tmp_path, monkeypatch)
    conn = db.connect()
    try:
        payload = export_portfolio.export(conn, config.PORTFOLIO_OUT, config.SPECS_DIR)
    finally:
        conn.close()

    assert payload["schema_version"] == 1
    assert payload["count"] == 2  # done only; 'Still New' excluded
    by_title = {i["title"]: i for i in payload["ideas"]}

    shift = by_title["Shift Work"]
    assert shift["domain"] == "app"
    assert shift["product_url"] == "https://shift.example"
    assert shift["completed_at"] == "2026-12-10"
    assert shift["shipped_note"] == "MVP + waitlist live"
    # scores carry both the integer and the qualitative word
    assert shift["scores"] == {
        "demand": {"value": 4, "word": "Strong"},
        "gap": {"value": 3, "word": "Some room"},
        "feasibility": {"value": 5, "word": "Easy"},
    }
    assert shift["spec"] == {
        "version": 1, "html_file": "specs/shift-work/v1/DESIGN.html"}

    no_spec = by_title["No Spec Yet"]
    assert no_spec["spec"] is None
    assert no_spec["scores"] == {"demand": None, "gap": None, "feasibility": None}

    # spec HTML actually copied into the export folder
    copied = config.PORTFOLIO_OUT / "specs" / "shift-work" / "v1" / "DESIGN.html"
    assert copied.read_text() == "<html><body>SPEC</body></html>"
    # and portfolio.json itself is written + parseable
    on_disk = json.loads((config.PORTFOLIO_OUT / "portfolio.json").read_text())
    assert on_disk["count"] == 2


def test_export_orders_newest_completion_first(tmp_path, monkeypatch):
    _seed(tmp_path, monkeypatch)
    conn = db.connect()
    try:
        payload = export_portfolio.export(conn, config.PORTFOLIO_OUT, config.SPECS_DIR)
    finally:
        conn.close()
    titles = [i["title"] for i in payload["ideas"]]
    assert titles == ["No Spec Yet", "Shift Work"]  # 12-11 before 12-10


def test_main_runs(tmp_path, monkeypatch):
    _seed(tmp_path, monkeypatch)
    assert export_portfolio.main([]) == 0
    assert (config.PORTFOLIO_OUT / "portfolio.json").exists()
