"""Violet Scout dashboard — FastAPI + HTMX, reads SQLite (WAL).

Pages: ideas board (/), trends (/trends), reports (/reports, /reports/{date}),
run health (/health). JSON API for a future Android client under /api/*.
The app writes ONLY to `feedback`, `idea.status`, and the finish-capture
columns (`product_url`/`completed_at`/`shipped_note`); everything else is read.
"""
from __future__ import annotations

import datetime
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from markdown_it import MarkdownIt

import db  # noqa: E402
import config  # noqa: E402

def pct(v):
    return f"{round(v * 100)}%" if v is not None else "n/a"


app = FastAPI(title="Violet Scout", version="0.1.0")
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")


# ---- Markdown rendering (spec tab) ----
_MD = MarkdownIt("commonmark", {"html": True}).enable("table")
_ORIG_FENCE = _MD.renderer.rules["fence"]


def _fence(tokens, idx, options, env):
    t = tokens[idx]
    if t.info.strip() == "mermaid":
        return f'<div class="mermaid">{t.content.strip()}</div>\n'
    return _ORIG_FENCE(tokens, idx, options, env)


_MD.renderer.rules["fence"] = _fence


def render_md(text: str) -> str:
    return _MD.render(text or "")


def _spec_job(conn, idea_id: int):
    return conn.execute(
        "SELECT * FROM doc_job WHERE idea_id=? ORDER BY id DESC LIMIT 1", (idea_id,)).fetchone()


def _spec_versions(conn, idea_id: int):
    return conn.execute(
        "SELECT version, created_at FROM idea_doc WHERE idea_id=? ORDER BY version", (idea_id,)).fetchall()


def _spec_version(conn, idea_id: int, version: int = 0):
    row = conn.execute(
        "SELECT version, markdown, html, decisions FROM idea_doc WHERE idea_id=? "
        "ORDER BY (version = ?) DESC, version DESC LIMIT 1", (idea_id, version)).fetchone()
    return dict(row) if row else None


# ---- versioned per-idea notes (mirror of the concept-doc versioning) ----
def _note_versions(conn, idea_id: int):
    return conn.execute(
        "SELECT version, created_at FROM idea_note WHERE idea_id=? ORDER BY version",
        (idea_id,)).fetchall()


def _note_version(conn, idea_id: int, version: int = 0):
    row = conn.execute(
        "SELECT version, note, created_at FROM idea_note WHERE idea_id=? "
        "ORDER BY (version = ?) DESC, version DESC LIMIT 1", (idea_id, version)).fetchone()
    return dict(row) if row else None


# ---- Standalone concept page (markdown-only; concepts store no LLM HTML) ----
def _slug_anchor(title: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9 _-]", "", title).strip().lower().replace(" ", "-")
    return s or "section"


def _concept_sections(markdown: str) -> list[dict]:
    """Split on '## ' headings and render each body, sharing one markdown env."""
    parts: list[tuple[str, list[str]]] = []
    cur = None
    buf: list[str] = []
    for ln in markdown.splitlines():
        if ln.startswith("## "):
            if cur:
                parts.append((cur, buf))
            cur = ln[3:].strip()
            buf = []
        elif cur is not None:
            buf.append(ln)
    if cur:
        parts.append((cur, buf))
    shared: dict = {}
    sections = []
    for title, body in parts:
        sections.append({
            "slug": _slug_anchor(title), "title": title,
            "html": _MD.render("\n".join(body), shared),
        })
    return sections


def render_concept_doc(markdown: str, idea: dict, version: int) -> str:
    sections = _concept_sections(markdown)
    facts = [f"<span><b>Domain</b> {idea['domain']}</span>",
             f"<span><b>Version</b> v{version}</span>"]
    if idea.get("mvp_weeks"):
        facts.append(f"<span><b>MVP</b> ~{idea['mvp_weeks']} wk</span>")
    tpl = templates.env.get_template("concept_document.html")
    return tpl.render(
        title=idea["title"], pitch=idea.get("pitch") or "", domain=idea["domain"],
        facts=facts, toc=[{"slug": s["slug"], "title": s["title"]} for s in sections],
        sections=sections)
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
templates.env.filters["fromjson"] = json.loads
templates.env.filters["pct"] = pct

VALID_STATUS = {"new", "liked", "rejected", "building", "archived", "done"}


def get_conn():
    conn = db.connect()
    try:
        yield conn
    finally:
        conn.close()


def parse_ref(ref: str) -> tuple[str, str]:
    """'steam:2379780' / 'gplay:com.x' -> (source, item_id)."""
    source, sep, item = ref.partition(":")
    if not sep or not item or "-" in source:
        raise HTTPException(400, f"not an item ref: {ref}")
    return source, item


def is_category_ref(ref: str) -> bool:
    """Category/cluster refs (demand evidence) vs plain chart-item refs."""
    return "-cat:" in ref or "-tag:" in ref or "#" in ref


# Map the internal 1-5 scores to readable qualitative words per dimension.
# (The 1-5 integer stays in the DB so ingest.py can enforce the score-spread
# rule — only the display is qualitative.)
SCORE_WORDS = {
    "demand": {1: "Weak", 2: "Weak", 3: "Moderate", 4: "Strong", 5: "Strong"},
    "gap": {1: "Crowded", 2: "Crowded", 3: "Some room", 4: "Wide open", 5: "Wide open"},
    "feasibility": {1: "Hard", 2: "Hard", 3: "Moderate", 4: "Easy", 5: "Easy"},
}


def score_word(val, dim: str) -> str:
    """Jinja filter: {{ score|score_word('demand') }} — value comes first."""
    try:
        return SCORE_WORDS.get(dim, {}).get(int(val), "")
    except (TypeError, ValueError):
        return ""


templates.env.tests["category_ref"] = is_category_ref
templates.env.filters["score_word"] = score_word

_IDEA_SELECT = """SELECT i.id, i.title, i.domain, i.pitch, i.evidence, i.rank,
       i.score_demand, i.score_gap, i.score_feasibility, i.mvp_weeks, i.status,
       i.score_reasons, i.source, i.product_url, i.completed_at, i.shipped_note,
       i.note,
       r.report_date,
       EXISTS(SELECT 1 FROM idea_doc d WHERE d.idea_id = i.id) AS has_spec
       FROM idea i JOIN report r ON r.id = i.report_id"""


def _query_ideas(conn, status: str, domain: str, week: str, sort: str,
                 source: str = "") -> list[dict]:
    q = _IDEA_SELECT + " WHERE 1=1"
    args: list[object] = []
    if source in ("llm", "manual"):
        q += " AND i.source = ?"; args.append(source)
    if status and status != "all":
        q += " AND i.status = ?"; args.append(status)
    if domain:
        q += " AND i.domain = ?"; args.append(domain)
    if week:
        q += " AND r.report_date = ?"; args.append(week)
    if sort == "total":
        q += " ORDER BY (i.score_demand+i.score_gap+i.score_feasibility) DESC, i.rank, i.id"
    elif sort == "newest":
        q += " ORDER BY r.report_date DESC, i.id DESC"
    else:
        q += " ORDER BY i.rank, i.id"
    return [dict(r) for r in conn.execute(q, args).fetchall()]


def _sidebar_counts(conn) -> tuple[list, list]:
    status_counts = [dict(r) for r in conn.execute(
        "SELECT status, COUNT(*) AS count FROM idea GROUP BY status ORDER BY status")]
    week_counts = [dict(r) for r in conn.execute(
        "SELECT r.report_date, COUNT(i.id) AS n FROM idea i "
        "JOIN report r ON r.id = i.report_id "
        "GROUP BY r.report_date ORDER BY r.report_date DESC")]
    return status_counts, week_counts


def _reasons(idea: dict) -> dict:
    raw = idea.get("score_reasons")
    try:
        parsed = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        parsed = {}
    return {k: parsed.get(k) or "" for k in ("demand", "gap", "feasibility")}


def _detail_ctx(idea: dict, list_status: str, domain: str, sort: str, week: str = "",
                source: str = "") -> dict:
    action_vals = {s: json.dumps(
        {"status": s, "list_status": list_status, "domain": domain, "sort": sort,
         "week": week, "source": source})
        for s in VALID_STATUS}
    return {"idea": idea, "reasons": _reasons(idea), "action_vals": action_vals,
            "reopen_vals": json.dumps(
                {"list_status": list_status, "domain": domain, "sort": sort,
                 "week": week, "source": source}),
            "today": datetime.date.today().isoformat(),
            "filters": {"list_status": list_status, "domain": domain, "sort": sort,
                        "week": week, "source": source}}


# ------------------------------------------------------------------ pages --
@app.get("/", response_class=HTMLResponse)
def ideas_board(request: Request, conn=Depends(get_conn),
                status: str = "new", domain: str = "", week: str = "",
                sort: str = "rank", source: str = "", id: str = "0"):
    status = status or "new"
    ideas = _query_ideas(conn, status, domain, week, sort, source)
    selected_id = int(id) if id.isdigit() else 0
    if selected_id == 0 and ideas:
        selected_id = ideas[0]["id"]
    detail = next((i for i in ideas if i["id"] == selected_id), None)
    if detail is None and ideas:
        detail = ideas[0]
    status_counts, week_counts = _sidebar_counts(conn)
    dctx = _detail_ctx(detail, status, domain, sort, week, source) if detail else None
    return templates.TemplateResponse(request, "ideas.html", {
        "ideas": ideas, "selected_id": detail["id"] if detail else None,
        "detail": dctx and dctx["idea"] or None,
        "idea": dctx and dctx["idea"] or None,
        "reasons": dctx and dctx["reasons"] or None,
        "action_vals": dctx and dctx["action_vals"] or None,
        "filters": dctx and dctx["filters"] or {"list_status": status, "domain": domain,
                                               "sort": sort, "week": week, "source": source},
        "status": status, "domain": domain, "week": week, "sort": sort,
        "source": source,
        "status_counts": status_counts, "week_counts": week_counts,
        "active_status": status, "active_week": week,
        "page": "ideas"})


@app.get("/ideas/list", response_class=HTMLResponse)
def ideas_list(request: Request, conn=Depends(get_conn),
               status: str = "new", domain: str = "", week: str = "",
               sort: str = "rank", source: str = ""):
    ideas = _query_ideas(conn, status or "new", domain, week, sort, source)
    selected_id = ideas[0]["id"] if ideas else None
    return templates.TemplateResponse(request, "_idea_list.html", {
        "ideas": ideas, "selected_id": selected_id,
        "status": status, "domain": domain, "sort": sort, "week": week})


@app.get("/ideas/{idea_id}/detail", response_class=HTMLResponse)
def idea_detail(idea_id: int, request: Request, conn=Depends(get_conn),
                list_status: str = "new", domain: str = "", sort: str = "rank",
                week: str = "", source: str = ""):
    r = conn.execute(_IDEA_SELECT + " WHERE i.id = ?", (idea_id,)).fetchone()
    if not r:
        raise HTTPException(404, "idea not found")
    return templates.TemplateResponse(request, "_idea_detail.html",
                                      _detail_ctx(dict(r), list_status, domain, sort, week, source))


@app.get("/ideas/{idea_id}/spec", response_class=HTMLResponse)
def idea_spec(idea_id: int, request: Request, conn=Depends(get_conn), version: int = 0):
    if not conn.execute("SELECT 1 FROM idea WHERE id=?", (idea_id,)).fetchone():
        raise HTTPException(404, "idea not found")
    status = conn.execute("SELECT status FROM idea WHERE id=?", (idea_id,)).fetchone()["status"]
    job = _spec_job(conn, idea_id)
    versions = _spec_versions(conn, idea_id)
    ver = _spec_version(conn, idea_id, version)
    return templates.TemplateResponse(request, "_idea_spec.html", {
        "idea_id": idea_id, "status": status, "job": dict(job) if job else None,
        "has_spec": bool(versions),
        "versions": [v["version"] for v in versions],
        "version": ver, "rendered": render_md(ver["markdown"]) if ver else "",
        "page": "ideas"})


@app.get("/ideas/{idea_id}/note", response_class=HTMLResponse)
def idea_note(idea_id: int, request: Request, conn=Depends(get_conn), version: int = 0):
    if not conn.execute("SELECT 1 FROM idea WHERE id=?", (idea_id,)).fetchone():
        raise HTTPException(404, "idea not found")
    versions = _note_versions(conn, idea_id)
    ver = _note_version(conn, idea_id, version)
    return templates.TemplateResponse(request, "_idea_note.html", {
        "idea_id": idea_id,
        "versions": [v["version"] for v in versions],
        "version": ver, "page": "ideas"})



@app.post("/ideas/{idea_id}/note", response_class=HTMLResponse)
async def html_idea_note(idea_id: int, request: Request):
    form = await request.form()
    note = str(form.get("note") or "")
    conn = db.connect()
    try:
        if not conn.execute("SELECT 1 FROM idea WHERE id=?", (idea_id,)).fetchone():
            raise HTTPException(404, "idea not found")
        db.save_note(conn, idea_id, note)
        versions = _note_versions(conn, idea_id)
        ver = _note_version(conn, idea_id, 0)
    finally:
        conn.close()
    return templates.TemplateResponse(request, "_idea_note.html", {
        "idea_id": idea_id,
        "versions": [v["version"] for v in versions],
        "version": ver, "page": "ideas"})



@app.get("/ideas/{idea_id}/spec/doc", response_class=HTMLResponse)
def spec_doc(idea_id: int, conn=Depends(get_conn), version: int = 0):
    """Standalone page for a concept version: a stored html page if present
    (legacy design docs keep theirs), otherwise a server render of the markdown."""
    if not conn.execute("SELECT 1 FROM idea WHERE id=?", (idea_id,)).fetchone():
        raise HTTPException(404, "idea not found")
    ver = _spec_version(conn, idea_id, version)
    if not ver:
        raise HTTPException(404, "no spec yet")
    if ver.get("html"):
        return HTMLResponse(ver["html"])
    idea = dict(conn.execute(
        "SELECT title, domain, pitch, mvp_weeks FROM idea WHERE id=?", (idea_id,)).fetchone())
    return HTMLResponse(render_concept_doc(ver["markdown"], idea, ver["version"]))


@app.get("/ideas/{idea_id}/spec/download", response_class=PlainTextResponse)
def spec_download(idea_id: int, conn=Depends(get_conn), version: int = 0):
    row = _spec_version(conn, idea_id, version)
    if not row:
        raise HTTPException(404, "no spec yet")
    title = conn.execute("SELECT title FROM idea WHERE id=?", (idea_id,)).fetchone()["title"]
    name = re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-") or "idea"
    return PlainTextResponse(
        row["markdown"], media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="{name}-v{row["version"]}.md"'})


@app.get("/api/ideas/{idea_id}/spec")
def api_spec(idea_id: int, conn=Depends(get_conn), version: int = 0):
    job = _spec_job(conn, idea_id)
    versions = _spec_versions(conn, idea_id)
    ver = _spec_version(conn, idea_id, version)
    return {"job": dict(job) if job else None,
            "versions": [v["version"] for v in versions],
            "spec": None if not ver else {"version": ver["version"], "markdown": ver["markdown"]}}


@app.get("/api/ideas/{idea_id}/spec/job")
def api_spec_job(idea_id: int, conn=Depends(get_conn)):
    job = _spec_job(conn, idea_id)
    return {"job": dict(job) if job else None}


@app.post("/api/ideas/{idea_id}/spec/regenerate", response_class=HTMLResponse)
def spec_regenerate(idea_id: int, request: Request, conn=Depends(get_conn)):
    # Spec generation is only available for ideas in Building status. Moving the
    # idea to Building (feedback API) is what enqueues a spec job.
    info = conn.execute("SELECT status FROM idea WHERE id=?", (idea_id,)).fetchone()
    if not info:
        raise HTTPException(404, "idea not found")
    if info["status"] != "building":
        raise HTTPException(400, "idea must be in Building status to generate a spec")
    db.enqueue_doc_job(conn, idea_id, "regenerate")  # no-op if one is queued/running
    conn.commit()
    return idea_spec(idea_id, request, conn)


@app.post("/api/ideas/{idea_id}/spec/upload", response_class=HTMLResponse)
async def spec_upload(idea_id: int, request: Request, conn=Depends(get_conn),
                      md: UploadFile = File(...)):
    """Accept a user-supplied Markdown spec and store it as the next version.

    Bypasses the LLM-oriented validation in spec_ingest.py (concept schema,
    required sections, word limit, evidence rules) — this is a
    hand-authored doc, so only minimal sanity checks apply. The pretty HTML is
    generated server-side from the uploaded markdown via render_concept_doc().
    """
    info = conn.execute("SELECT status FROM idea WHERE id=?", (idea_id,)).fetchone()
    if not info:
        raise HTTPException(404, "idea not found")
    if info["status"] != "building":
        raise HTTPException(400, "idea must be in Building status to upload a spec")

    data = await md.read()
    try:
        markdown = data.decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(400, "file must be UTF-8 Markdown")
    if not markdown.strip():
        raise HTTPException(400, "file is empty")
    if len(markdown) > 1_000_000:
        raise HTTPException(400, "file too large (max 1 MB)")
    # Minimal sanity: must actually be markdown-shaped (at least one ## section
    # and a few non-empty lines) so it renders sensibly in the doc page.
    if "## " not in markdown or len([l for l in markdown.splitlines() if l.strip()]) < 3:
        raise HTTPException(400, "file must be Markdown with at least one '## ' section")

    idea = dict(conn.execute(
        "SELECT title, domain, pitch, mvp_weeks FROM idea WHERE id=?", (idea_id,)).fetchone())
    version = conn.execute(
        "SELECT COALESCE(MAX(version), 0) FROM idea_doc WHERE idea_id=?",
        (idea_id,)).fetchone()[0] + 1
    html = render_concept_doc(markdown, idea, version)

    started = int(time.time())
    conn.execute(
        "INSERT INTO idea_doc (idea_id, version, decisions, markdown, html, model, created_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (idea_id, version, "{}", markdown, html, "upload", started))
    # A manual upload supersedes any pending LLM generation for this idea: stop
    # queued/running doc_jobs so the tab settles on the uploaded version and no
    # stale job later writes a competing doc.
    conn.execute(
        "UPDATE doc_job SET status='failed', finished_at=?, error='superseded by manual upload' "
        "WHERE idea_id=? AND status IN ('queued','running')",
        (int(time.time()), idea_id))
    conn.commit()

    slug = re.sub(r"[^a-zA-Z0-9]+", "-", idea["title"]).strip("-").lower() or "idea"
    out = config.SPECS_DIR / slug / f"v{version}"
    out.mkdir(parents=True, exist_ok=True)
    (out / "CONCEPT.md").write_text(markdown)
    (out / "CONCEPT.html").write_text(html)
    db.log_run(conn, f"spec:{idea_id}", started, int(time.time()), "ok", 1, "")
    return idea_spec(idea_id, request, conn)


@app.get("/trends", response_class=HTMLResponse)
def trends_page(request: Request, conn=Depends(get_conn),
                domain: str = "", source: str = ""):
    since = int(__import__("time").time()) - 30 * 86400
    q = """SELECT source, category, domain, COUNT(DISTINCT item_id) AS n_items,
                  COUNT(*) AS n_rows
           FROM snapshot WHERE captured_at >= ? AND category IS NOT NULL AND category != ''
           GROUP BY source, category, domain"""
    args: list = [since]
    filters_having = []
    if domain:
        filters_having.append("domain = ?")
        args.append(domain)
    if source:
        filters_having.append("source = ?")
        args.append(source)
    if filters_having:
        q += " HAVING " + " AND ".join(filters_having)
    cats = [dict(r) for r in conn.execute(q, args).fetchall()]
    for c in cats:
        row = conn.execute(
            """SELECT source || ':' || item_id AS ref FROM snapshot
               WHERE source = ? AND category = ? AND metric IN ('review_count','ccu','installs')
                 AND captured_at >= ?
               LIMIT 1""", (c["source"], c["category"], since)).fetchone()
        c["sample_ref"] = row["ref"] if row else None
    return templates.TemplateResponse(request, "trends.html", {
        "categories": cats,
        "domain": domain, "source": source, "page": "trends"})


@app.get("/reports", response_class=HTMLResponse)
def reports_list(request: Request, conn=Depends(get_conn)):
    reports = conn.execute(
        """SELECT id, report_date, summary_md, model, created_at,
                  (SELECT COUNT(*) FROM idea WHERE report_id = report.id) AS n_ideas
           FROM report ORDER BY report_date DESC""").fetchall()
    return templates.TemplateResponse(request, "reports.html", {
        "reports": [dict(r) for r in reports], "page": "reports"})


@app.get("/reports/{date}", response_class=HTMLResponse)
def report_detail(date: str, request: Request, conn=Depends(get_conn)):
    r = conn.execute(
        "SELECT * FROM report WHERE report_date = ?", (date,)).fetchone()
    if not r:
        raise HTTPException(404, f"no report for {date}")
    trends = conn.execute(
        "SELECT * FROM trend WHERE report_id = ?", (r["id"],)).fetchall()
    ideas = conn.execute(
        "SELECT * FROM idea WHERE report_id = ?", (r["id"],)).fetchall()
    return templates.TemplateResponse(request, "report.html", {
        "report": dict(r),
        "trends": [dict(t) for t in trends], "ideas": [dict(i) for i in ideas],
        "page": "reports"})


@app.get("/health", response_class=HTMLResponse)
def health_page(request: Request, conn=Depends(get_conn)):
    rows = conn.execute(
        """SELECT job, started_at, status, rows_written, error, finished_at
           FROM run_log WHERE started_at >= ?
           ORDER BY started_at DESC""",
        (int(time.time()) - 14 * 86400,)).fetchall()
    jobs = {}
    for r in rows:
        d = dict(r)
        d["started_at"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(r["started_at"]))
        if r["finished_at"]:
            d["duration_s"] = max(0, r["finished_at"] - r["started_at"])
        else:
            d["duration_s"] = None
        err = r["error"] or ""
        d["error_full"] = err
        d["error"] = err if len(err) <= 90 else err[:90] + "…"
        jobs.setdefault(r["job"], []).append(d)
    # Keep the page scannable: newest 5 runs per job.
    jobs = {job: runs[:5] for job, runs in jobs.items()}
    return templates.TemplateResponse(request, "health.html", {
        "jobs": jobs, "page": "health"})


# -------------------------------------------------------------------- api --
@app.get("/api/health")
def api_health(conn=Depends(get_conn)):
    rows = conn.execute(
        """SELECT job, MAX(started_at) AS last_run, status, rows_written, error
           FROM run_log GROUP BY job ORDER BY job""").fetchall()
    return {"jobs": [dict(r) for r in rows]}


@app.get("/api/reports")
def api_reports(limit: int = Query(20, ge=1, le=200), conn=Depends(get_conn)):
    rows = conn.execute(
        "SELECT id, report_date, summary_md, model, created_at "
        "FROM report ORDER BY report_date DESC LIMIT ?", (limit,)).fetchall()
    return {"reports": [dict(r) for r in rows]}


@app.get("/api/reports/{date}")
def api_report(date: str, conn=Depends(get_conn)):
    r = conn.execute("SELECT * FROM report WHERE report_date = ?", (date,)).fetchone()
    if not r:
        raise HTTPException(404, f"no report for {date}")
    return {
        "report": dict(r),
        "trends": [dict(t) for t in conn.execute(
            "SELECT * FROM trend WHERE report_id = ?", (r["id"],)).fetchall()],
        "ideas": [dict(i) for i in conn.execute(
            "SELECT * FROM idea WHERE report_id = ?", (r["id"],)).fetchall()],
    }


@app.get("/api/ideas")
def api_ideas(status: str = "", domain: str = "", week: str = "", sort: str = "rank",
              source: str = "", conn=Depends(get_conn)):
    if status and status not in VALID_STATUS and status != "all":
        raise HTTPException(400, f"bad status {status}")
    if source and source not in ("llm", "manual"):
        raise HTTPException(400, f"bad source {source}")
    return {"ideas": _query_ideas(conn, status, domain, week, sort, source)}


@app.get("/api/ideas/counts")
def api_idea_counts(conn=Depends(get_conn)):
    status_counts, week_counts = _sidebar_counts(conn)
    return {"statuses": status_counts, "weeks": week_counts}


class NewIdeaBody(BaseModel):
    title: str
    domain: str
    pitch: str
    evidence: str = "[]"      # JSON array of signal refs (optional)
    mvp_weeks: int | None = None


@app.post("/api/ideas")
def create_manual_idea(body: NewIdeaBody, conn=Depends(get_conn)):
    """Submit a user-authored idea (source='manual'). Hangs it on the most
    recent report so it participates in status/building/spec like any other."""
    idea_id = _create_manual_idea(conn, title=body.title, domain=body.domain,
                                  pitch=body.pitch, evidence=body.evidence,
                                  mvp_weeks=body.mvp_weeks)
    return {"ok": True, "idea_id": idea_id, "source": "manual"}


class UpdateIdeaBody(BaseModel):
    title: str
    domain: str
    pitch: str
    evidence: str = "[]"
    mvp_weeks: int | None = None
    score_demand: int | None = None
    score_gap: int | None = None
    score_feasibility: int | None = None


@app.put("/api/ideas/{idea_id}")
def update_manual_idea(idea_id: int, body: UpdateIdeaBody, conn=Depends(get_conn)):
    """Edit a *manual* idea (source='manual' only). LLM ideas are locked — their
    fields/scores derive from the weekly report and must stay consistent with it."""
    title, pitch, parsed_evidence, mvp_weeks, s_d, s_g, s_f = _validate_idea_fields(
        title=body.title, domain=body.domain, pitch=body.pitch, evidence=body.evidence,
        mvp_weeks=body.mvp_weeks, score_demand=body.score_demand,
        score_gap=body.score_gap, score_feasibility=body.score_feasibility)
    try:
        db.update_idea(conn, idea_id, title=title, domain=body.domain, pitch=pitch,
                       evidence=parsed_evidence, mvp_weeks=mvp_weeks,
                       score_demand=s_d, score_gap=s_g, score_feasibility=s_f)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True, "idea_id": idea_id, "source": "manual"}


def _create_manual_idea(conn, *, title: str, domain: str, pitch: str,
                        evidence: str = "[]", mvp_weeks: int | None = None) -> int:
    """Shared validation + insert for the JSON API and the HTML form."""
    title, pitch, parsed_evidence, mvp_weeks, *_ = _validate_idea_fields(
        title=title, domain=domain, pitch=pitch, evidence=evidence, mvp_weeks=mvp_weeks)
    try:
        return db.create_idea(conn, title, domain, pitch,
                              evidence=parsed_evidence, mvp_weeks=mvp_weeks)
    except RuntimeError as exc:
        raise HTTPException(409, str(exc))  # no report yet


def _validate_idea_fields(*, title: str, domain: str, pitch: str,
                          evidence: str = "[]", mvp_weeks: int | None = None,
                          score_demand: int | None = None,
                          score_gap: int | None = None,
                          score_feasibility: int | None = None):
    """Shared title/domain/pitch/evidence/mvp/score validation. Returns the
    normalized values: (title, pitch, parsed_evidence, mvp_weeks,
    score_demand, score_gap, score_feasibility)."""
    title = (title or "").strip()
    pitch = (pitch or "").strip()
    if not title:
        raise HTTPException(400, "title is required")
    if domain not in {"game", "app"}:
        raise HTTPException(400, "domain must be 'game' or 'app'")
    if not pitch:
        raise HTTPException(400, "pitch is required")
    parsed_evidence = json.loads(evidence or "[]")
    if not isinstance(parsed_evidence, list):
        raise HTTPException(400, "evidence must be a JSON array")
    if mvp_weeks is not None and (mvp_weeks < 0 or mvp_weeks > 260):
        raise HTTPException(400, "mvp_weeks must be 0-260")
    for name, val in (("demand", score_demand), ("gap", score_gap),
                      ("feasibility", score_feasibility)):
        if val is not None and val not in (1, 2, 3, 4, 5):
            raise HTTPException(400, f"score_{name} must be 1-5")
    return title, pitch, parsed_evidence, mvp_weeks, score_demand, score_gap, score_feasibility


# HTMX: submit a manual idea, then return out-of-band fragments (list, detail,
# sidebar) so the board shows the new idea without a full page reload.
@app.post("/ideas/new", response_class=HTMLResponse)
async def new_idea_form(request: Request):
    form = await request.form()
    list_status = str(form.get("list_status") or "new")
    domain = str(form.get("domain") or "")
    sort = str(form.get("sort") or "rank")
    week = str(form.get("week") or "")
    source = str(form.get("source") or "")

    conn = db.connect()  # own connection: async handlers run on the event-loop thread
    try:
        _mvp_raw = form.get("mvp_weeks")
        _mvp_weeks = None
        if isinstance(_mvp_raw, str) and _mvp_raw.strip():
            try:
                _mvp_weeks = int(_mvp_raw)
            except ValueError:
                _mvp_weeks = None  # _create_manual_idea rejects out-of-range, keeps None as "not scored"
        idea_id = _create_manual_idea(
            conn, title=str(form.get("title") or ""),
            domain=str(form.get("domain") or ""),
            pitch=str(form.get("pitch") or ""),
            evidence=str(form.get("evidence") or "[]"),
            mvp_weeks=_mvp_weeks)

        env = templates.env
        ideas = _query_ideas(conn, list_status, domain, week, sort, source)
        # select the just-created idea (or the first if filtering excludes it)
        next_idea = next((i for i in ideas if i["id"] == idea_id), ideas[0] if ideas else None)
        list_html = env.get_template("_idea_list.html").render(
            ideas=ideas, selected_id=next_idea["id"] if next_idea else None,
            status=list_status, domain=domain, sort=sort, week=week)
        detail_html = (env.get_template("_idea_detail.html").render(
            _detail_ctx(next_idea, list_status, domain, sort, week, source))
            if next_idea else '<p class="empty">Select an idea.</p>')
        status_counts, week_counts = _sidebar_counts(conn)
        sidebar_html = env.get_template("_idea_sidebar.html").render(
            status_counts=status_counts, week_counts=week_counts,
            active_status=list_status, active_week=week, domain=domain, sort=sort,
            status=list_status)
    finally:
        conn.close()

    resp = (
        f'<div id="idea-list" hx-swap-oob="true">{list_html}</div>'
        f'<div id="idea-detail" hx-swap-oob="true">{detail_html}</div>'
        f'<div id="idea-sidebar" hx-swap-oob="true">{sidebar_html}</div>')
    return HTMLResponse(resp)


# HTMX: edit a manual idea (manual-only), then refresh list + detail + sidebar.
@app.post("/ideas/{idea_id}/edit", response_class=HTMLResponse)
async def edit_idea_form(idea_id: int, request: Request):
    form = await request.form()
    list_status = str(form.get("list_status") or "new")
    domain = str(form.get("domain") or "")
    sort = str(form.get("sort") or "rank")
    week = str(form.get("week") or "")
    source = str(form.get("source") or "")

    conn = db.connect()  # own connection: async handlers run on the event-loop thread
    try:
        _mvp_raw = form.get("mvp_weeks")
        _mvp_weeks = None
        if isinstance(_mvp_raw, str) and _mvp_raw.strip():
            try:
                _mvp_weeks = int(_mvp_raw)
            except ValueError:
                _mvp_weeks = None
        def _s(name):
            v = form.get(name)
            if isinstance(v, str) and v.strip():
                try:
                    return int(v)
                except ValueError:
                    return None
            return None
        try:
            _evidence = json.loads(str(form.get("evidence") or "[]"))
            if not isinstance(_evidence, list):
                raise HTTPException(400, "evidence must be a JSON array")
            db.update_idea(
                conn, idea_id, title=str(form.get("title") or ""),
                domain=str(form.get("domain") or ""),
                pitch=str(form.get("pitch") or ""),
                evidence=_evidence,
                mvp_weeks=_mvp_weeks,
                score_demand=_s("score_demand"), score_gap=_s("score_gap"),
                score_feasibility=_s("score_feasibility"))
        except ValueError as exc:
            raise HTTPException(400, str(exc))

        env = templates.env
        ideas = _query_ideas(conn, list_status, domain, week, sort, source)
        next_idea = next((i for i in ideas if i["id"] == idea_id), ideas[0] if ideas else None)
        list_html = env.get_template("_idea_list.html").render(
            ideas=ideas, selected_id=next_idea["id"] if next_idea else None,
            status=list_status, domain=domain, sort=sort, week=week)
        detail_html = (env.get_template("_idea_detail.html").render(
            _detail_ctx(next_idea, list_status, domain, sort, week, source))
            if next_idea else '<p class="empty">Select an idea.</p>')
        status_counts, week_counts = _sidebar_counts(conn)
        sidebar_html = env.get_template("_idea_sidebar.html").render(
            status_counts=status_counts, week_counts=week_counts,
            active_status=list_status, active_week=week, domain=domain, sort=sort,
            status=list_status)
    finally:
        conn.close()

    resp = (
        f'<div id="idea-list" hx-swap-oob="true">{list_html}</div>'
        f'<div id="idea-detail" hx-swap-oob="true">{detail_html}</div>'
        f'<div id="idea-sidebar" hx-swap-oob="true">{sidebar_html}</div>')
    return HTMLResponse(resp)


class FeedbackBody(BaseModel):
    status: str
    note: str | None = None


class NoteBody(BaseModel):
    note: str | None = None

@app.post("/api/ideas/{idea_id}/note")
def api_idea_note(idea_id: int, body: NoteBody, conn=Depends(get_conn)):
    if not conn.execute("SELECT 1 FROM idea WHERE id=?", (idea_id,)).fetchone():
        raise HTTPException(404, "idea not found")
    version = db.save_note(conn, idea_id, body.note or "")
    return {"ok": True, "idea_id": idea_id, "note": (body.note or "").strip(),
            "version": version}


@app.post("/api/ideas/{idea_id}/feedback")
def post_feedback(idea_id: int, body: FeedbackBody, conn=Depends(get_conn)):
    if body.status not in VALID_STATUS:
        raise HTTPException(400, f"bad status {body.status}")
    idea = conn.execute("SELECT id FROM idea WHERE id = ?", (idea_id,)).fetchone()
    if not idea:
        raise HTTPException(404, "idea not found")
    conn.execute(
        "INSERT INTO feedback (idea_id, status, note, created_at) VALUES (?,?,?,?)",
        (idea_id, body.status, body.note, int(__import__("time").time())))
    conn.execute("UPDATE idea SET status = ? WHERE id = ?", (body.status, idea_id))
    if body.status == "building":
        db.enqueue_doc_job(conn, idea_id)  # dedupes queued/running; no-op if one exists
    db.save_note(conn, idea_id, body.note or "")  # replace note + append history
    conn.commit()
    return {"ok": True, "idea_id": idea_id, "status": body.status}


# HTMX: write feedback, then return three out-of-band fragments (list, detail,
# sidebar) so the view updates in place and the next idea is auto-selected.
@app.post("/ideas/{idea_id}/feedback", response_class=HTMLResponse)
async def html_feedback(idea_id: int, request: Request):
    form = await request.form()
    status = str(form.get("status") or "")
    note = str(form.get("note") or "")
    list_status = str(form.get("list_status") or "new")
    domain = str(form.get("domain") or "")
    sort = str(form.get("sort") or "rank")
    week = str(form.get("week") or "")
    source = str(form.get("source") or "")
    if not status or status not in VALID_STATUS:
        raise HTTPException(400, f"bad status {status}")

    conn = db.connect()  # own connection: async handlers run on the event-loop thread
    try:
        idea = conn.execute("SELECT id FROM idea WHERE id = ?", (idea_id,)).fetchone()
        if not idea:
            raise HTTPException(404, "idea not found")
        conn.execute(
            "INSERT INTO feedback (idea_id, status, note, created_at) VALUES (?,?,?,?)",
            (idea_id, status, note, int(time.time())))
        conn.execute("UPDATE idea SET status = ? WHERE id = ?", (status, idea_id))
        if status == "building":
            db.enqueue_doc_job(conn, idea_id)
        db.save_note(conn, idea_id, note)  # replace note + append history
        conn.commit()

        env = templates.env
        ideas = _query_ideas(conn, list_status, domain, week, sort)
        next_idea = ideas[0] if ideas else None
        list_html = env.get_template("_idea_list.html").render(
            ideas=ideas, selected_id=next_idea["id"] if next_idea else None,
            status=list_status, domain=domain, sort=sort, week=week)
        detail_html = (env.get_template("_idea_detail.html").render(
            _detail_ctx(next_idea, list_status, domain, sort, week, source))
            if next_idea else '<p class="empty">Select an idea.</p>')
        status_counts, week_counts = _sidebar_counts(conn)
        sidebar_html = env.get_template("_idea_sidebar.html").render(
            status_counts=status_counts, week_counts=week_counts,
            active_status=list_status, active_week=week, domain=domain, sort=sort,
            status=list_status)
    finally:
        conn.close()

    resp = (
        f'<div id="idea-list" hx-swap-oob="true">{list_html}</div>'
        f'<div id="idea-detail" hx-swap-oob="true">{detail_html}</div>'
        f'<div id="idea-sidebar" hx-swap-oob="true">{sidebar_html}</div>')
    return HTMLResponse(resp)


# ---- finish an idea (status -> done) + reopen (done -> building) ----

def _validate_done_fields(*, product_url: str = "", completed_at: str = "",
                          shipped_note: str = "") -> tuple[str, str, str]:
    """Shared validation for the JSON and HTMX mark-done paths. product_url
    must be http(s) if present; completed_at must be a YYYY-MM-DD date if
    present. Returns the trimmed values."""
    product_url = (product_url or "").strip()
    completed_at = (completed_at or "").strip()
    shipped_note = (shipped_note or "").strip()
    if product_url and not product_url.startswith(("http://", "https://")):
        raise HTTPException(400, "product_url must be an http(s) URL")
    if completed_at:
        try:
            datetime.date.fromisoformat(completed_at)
        except ValueError:
            raise HTTPException(400, "completed_at must be YYYY-MM-DD")
    return product_url, completed_at, shipped_note


def _board_oob(conn, *, list_status: str, domain: str, sort: str, week: str,
               source: str) -> HTMLResponse:
    """Render the three out-of-band fragments (list, detail, sidebar) that
    every HTMX write path returns so the board refreshes without a reload."""
    env = templates.env
    ideas = _query_ideas(conn, list_status, domain, week, sort, source)
    next_idea = ideas[0] if ideas else None
    list_html = env.get_template("_idea_list.html").render(
        ideas=ideas, selected_id=next_idea["id"] if next_idea else None,
        status=list_status, domain=domain, sort=sort, week=week)
    detail_html = (env.get_template("_idea_detail.html").render(
        _detail_ctx(next_idea, list_status, domain, sort, week, source))
        if next_idea else '<p class="empty">Select an idea.</p>')
    status_counts, week_counts = _sidebar_counts(conn)
    sidebar_html = env.get_template("_idea_sidebar.html").render(
        status_counts=status_counts, week_counts=week_counts,
        active_status=list_status, active_week=week, domain=domain, sort=sort,
        status=list_status)
    return HTMLResponse(
        f'<div id="idea-list" hx-swap-oob="true">{list_html}</div>'
        f'<div id="idea-detail" hx-swap-oob="true">{detail_html}</div>'
        f'<div id="idea-sidebar" hx-swap-oob="true">{sidebar_html}</div>')


class DoneBody(BaseModel):
    product_url: str = ""
    completed_at: str = ""
    shipped_note: str = ""


@app.post("/api/ideas/{idea_id}/done")
def mark_idea_done_api(idea_id: int, body: DoneBody, conn=Depends(get_conn)):
    """Mark any idea done, capturing the finish info. Any status -> done."""
    product_url, completed_at, shipped_note = _validate_done_fields(
        product_url=body.product_url, completed_at=body.completed_at,
        shipped_note=body.shipped_note)
    try:
        db.mark_idea_done(conn, idea_id, product_url=product_url,
                          completed_at=completed_at, shipped_note=shipped_note)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True, "idea_id": idea_id, "status": "done"}


@app.post("/api/ideas/{idea_id}/reopen")
def reopen_idea_api(idea_id: int, conn=Depends(get_conn)):
    """Move a done idea back to building (no new spec job)."""
    try:
        db.reopen_idea(conn, idea_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True, "idea_id": idea_id, "status": "building"}


@app.post("/ideas/{idea_id}/done", response_class=HTMLResponse)
async def done_idea_form(idea_id: int, request: Request):
    form = await request.form()
    list_status = str(form.get("list_status") or "new")
    domain = str(form.get("domain") or "")
    sort = str(form.get("sort") or "rank")
    week = str(form.get("week") or "")
    source = str(form.get("source") or "")
    product_url, completed_at, shipped_note = _validate_done_fields(
        product_url=str(form.get("product_url") or ""),
        completed_at=str(form.get("completed_at") or ""),
        shipped_note=str(form.get("shipped_note") or ""))

    conn = db.connect()  # own connection: async handlers run on the event-loop thread
    try:
        try:
            db.mark_idea_done(conn, idea_id, product_url=product_url,
                              completed_at=completed_at, shipped_note=shipped_note)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        return _board_oob(conn, list_status=list_status, domain=domain,
                          sort=sort, week=week, source=source)
    finally:
        conn.close()


@app.post("/ideas/{idea_id}/reopen", response_class=HTMLResponse)
async def reopen_idea_form(idea_id: int, request: Request):
    form = await request.form()
    list_status = str(form.get("list_status") or "new")
    domain = str(form.get("domain") or "")
    sort = str(form.get("sort") or "rank")
    week = str(form.get("week") or "")
    source = str(form.get("source") or "")

    conn = db.connect()  # own connection: async handlers run on the event-loop thread
    try:
        try:
            db.reopen_idea(conn, idea_id)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        return _board_oob(conn, list_status=list_status, domain=domain,
                          sort=sort, week=week, source=source)
    finally:
        conn.close()


@app.get("/api/trends/series")
def api_series(ref: str = Query(...), metric: str = "review_count",
               days: int = Query(30, ge=1, le=365), conn=Depends(get_conn)):
    source, item_id = parse_ref(ref)
    rows = conn.execute(
        """SELECT captured_at, value FROM snapshot
           WHERE source = ? AND item_id = ? AND metric = ?
             AND captured_at >= ?
           ORDER BY captured_at""",
        (source, item_id, metric, int(__import__("time").time()) - days * 86400)).fetchall()
    return {"ref": ref, "metric": metric,
            "points": [{"t": r["captured_at"], "v": r["value"]} for r in rows]}