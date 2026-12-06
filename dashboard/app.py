"""Trend Scout dashboard — FastAPI + HTMX, reads SQLite (WAL).

Pages: ideas board (/), trends (/trends), reports (/reports, /reports/{date}),
run health (/health). JSON API for a future Android client under /api/*.
The app writes ONLY to `feedback` and `idea.status`; everything else is read.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

import db  # noqa: E402
import config  # noqa: E402

def pct(v):
    return f"{round(v * 100)}%" if v is not None else "n/a"


app = FastAPI(title="Trend Scout", version="0.1.0")
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
templates.env.filters["fromjson"] = json.loads
templates.env.filters["pct"] = pct

VALID_STATUS = {"new", "liked", "rejected", "building", "archived"}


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


# ------------------------------------------------------------------ pages --
@app.get("/", response_class=HTMLResponse)
def ideas_board(request: Request, conn=Depends(get_conn)):
    rows = conn.execute(
        """SELECT i.id, i.title, i.domain, i.pitch, i.evidence, i.status,
                  i.score_demand, i.score_gap, i.score_feasibility, i.mvp_weeks,
                  r.report_date
           FROM idea i JOIN report r ON r.id = i.report_id
           ORDER BY r.report_date DESC, i.id DESC""").fetchall()
    columns = {s: [dict(r) for r in rows if r["status"] == s] for s in VALID_STATUS}
    return templates.TemplateResponse(request, "ideas.html", {
        "columns": columns, "statuses": sorted(VALID_STATUS),
        "page": "ideas"})


@app.get("/trends", response_class=HTMLResponse)
def trends_page(request: Request, conn=Depends(get_conn),
                domain: str = "", source: str = ""):
    since = int(__import__("time").time()) - 30 * 86400
    q = """SELECT source, category, domain, COUNT(DISTINCT item_id) AS n_items,
                  COUNT(*) AS n_rows
           FROM snapshot WHERE captured_at >= ? AND category IS NOT NULL AND category != ''
           GROUP BY source, category, domain"""
    args = [since]
    if domain:
        q += " HAVING domain = ?"
        args.append(domain)
    if source:
        q += " AND source = ?" if "HAVING" in q else ""
        args.append(source)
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
def api_ideas(status: str = "", domain: str = "", conn=Depends(get_conn)):
    q = "SELECT i.*, r.report_date FROM idea i JOIN report r ON r.id = i.report_id WHERE 1=1"
    args = []
    if status:
        if status not in VALID_STATUS:
            raise HTTPException(400, f"bad status {status}")
        q += " AND i.status = ?"
        args.append(status)
    if domain:
        q += " AND i.domain = ?"
        args.append(domain)
    q += " ORDER BY r.report_date DESC, i.id DESC"
    rows = conn.execute(q, args).fetchall()
    return {"ideas": [dict(r) for r in rows]}


class FeedbackBody(BaseModel):
    status: str
    note: str | None = None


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
    conn.commit()
    return {"ok": True, "idea_id": idea_id, "status": body.status}


# HTMX fragment: same write, returns the updated card
@app.post("/ideas/{idea_id}/feedback", response_class=HTMLResponse)
async def html_feedback(idea_id: int, request: Request):
    form = await request.form()
    status = form.get("status")
    note = form.get("note")
    if not status or status not in VALID_STATUS:
        raise HTTPException(400, f"bad status {status}")
    conn = db.connect()  # own connection: async handlers run on the event-loop thread
    try:
        idea = conn.execute("SELECT * FROM idea WHERE id = ?", (idea_id,)).fetchone()
        if not idea:
            raise HTTPException(404, "idea not found")
        conn.execute(
            "INSERT INTO feedback (idea_id, status, note, created_at) VALUES (?,?,?,?)",
            (idea_id, status, note, int(__import__("time").time())))
        conn.execute("UPDATE idea SET status = ? WHERE id = ?", (status, idea_id))
        conn.commit()
        card = dict(idea, status=status)
    finally:
        conn.close()
    return templates.TemplateResponse(request, "_idea_card.html", {
        "idea": card, "statuses": sorted(VALID_STATUS)})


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