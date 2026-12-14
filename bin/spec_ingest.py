"""Validate and store a generated idea spec (v3).

Usage: python3 bin/spec_ingest.py <job_id> [--mark-failed]
Reads /tmp/spec/<job_id>/decisions.json and DESIGN.md, validates them, then on
success inserts an idea_doc row, writes data/specs/<slug>/v<N>/ files, marks the
doc_job `done` and logs run_log('spec:<idea_id>'). No Telegram message.

Checks, in order (a failure exits non-zero with an actionable message):
  1. decisions.json matches schema/decisions.schema.json.
  2. DESIGN.md has every required `##` section for its domain, each non-empty
     (>= 40 words or a diagram).
  3. Every ```mermaid block uses an allowed type, balanced brackets/quotes, and
     at most 30 content lines (approximate node count).
  4. Architecture and Data each contain at least one Mermaid block.
  5. Every Violet Scout ref mentioned in "Market context" belongs to the idea's
     evidence.

The skill retries once after a validation failure. With --mark-failed the job is
set to `failed` (the skill uses this after its second failed attempt).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

import jsonschema

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import db  # noqa: E402
import config  # noqa: E402

SCHEMA_DIR = Path(__file__).resolve().parent.parent / "schema"
DECISIONS_SCHEMA = json.loads((SCHEMA_DIR / "decisions.schema.json").read_text())

REQUIRED_SECTIONS = [
    "Concept and scope", "Market context", "Architecture", "Data", "Deep dive",
    "Screens and UX", "Tech choices", "Non-functional targets",
    "Alternatives considered", "Milestones", "Testing", "Failure behavior",
    "Risks and open questions", "Sources",
]
MIN_SECTION_WORDS = 40
MERMAID_TYPES = {"flowchart", "sequenceDiagram", "stateDiagram-v2", "erDiagram", "classDiagram"}
MAX_MERMAID_LINES = 30
REF_PATTERN = re.compile(r"\b(gplay[-\w.:#]*|steam[\w.:#-]*|hn[\w.:#-]*)\b")


class SpecError(Exception):
    pass


def _slug(title: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", title.lower()).strip("-")
    return s or "idea"


def _sections(markdown: str) -> dict[str, str]:
    """Heading title -> body (until the next '## ' heading)."""
    out: dict[str, str] = {}
    lines = markdown.splitlines()
    cur = None
    buf: list[str] = []
    for ln in lines:
        if ln.startswith("## "):
            if cur:
                out[cur] = "\n".join(buf).strip()
            cur = ln[3:].strip()
            buf = []
        elif cur is not None:
            buf.append(ln)
    if cur:
        out[cur] = "\n".join(buf).strip()
    return out


def _mermaid_blocks(markdown: str) -> list[str]:
    return re.findall(r"```mermaid\b(.*?)```", markdown, re.S)


def _validate_mermaid(blocks: list[str]) -> list[str]:
    """Return a list of error strings (empty if all blocks pass)."""
    errors: list[str] = []
    for i, blk in enumerate(blocks, 1):
        lines = [l for l in blk.strip().splitlines() if l.strip()]
        first_line = lines[0].strip() if lines else ""
        dtype = first_line.split()[0] if first_line.split() else ""
        if dtype not in MERMAID_TYPES:
            errors.append(
                f"mermaid block {i}: unknown diagram type '{dtype}'; "
                f"use one of {', '.join(sorted(MERMAID_TYPES))}")
            continue
        if len(lines) > MAX_MERMAID_LINES:
            errors.append(
                f"mermaid block {i}: {len(lines)} content lines exceeds {MAX_MERMAID_LINES}")
        # crude bracket/quote balance check
        body = "".join(lines[1:])
        for open_ch, close_ch in (("{", "}"), ("[", "]")):
            if body.count(open_ch) != body.count(close_ch):
                errors.append(f"mermaid block {i}: unbalanced '{open_ch}'/'{close_ch}'")
        for q in ('"', "'"):
            if body.count(q) % 2 != 0:
                errors.append(f"mermaid block {i}: unbalanced {q}")
    return errors


def validate_markdown(markdown: str, evidence: list[str]) -> None:
    secs = _sections(markdown)
    for title in REQUIRED_SECTIONS:
        body = secs.get(title, "")
        if not body:
            raise SpecError(f"missing section: ## {title}")
        words = len(body.split())
        has_diagram = "```mermaid" in body
        if words < MIN_SECTION_WORDS and not has_diagram:
            raise SpecError(
                f"section ## {title}: only {words} words (need >= {MIN_SECTION_WORDS} "
                f"or a Mermaid diagram)")

    blocks = _mermaid_blocks(markdown)
    for err in _validate_mermaid(blocks):
        raise SpecError(err)
    # Architecture and Data each need a mermaid block
    for title in ("Architecture", "Data"):
        if "```mermaid" not in secs.get(title, ""):
            raise SpecError(f"section ## {title}: needs at least one Mermaid diagram")

    # Every Violet Scout ref mentioned in Market context must be idea evidence
    market = secs.get("Market context", "")
    for ref in set(REF_PATTERN.findall(market)):
        if ref not in evidence:
            raise SpecError(f"Market context mentions ref '{ref}' not in the idea's evidence")


def ingest(job_id: int, mark_failed: bool = False) -> int:
    d = config.SPEC_TMP / str(job_id)
    try:
        decisions = json.loads((d / "decisions.json").read_text())
        markdown = (d / "DESIGN.md").read_text()
        html = (d / "DESIGN.html").read_text() if (d / "DESIGN.html").exists() else None
    except OSError as exc:
        reason = f"could not read spec files: {exc}"
        _handle_fail(job_id, mark_failed, reason)
        return 1

    conn = db.connect()
    status, error = "failed", ""
    rows_written = 0
    started = int(time.time())
    try:
        job = conn.execute("SELECT * FROM doc_job WHERE id = ?", (job_id,)).fetchone()
        idea = conn.execute("SELECT * FROM idea WHERE id = ?", (job["idea_id"],)).fetchone()
        evidence = json.loads(idea["evidence"] or "[]")

        # 1. decisions schema
        try:
            jsonschema.validate(instance=decisions, schema=DECISIONS_SCHEMA)
        except jsonschema.ValidationError as exc:
            raise SpecError(f"decisions: {list(exc.path) or '<root>'}: {exc.message}")
        # 2-5. markdown
        validate_markdown(markdown, evidence)

        version = conn.execute(
            "SELECT COALESCE(MAX(version), 0) FROM idea_doc WHERE idea_id = ?",
            (idea["id"],)).fetchone()[0] + 1
        # persist DB row
        conn.execute(
            "INSERT INTO idea_doc (idea_id, version, decisions, markdown, html, model, created_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (idea["id"], version, json.dumps(decisions), markdown, html, None, int(time.time())))
        conn.execute(
            "UPDATE doc_job SET status='done', finished_at=? WHERE id=?",
            (int(time.time()), job_id))
        conn.commit()
        status, rows_written = "ok", 1

        # persist files
        out = config.SPECS_DIR / _slug(idea["title"]) / f"v{version}"
        out.mkdir(parents=True, exist_ok=True)
        (out / "DESIGN.md").write_text(markdown)
        (out / "decisions.json").write_text(json.dumps(decisions, indent=2))
        if html:
            (out / "DESIGN.html").write_text(html)
        print(f"spec {job_id}: v{version} stored for idea {idea['id']} → {out}")
    except SpecError as exc:
        error = str(exc)
        print(f"Violet Scout: spec ingest failed: {exc}")
    except Exception as exc:  # include jsonschema/other; must roll back
        error = str(exc)
        print(f"Violet Scout: spec ingest unexpected error: {exc}")
    finally:
        try:
            _id = conn.execute(
                "SELECT idea_id FROM doc_job WHERE id = ?", (job_id,)).fetchone()
            _idea_id = _id["idea_id"] if _id else job_id
        except Exception:
            _idea_id = job_id
        db.log_run(conn, f"spec:{_idea_id}", started, int(time.time()),
                   status, rows_written, error)
        if status == "failed" and mark_failed:
            conn.execute(
                "UPDATE doc_job SET status='failed', finished_at=?, error=? WHERE id=?",
                (int(time.time()), error or "validation failed", job_id))
            conn.commit()
        conn.close()
    return 0 if status == "ok" else 1


def _handle_fail(job_id: int, mark_failed: bool, reason: str) -> None:
    conn = db.connect()
    try:
        conn.execute(
            "UPDATE doc_job SET status='failed', finished_at=?, error=? WHERE id=?",
            (int(time.time()), reason, job_id))
        conn.commit()
    finally:
        conn.close()
    print(f"Violet Scout: spec ingest failed: {reason}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("job_id", type=int)
    ap.add_argument("--mark-failed", action="store_true",
                    help="set the job to failed on validation failure (used after retries)")
    args = ap.parse_args(argv)
    return ingest(args.job_id, args.mark_failed)


if __name__ == "__main__":
    sys.exit(main())