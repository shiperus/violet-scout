"""Portfolio export (v6): snapshot every DONE idea into a portable JSON file.

Writes a self-contained folder (config.PORTFOLIO_OUT, default
<repo>/data/export/):

  portfolio.json          the data contract (see SCHEMA_VERSION below)
  specs/<slug>/v<N>/DESIGN.html   copies of each done idea's latest spec doc

The JSON is the ONLY contract with a future portfolio website — it carries the
fields captured when an idea was marked done (product_url/completed_at/
shipped_note), the D/G/F scores as words AND integers, and a reference to the
copied spec doc. `schema_version` lets the site code against a stable shape.
Run it any time; it overwrites the folder with a fresh snapshot.

Usage: .venv/bin/python bin/export_portfolio.py
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402
import db  # noqa: E402

# Bump when the JSON shape changes incompatibly; consumers should key off this.
SCHEMA_VERSION = 1

# Same qualitative word ladder the dashboard displays (dashboard/app.py).
SCORE_WORDS = {
    "demand": {1: "Weak", 2: "Weak", 3: "Moderate", 4: "Strong", 5: "Strong"},
    "gap": {1: "Crowded", 2: "Crowded", 3: "Some room", 4: "Wide open", 5: "Wide open"},
    "feasibility": {1: "Hard", 2: "Hard", 3: "Moderate", 4: "Easy", 5: "Easy"},
}

_SCORE_COLS = ("score_demand", "score_gap", "score_feasibility")


def _score_entry(row: dict, col: str) -> dict | None:
    """{value, word} for a score column, or None when unrated (NULL)."""
    val = row.get(col)
    if val is None:
        return None
    dim = col.replace("score_", "")
    return {"value": int(val), "word": SCORE_WORDS[dim].get(int(val), "")}


def _slug(title: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", title).strip("-").lower()
    return s or "idea"


def _latest_spec_version(conn, idea_id: int) -> int | None:
    row = conn.execute(
        "SELECT MAX(version) AS v FROM idea_doc WHERE idea_id=?", (idea_id,)).fetchone()
    return row["v"] if row and row["v"] is not None else None


def export(conn, out_dir: Path, specs_dir: Path) -> dict:
    """Write portfolio.json + copy spec docs. Returns the JSON payload."""
    out_dir.mkdir(parents=True, exist_ok=True)

    rows = conn.execute(
        """SELECT i.id, i.title, i.domain, i.pitch, i.mvp_weeks, i.source,
                  i.product_url, i.completed_at, i.shipped_note,
                  i.score_demand, i.score_gap, i.score_feasibility,
                  r.report_date
           FROM idea i JOIN report r ON r.id = i.report_id
           WHERE i.status = 'done'
           ORDER BY i.completed_at DESC, i.id DESC""").fetchall()

    ideas = []
    for r in rows:
        idea = dict(r)
        entry = {
            "id": idea["id"],
            "title": idea["title"],
            "domain": idea["domain"],
            "pitch": idea["pitch"],
            "mvp_weeks": idea["mvp_weeks"],
            "source": idea["source"],
            "report_date": idea["report_date"],
            "scores": {c.replace("score_", ""): _score_entry(idea, c)
                       for c in _SCORE_COLS},
            "product_url": idea["product_url"],
            "completed_at": idea["completed_at"],
            "shipped_note": idea["shipped_note"],
            "spec": None,
        }

        version = _latest_spec_version(conn, idea["id"])
        if version:
            rel = Path("specs") / _slug(idea["title"]) / f"v{version}" / "DESIGN.html"
            src = specs_dir / _slug(idea["title"]) / f"v{version}" / "DESIGN.html"
            if src.exists():
                dst = out_dir / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(src.read_bytes())
                entry["spec"] = {"version": version, "html_file": rel.as_posix()}

        ideas.append(entry)

    payload = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "count": len(ideas),
        "ideas": ideas,
    }
    (out_dir / "portfolio.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    return payload


def main(argv: list[str] | None = None) -> int:
    conn = db.connect()
    try:
        export(conn, config.PORTFOLIO_OUT, config.SPECS_DIR)
    finally:
        conn.close()
    print(f"portfolio.json -> {config.PORTFOLIO_OUT / 'portfolio.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
