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
            "insert into idea (report_id, title, domain, pitch, evidence, rank, "
            "score_demand, score_gap, score_feasibility, score_reasons, mvp_weeks, status) "
            "values (?, 'Cozy Harvest', 'game', 'pitch text', ?, 1, 4, 3, 5, ?, 3, 'new')",
            (rid, '["steam:100"]',
             '{"demand":"d-reason","gap":"g-reason","feasibility":"f-reason"}'))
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


def test_create_manual_idea_endpoint(client):
    c, _, _ = client
    # validation rejects bad input
    assert c.post("/api/ideas", json={"title": "  ", "domain": "game",
                                      "pitch": "p"}).status_code == 400
    assert c.post("/api/ideas", json={"title": "X", "domain": "console",
                                      "pitch": "p"}).status_code == 400
    assert c.post("/api/ideas", json={"title": "X", "domain": "game",
                                      "pitch": " p "}).status_code == 200
    conn = db.connect()
    row = conn.execute(
        "select title, domain, pitch, source, status, evidence, report_id "
        "from idea order by id desc limit 1").fetchone()
    conn.close()
    assert row["title"] == "X" and row["source"] == "manual" and row["status"] == "new"
    assert row["domain"] == "game" and row["pitch"] == "p"  # trimmed
    assert row["evidence"] == "[]"  # default
    # newest idea also appears via the API with source exposed
    r = c.get("/api/ideas").json()["ideas"]
    assert any(i["title"] == "X" and i["source"] == "manual" for i in r)


def test_create_manual_idea_with_evidence_and_mvp(client):
    c, _, _ = client
    r = c.post("/api/ideas", json={"title": "Idea2", "domain": "app", "pitch": "q",
                                   "evidence": '["gplay:com.x"]', "mvp_weeks": 6})
    assert r.status_code == 200 and r.json()["source"] == "manual"
    conn = db.connect()
    row = conn.execute("select evidence, mvp_weeks from idea where title='Idea2'").fetchone()
    conn.close()
    assert row["evidence"] == '["gplay:com.x"]' and row["mvp_weeks"] == 6
    # bad evidence (not a JSON array) / bad mvp rejected
    assert c.post("/api/ideas", json={"title": "Bad", "domain": "game", "pitch": "r",
                                      "evidence": '{"not":"array"}'}).status_code == 400
    assert c.post("/api/ideas", json={"title": "Bad", "domain": "game", "pitch": "r",
                                      "mvp_weeks": -1}).status_code == 400


def test_feedback_htmx_form(client):
    c, iid, _ = client
    r = c.post(f"/ideas/{iid}/feedback",
               data={"status": "building", "note": "started", "list_status": "new"})
    assert r.status_code == 200
    # response is three out-of-band fragments (list + detail + sidebar)
    assert r.text.count("hx-swap-oob=") == 3
    assert 'id="idea-list"' in r.text and 'id="idea-sidebar"' in r.text
    conn = db.connect()
    assert conn.execute("select status from idea where id=?", (iid,)).fetchone()["status"] == "building"
    assert conn.execute("select note from feedback").fetchone()["note"] == "started"
    conn.close()


def test_building_enqueues_single_doc_job(client):
    c, iid, _ = client
    # v3: moving to Building enqueues a spec job, deduped (click twice -> one queued)
    for _ in range(2):
        assert c.post(f"/api/ideas/{iid}/feedback",
                      json={"status": "building"}).status_code == 200
    conn = db.connect()
    n = conn.execute(
        "select count(*) from doc_job where idea_id=? and status='queued'", (iid,)).fetchone()[0]
    conn.close()
    assert n == 1
    # dedupe persists: moving away and back to Building still yields one queued job
    assert c.post(f"/api/ideas/{iid}/feedback", json={"status": "liked"}).status_code == 200
    assert c.post(f"/api/ideas/{iid}/feedback", json={"status": "building"}).status_code == 200
    conn = db.connect()
    n = conn.execute("select count(*) from doc_job where idea_id=? and status='queued'", (iid,)).fetchone()[0]
    conn.close()
    assert n == 1


def test_mark_done_json_api(client):
    c, iid, _ = client
    r = c.post(f"/api/ideas/{iid}/done",
               json={"product_url": "https://cozy.example",
                     "completed_at": "2026-12-10", "shipped_note": "MVP live"})
    assert r.status_code == 200 and r.json()["status"] == "done"
    conn = db.connect()
    row = conn.execute("select status, product_url, completed_at, shipped_note "
                       "from idea where id=?", (iid,)).fetchone()
    conn.close()
    assert row["status"] == "done"
    assert row["product_url"] == "https://cozy.example"
    assert row["completed_at"] == "2026-12-10"
    assert row["shipped_note"] == "MVP live"


def test_mark_done_validation(client):
    c, iid, _ = client
    # product_url must be http(s)
    assert c.post(f"/api/ideas/{iid}/done",
                  json={"product_url": "not-a-url"}).status_code == 400
    # completed_at must be a date
    assert c.post(f"/api/ideas/{iid}/done",
                  json={"completed_at": "yesterday"}).status_code == 400
    # missing idea
    assert c.post("/api/ideas/99999/done", json={}).status_code == 400


def test_mark_done_htmx_form(client):
    c, iid, _ = client
    r = c.post(f"/ideas/{iid}/done",
               data={"product_url": "https://cozy.example", "completed_at": "2026-12-10",
                     "shipped_note": "done!", "list_status": "new"})
    assert r.status_code == 200
    assert r.text.count("hx-swap-oob=") == 3
    # the done idea left the 'new' list -> its title is gone from the list fragment
    assert "Cozy Harvest" not in r.text
    conn = db.connect()
    status = conn.execute("select status from idea where id=?", (iid,)).fetchone()["status"]
    conn.close()
    assert status == "done"


def test_done_detail_renders_shipped_and_hides_actions(client):
    c, iid, _ = client
    assert c.post(f"/api/ideas/{iid}/done",
                  json={"product_url": "https://cozy.example",
                        "completed_at": "2026-12-10", "shipped_note": "MVP live"}).status_code == 200
    frag = c.get(f"/ideas/{iid}/detail?list_status=done").text
    assert "Shipped" in frag and "MVP live" in frag and "Visit project" in frag
    assert "Reopen → Building" in frag
    # no status action buttons / edit / done form for a done idea
    assert ">Build</button>" not in frag
    assert "Mark as done" not in frag
    assert "Edit + rate" not in frag


def test_reopen_done_to_building(client):
    c, iid, _ = client
    assert c.post(f"/api/ideas/{iid}/done", json={}).status_code == 200
    # reopen: done -> building, no new doc job enqueued
    r = c.post(f"/api/ideas/{iid}/reopen")
    assert r.status_code == 200 and r.json()["status"] == "building"
    conn = db.connect()
    status = conn.execute("select status from idea where id=?", (iid,)).fetchone()["status"]
    n_jobs = conn.execute("select count(*) from doc_job where idea_id=?", (iid,)).fetchone()[0]
    conn.close()
    assert status == "building" and n_jobs == 0


def test_reopen_requires_done(client):
    c, iid, _ = client
    # idea starts 'new' — reopen is only valid from done
    assert c.post(f"/api/ideas/{iid}/reopen").status_code == 400
    assert c.post("/api/ideas/99999/reopen").status_code == 400


def test_spec_tab_read_and_regenerate(client):
    c, iid, _ = client
    conn = db.connect()
    md = "# Title\n\n## Architecture\n\n```mermaid\nflowchart TD\n    A --> B\n```\n"
    conn.execute("insert into idea_doc (idea_id, version, decisions, markdown, created_at) "
                 "values (?, 1, '{}', ?, 1)", (iid, md))
    conn.commit()
    conn.close()

    frag = c.get(f"/ideas/{iid}/spec").text
    assert "View doc" in frag and "Download .md" in frag and 'class="btn-primary"' in frag

    # no stored HTML -> /spec/doc falls back to a server-rendered concept page
    doc = c.get(f"/ideas/{iid}/spec/doc?version=1")
    assert doc.status_code == 200 and "Concept" in doc.text and "Cozy Harvest" in doc.text
    assert "Architecture" in doc.text  # the markdown sections rendered

    dl = c.get(f"/ideas/{iid}/spec/download?version=1")
    assert dl.status_code == 200 and "## Architecture" in dl.text

    api = c.get(f"/api/ideas/{iid}/spec").json()
    assert api["spec"]["version"] == 1 and api["versions"] == [1]

    r = c.post(f"/api/ideas/{iid}/feedback", json={"status": "building"})
    assert r.status_code == 200
    r = c.post(f"/api/ideas/{iid}/spec/regenerate")
    assert r.status_code == 200
    conn = db.connect()
    # Building queues a 'generate' job; regenerate is deduped while one is queued
    n = conn.execute(
        "select count(*) from doc_job where idea_id=? and status='queued'", (iid,)).fetchone()[0]
    conn.close()
    assert n == 1

    # list row shows the spec badge (idea is now Building after regenerate)
    assert "specbadge" in c.get("/ideas/list?status=building").text


def test_spec_regenerate_requires_building(client):
    c, iid, _ = client
    # not building -> rejected
    assert c.post(f"/api/ideas/{iid}/spec/regenerate").status_code == 400
    # building -> accepted and a job is queued
    assert c.post(f"/api/ideas/{iid}/feedback", json={"status": "building"}).status_code == 200
    assert c.post(f"/api/ideas/{iid}/spec/regenerate").status_code == 200
    conn = db.connect()
    status = conn.execute("select status from idea where id=?", (iid,)).fetchone()["status"]
    n = conn.execute(
        "select count(*) from doc_job where idea_id=? and status='queued'", (iid,)).fetchone()[0]
    conn.close()
    assert status == "building" and n == 1


def test_spec_doc_serves_stored_html(client):
    c, iid, _ = client
    conn = db.connect()
    html = ("<!DOCTYPE html><html><head><title>Purely Trivia — Technical Design</title></head>"
            "<body><h1>hello spec</h1></body></html>")
    conn.execute("insert into idea_doc (idea_id, version, decisions, markdown, html, created_at) "
                 "values (?, 1, '{}', '# x', ?, 1)", (iid, html))
    conn.commit()
    conn.close()
    r = c.get(f"/ideas/{iid}/spec/doc?version=1")
    assert r.status_code == 200 and "Purely Trivia" in r.text and "hello spec" in r.text


def test_spec_upload_md_stores_version_and_generates_html(client, tmp_path, monkeypatch):
    """User-supplied MD spec replaces/generates a version (option B).

    Upload bypasses the LLM-oriented validation in spec_ingest.py, stores the
    markdown + a server-rendered pretty HTML as the next version, and only
    works while the idea is in Building status.
    """
    c, iid, _ = client
    monkeypatch.setattr(config, "SPECS_DIR", tmp_path / "specs")

    md = ("# Cozy Harvest\n\n## Concept and scope\n\nA hand-written spec.\n\n"
          "## Architecture\n\nNo diagram needed for the upload path.\n\n"
          "## Data\n\nPlain text.\n")
    # not building yet -> rejected
    assert c.post(f"/api/ideas/{iid}/spec/upload",
                  files={"md": ("doc.md", md, "text/markdown")}).status_code == 400
    # move to building, then upload succeeds
    assert c.post(f"/api/ideas/{iid}/feedback", json={"status": "building"}).status_code == 200
    r = c.post(f"/api/ideas/{iid}/spec/upload", files={"md": ("doc.md", md, "text/markdown")})
    assert r.status_code == 200
    assert "Upload .md" in r.text and "Download .md" in r.text  # ready-state toolbar

    conn = db.connect()
    row = conn.execute("select version, markdown, html, model from idea_doc "
                       "where idea_id=?", (iid,)).fetchone()
    conn.close()
    assert row["version"] == 1 and row["model"] == "upload"
    assert row["html"] and "Cozy Harvest" in row["html"]  # pretty html generated from md

    # stored html is served verbatim on the doc page
    doc = c.get(f"/ideas/{iid}/spec/doc?version=1")
    assert doc.status_code == 200 and "Cozy Harvest" in doc.text
    # and the source .md is downloadable
    dl = c.get(f"/ideas/{iid}/spec/download?version=1")
    assert dl.status_code == 200 and "## Concept and scope" in dl.text


def test_spec_upload_rejects_bad_markdown(client, tmp_path, monkeypatch):
    c, iid, _ = client
    monkeypatch.setattr(config, "SPECS_DIR", tmp_path / "specs")
    assert c.post(f"/api/ideas/{iid}/feedback", json={"status": "building"}).status_code == 200
    # empty file / non-markdown -> 400 (not stored)
    for content in ("   ", "just one unheaded line"):
        r = c.post(f"/api/ideas/{iid}/spec/upload",
                   files={"md": ("doc.md", content, "text/markdown")})
        assert r.status_code == 400
    conn = db.connect()
    n = conn.execute("select count(*) from idea_doc where idea_id=?", (iid,)).fetchone()[0]
    conn.close()
    assert n == 0


def test_spec_tab_shows_generating_when_job_running(client):
    c, iid, _ = client
    conn = db.connect()
    conn.execute("insert into doc_job (idea_id, kind, status, requested_at) "
                 "values (?, 'generate', 'running', 1)", (iid,))
    conn.commit()
    conn.close()
    frag = c.get(f"/ideas/{iid}/spec").text
    assert "Generating concept" in frag


def test_ideas_direct_status_url(client):
    c, iid, _ = client
    # no idea is liked yet → ?status=liked shows an empty list
    assert "No ideas in this view." in c.get("/?status=liked").text
    # move the idea to liked
    assert c.post(f"/api/ideas/{iid}/feedback", json={"status": "liked"}).status_code == 200
    # acceptance: /?status=liked opens directly to the liked list
    liked = c.get("/?status=liked").text
    assert "Cozy Harvest" in liked
    assert "No ideas in this view." in c.get("/?status=new").text


def test_new_idea_form_htmx(client):
    """POST /ideas/new inserts a manual idea and returns OOB fragments."""
    c, _, _ = client
    r = c.post("/ideas/new", data={
        "title": "My Idea", "domain": "game", "pitch": "a pitch",
        "evidence": "", "mvp_weeks": "3",
        "list_status": "new", "sort": "rank", "week": "", "source": ""})
    assert r.status_code == 200
    # out-of-band fragments refresh list, detail, sidebar
    assert 'id="idea-list" hx-swap-oob="true"' in r.text
    assert 'id="idea-sidebar" hx-swap-oob="true"' in r.text
    assert "My Idea" in r.text
    conn = db.connect()
    row = conn.execute("select title, source, evidence, mvp_weeks from idea "
                       "where title='My Idea'").fetchone()
    conn.close()
    assert row["source"] == "manual" and row["evidence"] == "[]" and row["mvp_weeks"] == 3


def test_new_idea_form_rejects_bad(client):
    c, _, _ = client
    assert c.post("/ideas/new", data={"title": "", "pitch": "x"}).status_code == 400
    assert c.post("/ideas/new", data={"title": "Y", "pitch": ""}).status_code == 400
    assert c.post("/ideas/new", data={"title": "Y", "pitch": "p",
                                      "mvp_weeks": "999"}).status_code == 400


def test_source_filter_and_badge(client):
    """?source=manual only lists manual ideas; badge text is rendered."""
    c, _, _ = client
    c.post("/api/ideas", json={"title": "Manual One", "domain": "game",
                               "pitch": "p"})
    # original seeded idea is source=llm (via _create... check default)
    all_html = c.get("/?source=manual").text
    assert "Manual One" in all_html and "Cozy Harvest" not in all_html
    assert "manual" in all_html and "src-badge" in all_html
    llm_html = c.get("/?source=llm").text
    assert "Cozy Harvest" in llm_html and "Manual One" not in llm_html
    # API honours the filter too
    api = c.get("/api/ideas", params={"source": "manual"}).json()["ideas"]
    assert all(i["source"] == "manual" for i in api) and len(api) == 1
    # bad source rejected
    assert c.get("/api/ideas", params={"source": "bogus"}).status_code == 400


def test_ideas_list_partial_and_counts(client):
    c, _, _ = client
    html = c.get("/ideas/list?status=new").text
    assert 'data-id="' in html and "Cozy Harvest" in html
    counts = c.get("/api/ideas/counts").json()
    assert counts["statuses"] == [{"status": "new", "count": 1}]


def test_idea_detail_partial(client):
    c, iid, _ = client
    html = c.get(f"/ideas/{iid}/detail").text
    assert "Cozy Harvest" in html
    assert "d-reason" in html  # score_reasons rendered
    assert 'data-act="liked"' in html  # action buttons present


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
    # seeded run_log rows carry started_at == now (real time), so the rendered
    # cell must be a human-readable local date, not a raw epoch.
    assert time.strftime("%Y-%m-%d", time.localtime(int(time.time()))) in html


def test_trends_page_shows_sample_ref(client):
    c, _, _ = client
    html = c.get("/trends").text
    assert "data-ref=" in html  # sparkline canvases are wired
    # regression: dict keys named like builtins (c.items) must not render the
    # bound method repr in place of the count
    assert "items of dict" not in html
    assert "<td>1</td>" in html  # n_items count cell is a number (one seeded item)

def test_trends_page_source_filter(client):
    """Regression: /trends?source=steam (source without a domain) must not 500.
    The old code built `HAVING domain = ?` only when a domain was present, but
    still appended the source bind when it wasn't -> "uses 1, 2 supplied"."""
    c, _, _ = client
    # source only (the crashing combo), domain only, both, neither
    for params in ({"source": "steam"}, {"domain": "app"},
                   {"source": "steam", "domain": "game"}, {}):
        r = c.get("/trends", params=params)
        assert r.status_code == 200, f"{params}: {r.status_code}"
    # a source-only filter should still render the steam category (Cozy)
    html = c.get("/trends", params={"source": "steam"}).text
    assert "Cozy" in html

def test_update_manual_idea_endpoint(client):
    c, _, _ = client
    r = c.post("/api/ideas", json={"title": "Editable", "domain": "game",
                                   "pitch": "orig", "evidence": '["steam:1"]'})
    iid = r.json()["idea_id"]
    conn = db.connect()
    rid = conn.execute("select report_id from idea where id=?", (iid,)).fetchone()["report_id"]
    conn.close()

    up = c.put(f"/api/ideas/{iid}", json={"title": "Edited", "domain": "app",
                                         "pitch": "changed", "evidence": '["gplay:com.x"]',
                                         "mvp_weeks": 4, "score_demand": 5,
                                         "score_gap": 2, "score_feasibility": 3})
    assert up.status_code == 200 and up.json()["source"] == "manual"
    conn = db.connect()
    row = conn.execute(
        "select title, domain, pitch, evidence, mvp_weeks, score_demand, "
        "score_gap, score_feasibility from idea where id=?", (iid,)).fetchone()
    conn.close()
    assert row["title"] == "Edited" and row["domain"] == "app" and row["pitch"] == "changed"
    assert row["evidence"] == '["gplay:com.x"]' and row["mvp_weeks"] == 4
    assert (row["score_demand"], row["score_gap"], row["score_feasibility"]) == (5, 2, 3)


def test_update_manual_idea_rejects_llm_and_bad_input(client):
    c, iid, _ = client  # iid is the LLM-seeded 'Cozy Harvest'
    # LLM idea is locked
    assert c.put(f"/api/ideas/{iid}", json={"title": "x", "domain": "game",
                                            "pitch": "p"}).status_code == 400
    # create a manual one to test validation
    r = c.post("/api/ideas", json={"title": "M", "domain": "game", "pitch": "p"})
    mid = r.json()["idea_id"]
    assert c.put(f"/api/ideas/{mid}", json={"title": "", "domain": "game",
                                            "pitch": "p"}).status_code == 400
    assert c.put(f"/api/ideas/{mid}", json={"title": "M", "domain": "console",
                                            "pitch": "p"}).status_code == 400
    assert c.put(f"/api/ideas/{mid}", json={"title": "M", "domain": "game",
                                            "pitch": "p", "score_demand": 9}).status_code == 400


def test_edit_idea_form_htmx(client):
    c, _, _ = client
    r = c.post("/api/ideas", json={"title": "FormEdit", "domain": "game",
                                   "pitch": "p", "mvp_weeks": 2})
    iid = r.json()["idea_id"]
    resp = c.post(f"/ideas/{iid}/edit", data={
        "title": "FormEdited", "domain": "app", "pitch": "q",
        "evidence": '["steam:1"]', "mvp_weeks": "7",
        "score_demand": "3", "score_gap": "4", "score_feasibility": "2",
        "list_status": "new", "sort": "rank", "week": "", "source": ""})
    assert resp.status_code == 200
    assert 'id="idea-detail" hx-swap-oob="true"' in resp.text
    assert "FormEdited" in resp.text
    conn = db.connect()
    row = conn.execute(
        "select title, domain, evidence, mvp_weeks, score_demand, score_gap, "
        "score_feasibility from idea where id=?", (iid,)).fetchone()
    conn.close()
    assert row["title"] == "FormEdited" and row["domain"] == "app"
    assert row["evidence"] == '["steam:1"]' and row["mvp_weeks"] == 7
    assert (row["score_demand"], row["score_gap"], row["score_feasibility"]) == (3, 4, 2)


def test_edit_idea_form_rejects_llm(client):
    c, iid, _ = client  # iid is LLM-seeded 'Cozy Harvest'
    assert c.post(f"/ideas/{iid}/edit", data={"title": "x", "domain": "game",
                                              "pitch": "p"}).status_code == 400


def test_edit_form_only_for_manual_ideas(client):
    """LLM ideas show no Edit+rate control; manual ideas do."""
    c, iid, _ = client            # iid = LLM-seeded 'Cozy Harvest'
    assert "edit-panel-" not in c.get(f"/ideas/{iid}/detail").text
    # manual idea has the Edit control + prefilled form
    r = c.post("/api/ideas", json={"title": "EditMe", "domain": "game", "pitch": "pp"})
    mid = r.json()["idea_id"]
    html = c.get(f"/ideas/{mid}/detail").text
    assert "Edit + rate" in html and "edit-panel-" in html
    assert 'name="score_demand"' in html          # rating inputs present
    assert 'name="evidence"' in html


def test_note_save_replace_and_history(client):
    """Save → sets idea.note + appends a versioned idea_note row; a second
    save replaces the current note and adds a new version (history kept)."""
    c, iid, _ = client

    # no note yet -> tab shows empty state
    frag = c.get(f"/ideas/{iid}/note").text
    assert "No note yet" in frag

    # save JSON API
    r = c.post(f"/api/ideas/{iid}/note", json={"note": "first idea"})
    assert r.status_code == 200
    assert r.json()["version"] == 1

    conn = db.connect()
    note = conn.execute("select note from idea where id=?", (iid,)).fetchone()["note"]
    rows = conn.execute("select version, note from idea_note where idea_id=? "
                        "order by version", (iid,)).fetchall()
    conn.close()
    assert note == "first idea"
    assert [(v["version"], v["note"]) for v in rows] == [(1, "first idea")]

    # second save replaces the current note, keeps history as a new version
    r = c.post(f"/api/ideas/{iid}/note", json={"note": "revised after build"})
    assert r.status_code == 200 and r.json()["version"] == 2
    conn = db.connect()
    note = conn.execute("select note from idea where id=?", (iid,)).fetchone()["note"]
    rows = conn.execute("select version, note from idea_note where idea_id=? "
                        "order by version", (iid,)).fetchall()
    conn.close()
    assert note == "revised after build"
    assert [(v["version"], v["note"]) for v in rows] == \
        [(1, "first idea"), (2, "revised after build")]

    # tab now renders versions + the latest note; ?version=1 reads the old one
    frag = c.get(f"/ideas/{iid}/note").text
    assert "Revise" not in "" and "revised after build" in frag and "v2" in frag
    frag1 = c.get(f"/ideas/{iid}/note?version=1").text
    assert "first idea" in frag1 and "revised after build" not in frag1


def test_note_status_click_saves_and_history(client):
    """Clicking a status button with a note saves it (replace) + history."""
    c, iid, _ = client
    r = c.post(f"/ideas/{iid}/feedback",
               data={"status": "liked", "note": "cellent start",
                     "list_status": "new", "domain": "", "sort": "rank",
                     "week": "", "source": ""})
    assert r.status_code == 200
    conn = db.connect()
    note = conn.execute("select note from idea where id=?", (iid,)).fetchone()["note"]
    n_hist = conn.execute("select count(*) from idea_note where idea_id=?",
                          (iid,)).fetchone()[0]
    status = conn.execute("select status from idea where id=?", (iid,)).fetchone()["status"]
    conn.close()
    assert note == "cellent start" and n_hist == 1 and status == "liked"


def test_note_htmx_save_endpoint(client):
    """POST /ideas/{iid}/note (HTMX) renders the tab with the new note."""
    c, iid, _ = client
    r = c.post(f"/ideas/{iid}/note", data={"note": "via htmx"})
    assert r.status_code == 200
    assert "via htmx" in r.text
    conn = db.connect()
    note = conn.execute("select note from idea where id=?", (iid,)).fetchone()["note"]
    n_hist = conn.execute("select count(*) from idea_note where idea_id=?",
                          (iid,)).fetchone()[0]
    conn.close()
    assert note == "via htmx" and n_hist == 1


def test_note_empty_noop(client):
    """Empty note does not create a history row (current note stays None)."""
    c, iid, _ = client
    assert c.post(f"/api/ideas/{iid}/note", json={"note": ""}).status_code == 200
    conn = db.connect()
    note = conn.execute("select note from idea where id=?", (iid,)).fetchone()["note"]
    n_hist = conn.execute("select count(*) from idea_note where idea_id=?",
                          (iid,)).fetchone()[0]
    conn.close()
    assert note is None and n_hist == 0
