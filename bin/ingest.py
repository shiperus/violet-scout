"""Validate and insert a weekly Violet Scout report.

Usage: python3 bin/ingest.py /tmp/report.json [--trends /tmp/trends.json]

Checks, in order (a failure exits non-zero with an actionable message):
  1. JSON parses and matches schema/report.schema.json (jsonschema), ideas are
     exactly 10 with 5 per domain.
  2. Every idea `evidence` ref exists in this week's trends.json.
  3. No idea title is a near-duplicate (Levenshtein ratio > 0.85) of the last
     8 weeks' ideas.
  4. Insert report/trend/idea in one transaction, write run_log ('scout:weekly'),
     print the Telegram digest (plain text template, not LLM-generated).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from difflib import SequenceMatcher
from pathlib import Path

import jsonschema

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import db  # noqa: E402
import config  # noqa: E402

REPORT_SCHEMA = json.loads(
    (Path(__file__).resolve().parent.parent / "schema" / "report.schema.json").read_text())
NEAR_DUP_RATIO = 0.85


def _collect_refs(trends: dict) -> set[str]:
    refs: set[str] = set()
    for section in ("rising_items", "new_entrants"):
        for e in trends.get(section, []):
            if e.get("ref"):
                refs.add(e["ref"])
    for sec in ("rising_categories", "new_categories", "complaint_clusters"):
        for e in trends.get(sec, []):
            if e.get("ref"):
                refs.add(e["ref"])
    return refs


def _category_refs(trends: dict) -> set[str]:
    """Refs that establish demand/gap evidence: rising/new categories and
    complaint clusters. Chart entries alone (rising_items/new_entrants) are not
    enough — an idea must cite at least one of these."""
    out: set[str] = set()
    for sec in ("rising_categories", "new_categories", "complaint_clusters"):
        for e in trends.get(sec, []):
            if e.get("ref"):
                out.add(e["ref"])
    return out


class IngestError(Exception):
    pass


def validate_report(report: dict, trends: dict, recent_titles: list[str]) -> None:
    # 1. Schema.
    try:
        jsonschema.validate(instance=report, schema=REPORT_SCHEMA)
    except jsonschema.ValidationError as exc:
        raise IngestError(f"schema: {list(exc.path) or '<root>'}: {exc.message}")

    # Exactly 10 ideas, 5 per domain.
    games = sum(1 for i in report["ideas"] if i["domain"] == "game")
    apps = sum(1 for i in report["ideas"] if i["domain"] == "app")
    if games != 5 or apps != 5:
        raise IngestError(f"ideas must be exactly 5 game + 5 app (got {games} game, {apps} app)")

    # 2. Evidence refs exist in this week's trends.json.
    refs = _collect_refs(trends)
    for i, idea in enumerate(report["ideas"]):
        for j, ref in enumerate(idea["evidence"]):
            if ref not in refs:
                raise IngestError(
                    f"ideas[{i}].evidence[{j}]: ref '{ref}' not in trends.json")

    # 4. Evidence strength: each idea must cite at least one category-level or
    #    complaint-cluster ref — chart entries alone don't prove demand/gap.
    cat_refs = _category_refs(trends)
    for i, idea in enumerate(report["ideas"]):
        if not any(ref in cat_refs for ref in idea["evidence"]):
            raise IngestError(
                f"ideas[{i}].evidence: needs at least 1 ref from rising_categories, "
                f"new_categories or complaint_clusters (got: {', '.join(idea['evidence'])})")

    # 5. Ranking: within each domain, ranks are exactly 1..5 with no ties.
    for domain in ("game", "app"):
        ranks = sorted(i["rank"] for i in report["ideas"] if i["domain"] == domain)
        if ranks != [1, 2, 3, 4, 5]:
            raise IngestError(
                f"{domain} ideas: ranks must be exactly [1,2,3,4,5] (got {ranks})")

    # 6. Score spread: within each domain, each dimension uses >= 3 distinct values.
    for domain in ("game", "app"):
        domain_ideas = [i for i in report["ideas"] if i["domain"] == domain]
        for dim in ("demand", "gap", "feasibility"):
            distinct = sorted({i["scores"][dim] for i in domain_ideas})
            if len(distinct) < 3:
                raise IngestError(
                    f"{domain} ideas: score '{dim}' uses only {len(distinct)} "
                    f"distinct value(s) {distinct}; need at least 3")

    # 7. No near-duplicate titles against the last 8 weeks.
    for idea in report["ideas"]:
        for prev in recent_titles:
            if SequenceMatcher(None, idea["title"].lower(), prev.lower()).ratio() > NEAR_DUP_RATIO:
                raise IngestError(
                    f"ideas[title='{idea['title']}'] near-duplicates previous idea "
                    f"'{prev}' (ratio > {NEAR_DUP_RATIO})")


def telegram_digest(report: dict, trends: dict) -> str:
    lines = [f"Violet Scout · week of {report['report_date']}", ""]
    lines.append("Rising")
    for t in report["trends"][:5]:
        why = f" · {t['why']}" if t.get("why") else ""
        pct = f"{round(t['change_7d'] * 100)}%" if t.get("change_7d") is not None else "n/a"
        lines.append(f"• {t['name']} ({t['domain']}) {pct}{why}")
    lines.append("")
    lines.append("Top ideas")
    for n, idea in enumerate(report["ideas"][:5], start=1):
        s = idea["scores"]
        lines.append(f"{n}. {idea['title']} ({idea['domain']}) · "
                     f"D{s['demand']} G{s['gap']} F{s['feasibility']} · ~{idea['mvp_weeks']} wk")
    lines.append("")
    lines.append(f"Full report: {config.TS_PUBLIC_URL}/reports/{report['report_date']}")
    return "\n".join(lines)


def ingest(report: dict, trends: dict, digest_out=None) -> int:
    conn = db.connect()
    status = "failed"
    error = None
    rows_written = 0
    started = int(time.time())
    report_id = None
    digest = ""
    begun = False
    try:
        recent_titles = [r["title"] for r in conn.execute(
            """SELECT title FROM idea ORDER BY id DESC LIMIT 8""").fetchall()]
        validate_report(report, trends, recent_titles)
        digest = telegram_digest(report, trends)
        digest_out(digest) if digest_out else print(digest)

        # 4. Insert in one transaction.
        conn.execute("BEGIN")
        begun = True
        cur = conn.execute(
            """INSERT INTO report (report_date, summary_md, raw_json, model, trends_json, created_at)
               VALUES (?,?,?,?,?,?)""",
            (report["report_date"], report["summary_md"], json.dumps(report),
             report.get("model"), json.dumps(trends), int(time.time())))
        report_id = cur.lastrowid

        for t in report["trends"]:
            conn.execute(
                """INSERT INTO trend (report_id,name,domain,change_7d,why,sources)
                   VALUES (?,?,?,?,?,?)""",
                (report_id, t["name"], t["domain"], t.get("change_7d"), t.get("why"),
                 json.dumps(t.get("sources", []))))
        for idea in report["ideas"]:
            conn.execute(
                """INSERT INTO idea (report_id,title,domain,pitch,evidence,rank,
                                     score_demand,score_gap,score_feasibility,score_reasons,mvp_weeks,source)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,'llm')""",
                (report_id, idea["title"], idea["domain"], idea["pitch"],
                 json.dumps(idea["evidence"]), idea["rank"],
                 idea["scores"]["demand"], idea["scores"]["gap"],
                 idea["scores"]["feasibility"], json.dumps(idea.get("score_reasons", {})),
                 idea["mvp_weeks"]))
        conn.execute("COMMIT")
        status = "ok"
        rows_written = 1 + len(report["trends"]) + len(report["ideas"])
    except Exception as exc:  # include jsonschema/IngestError; must roll back
        if begun:
            conn.execute("ROLLBACK")
        status = "failed"
        error = str(exc)
        if isinstance(exc, IngestError):
            # validation failures are silent-ish: print for the agent, no digest
            print(f"Violet Scout: ingest failed: {exc}")
        else:
            print(f"Violet Scout: ingest unexpected error: {exc}")
    finally:
        db.log_run(conn, "scout:weekly", started, int(time.time()),
                   status, rows_written, error)
        conn.close()
    return 0 if status == "ok" else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("report", help="path to the report JSON to ingest")
    ap.add_argument("--trends", default="/tmp/trends.json")
    args = ap.parse_args(argv)

    try:
        report = json.loads(Path(args.report).read_text())
        trends = json.loads(Path(args.trends).read_text())
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Violet Scout: could not read input: {exc}")
        return 1

    # IngestError → print the actionable message (not the digest)
    return ingest(report, trends)


if __name__ == "__main__":
    sys.exit(main())