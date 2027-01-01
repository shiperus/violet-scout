"""Build /tmp/spec/<job_id>/context.json for the idea-concept skill (v3).

Resolves a queued/running doc_job into a single JSON file the LLM reads, so it
never queries the DB directly. Includes the idea, its scores/reasons, the
current operator note, the trend evidence resolved from the report's
stored trends.json, the previous spec (when regenerating), next version number,
and the stack options per domain.

Usage: python3 bin/spec_context.py <job_id>
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import db  # noqa: E402
import config  # noqa: E402

STACK_OPTIONS = {
    "game": ["Godot 4 + C#", "Unity + C#", "Unreal Engine (C++/Blueprints)"],
    "app": ["Kotlin + Jetpack Compose (Android)", "Kotlin Multiplatform + Compose Multiplatform",
            "Flutter + Dart"],
}

_EVIDENCE_SECTIONS = ("rising_categories", "new_categories", "complaint_clusters")


def resolve_evidence(trends: dict, idea: dict) -> list[dict]:
    """Map each idea evidence ref to its stored trend value + kind."""
    refmap: dict[str, tuple[str, dict]] = {}
    for sec in _EVIDENCE_SECTIONS + ("rising_items", "new_entrants"):
        for e in trends.get(sec, []):
            if e.get("ref"):
                refmap.setdefault(e["ref"], (sec, e))
    out = []
    for ref in json.loads(idea["evidence"] or "[]"):
        kind, entry = refmap.get(ref, ("unknown", {}))
        out.append({
            "ref": ref,
            "kind": kind,
            "change_7d": entry.get("change_7d"),
            "count": entry.get("count"),
            "samples": entry.get("samples", []),
            "items": entry.get("items"),
        })
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("job_id", type=int)
    args = ap.parse_args(argv)

    conn = db.connect()
    job = conn.execute("SELECT * FROM doc_job WHERE id = ?", (args.job_id,)).fetchone()
    if not job:
        print(f"spec_context: no doc_job {args.job_id}")
        return 1
    idea = conn.execute("SELECT * FROM idea WHERE id = ?", (job["idea_id"],)).fetchone()
    report = conn.execute("SELECT * FROM report WHERE id = ?", (idea["report_id"],)).fetchone()

    trends = json.loads(report["trends_json"] or "{}")
    prev = conn.execute(
        "SELECT decisions, markdown, version FROM idea_doc WHERE idea_id = ? "
        "ORDER BY version DESC LIMIT 1", (idea["id"],)).fetchone()
    # Only the CURRENT note feeds doc generation (the Note tab's live value,
    # idea.note). Past note history stays in idea_note for the UI; generation
    # sees just what the operator is presently saying.
    notes = [idea["note"]] if (idea["note"] or "").strip() else []
    conn.close()

    previous_spec = ({"version": prev["version"],
                      "decisions": json.loads(prev["decisions"]),
                      "markdown": prev["markdown"]} if prev else None)

    context = {
        "job": {"id": args.job_id, "kind": job["kind"],
                "version": (prev["version"] if prev else 0) + 1},
        "idea": {
            "id": idea["id"], "title": idea["title"], "domain": idea["domain"],
            "pitch": idea["pitch"], "rank": idea["rank"],
            "scores": {"demand": idea["score_demand"], "gap": idea["score_gap"],
                       "feasibility": idea["score_feasibility"]},
            "score_reasons": json.loads(idea["score_reasons"] or "{}"),
            "mvp_weeks": idea["mvp_weeks"],
        },
        "operator_notes": notes,
        "evidence": resolve_evidence(trends, dict(idea)),
        "report": {"date": report["report_date"], "summary_md": report["summary_md"]},
        "previous_spec": previous_spec,
        "stack_options": STACK_OPTIONS[idea["domain"] if idea["domain"] in STACK_OPTIONS else "app"],
    }

    out = config.SPEC_TMP / str(args.job_id)
    out.mkdir(parents=True, exist_ok=True)
    (out / "context.json").write_text(json.dumps(context, indent=2))
    print(json.dumps({"job": context["job"]["id"], "version": context["job"]["version"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())