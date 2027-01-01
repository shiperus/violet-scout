"""Validate and store a generated idea concept (replaces the old spec pipeline).

Usage: python3 bin/spec_ingest.py <job_id> [--mark-failed]
Reads /tmp/spec/<job_id>/concept.json and CONCEPT.md, validates them, then on
success inserts an idea_doc row, writes data/specs/<slug>/v<N>/ files, marks the
doc_job `done` and logs run_log('spec:<idea_id>'). No Telegram message.

Checks, in order (a failure exits non-zero with an actionable message):
  1. concept.json matches schema/concept.schema.json.
  2. CONCEPT.md has all 10 required `##` sections, in template order.
  3. No placeholder text remains (`_Replace with..._` / `{TITLE}`).
  4. At most 900 words (excluding Sources).
  5. Every Evidence-table row is labeled Evidence/Guess; Evidence rows carry a
     source (URL or Violet Scout ref). Row count matches concept.json.
  6. Reasons not to build has at least 3 listed reasons; count matches json.
  7. Prototype states a pass mark with a number.
  8. The Verdict in the doc matches the verdict in concept.json.

The concept skill retries once after a validation failure. With --mark-failed the
job is set to `failed` (the skill uses this after its second failed attempt).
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
CONCEPT_SCHEMA = json.loads((SCHEMA_DIR / "concept.schema.json").read_text())

REQUIRED_SECTIONS = [
    "Pitch", "Who it is for", "Core loop", "Evidence",
    "Assumption that could kill it", "Prototype", "Technical risk",
    "Reasons not to build", "Verdict", "Sources",
]
MAX_WORDS = 900          # excluding Sources
MIN_REASONS = 3
EVIDENCE_KINDS = {"evidence", "guess"}
PLACEHOLDER = re.compile(r"_Replace|_Replace with|\{TITLE\}", re.I)
_VALUE = re.compile(r"[0-9]")
# Opinions are not results: "say they'd reopen it", "would use it", "like it".
SELF_REPORT = re.compile(r"\b(say|says|said|tell us|would|they'd|like it|enjoy)\b", re.I)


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


def _heading_offsets(markdown: str) -> dict[str, int]:
    return {ln[3:].strip(): i for i, ln in enumerate(markdown.splitlines())
            if ln.startswith("## ")}


def _evidence_rows(section: str) -> list[tuple[str, str, str, str]]:
    """Parse pipe-table data rows -> (claim, kind, source, would_prove)."""
    rows = []
    for ln in section.splitlines():
        ln = ln.strip()
        if not ln.startswith("|"):
            continue
        cells = [c.strip() for c in ln.strip("|").split("|")]
        if len(cells) < 2 or not cells[0]:
            continue
        claim, kind = cells[0], cells[1]
        if kind.lower() not in EVIDENCE_KINDS:
            continue  # header / non-data row
        rest = cells[2:] if len(cells) > 2 else []
        source = rest[0] if rest else ""
        would = rest[1] if len(rest) > 1 else ""
        rows.append((claim, kind, source, would))
    return rows


def _list_items(section: str) -> list[str]:
    return [ln for ln in section.splitlines()
            if re.match(r"^\s*[-*]\s+", ln) or re.match(r"^\s*\d+\.\s+", ln)]


def validate_markdown(markdown: str, concept: dict) -> None:
    secs = _sections(markdown)
    offs = _heading_offsets(markdown)

    # 2. all sections present, in template order
    last = -1
    for title in REQUIRED_SECTIONS:
        if title not in secs:
            raise SpecError(f"missing section: ## {title}")
        pos = offs[title]
        if pos < last:
            raise SpecError(
                f"## {title} is out of order (keep the template's section order)")
        last = pos

    # 3. no placeholder text left
    if PLACEHOLDER.search(markdown):
        raise SpecError("placeholder text remains (a '_Replace with…' line is unfilled)")

    # 4. at most 900 words, excluding Sources
    words = sum(len(body.split()) for t, body in secs.items() if t != "Sources")
    if words > MAX_WORDS:
        raise SpecError(f"{words} words exceeds the {MAX_WORDS}-word limit (excluding Sources)")

    # 5. evidence rows
    rows = _evidence_rows(secs.get("Evidence", ""))
    if len(rows) < 1:
        raise SpecError("Evidence section needs at least one row labeled Evidence or Guess")
    for claim, kind, source, _would in rows:
        if kind.lower() not in EVIDENCE_KINDS:
            raise SpecError(
                f"Evidence row '{claim[:40]}' must be labeled Evidence or Guess")
        if kind.lower() == "evidence" and not source:
            raise SpecError(
                f"Evidence row '{claim[:40]}' is Evidence but has no source "
                "(URL or Violet Scout ref)")
    if len(rows) != len(concept.get("evidence", [])):
        raise SpecError(
            f"Evidence rows in the doc ({len(rows)}) don't match concept.json "
            f"({len(concept.get('evidence', []))})")

    # 6. reasons not to build
    reasons = _list_items(secs.get("Reasons not to build", ""))
    if len(reasons) < MIN_REASONS:
        raise SpecError(
            f"Reasons not to build needs at least {MIN_REASONS} listed reasons "
            f"(found {len(reasons)})")
    if len(reasons) != len(concept.get("reasons_not_to_build", [])):
        raise SpecError("Reasons not to build list doesn't match concept.json")

    # 7. pass mark with a number
    proto = secs.get("Prototype", "")
    if "pass mark" not in proto.lower() or not _VALUE.search(proto):
        raise SpecError(
            "Prototype must state a **pass mark** with a number (a measurable behavior)")

    mark = concept.get("prototype", {}).get("pass_mark", "")
    opinion = SELF_REPORT.search(mark)
    if opinion:
        raise SpecError(
            f"pass mark relies on what people say ('{opinion.group(0)}'); "
            "use something they do, such as reopening it the next day")

    # 7b. what was judged, and against what
    if "**Judged as:**" not in markdown:
        raise SpecError("missing the '> **Judged as:**' line under the title")
    for comp in concept.get("competitors", []):
        if comp["name"].lower() not in markdown.lower():
            raise SpecError(f"competitor '{comp['name']}' is in concept.json but not in the doc")

    # 8. verdict consistency
    verdict = (concept.get("verdict") or "").lower()
    if verdict and verdict not in secs.get("Verdict", "").lower():
        raise SpecError(
            f"Verdict in the doc doesn't match concept.json verdict "
            f"'{concept.get('verdict')}'")


def ingest(job_id: int, mark_failed: bool = False) -> int:
    d = config.SPEC_TMP / str(job_id)
    try:
        concept = json.loads((d / "concept.json").read_text())
        markdown = (d / "CONCEPT.md").read_text()
    except OSError as exc:
        reason = f"could not read concept files: {exc}"
        _handle_fail(job_id, mark_failed, reason)
        return 1

    conn = db.connect()
    status, error = "failed", ""
    rows_written = 0
    started = int(time.time())
    try:
        job = conn.execute("SELECT * FROM doc_job WHERE id = ?", (job_id,)).fetchone()
        idea = conn.execute("SELECT * FROM idea WHERE id = ?", (job["idea_id"],)).fetchone()

        # 1. concept schema
        try:
            jsonschema.validate(instance=concept, schema=CONCEPT_SCHEMA)
        except jsonschema.ValidationError as exc:
            raise SpecError(f"concept: {list(exc.path) or '<root>'}: {exc.message}")
        # 2-8. markdown
        validate_markdown(markdown, concept)

        version = conn.execute(
            "SELECT COALESCE(MAX(version), 0) FROM idea_doc WHERE idea_id = ?",
            (idea["id"],)).fetchone()[0] + 1
        conn.execute(
            "INSERT INTO idea_doc (idea_id, version, decisions, markdown, html, model, created_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (idea["id"], version, json.dumps(concept), markdown, None, None, int(time.time())))
        conn.execute(
            "UPDATE doc_job SET status='done', finished_at=? WHERE id=?",
            (int(time.time()), job_id))
        conn.commit()
        status, rows_written = "ok", 1

        out = config.SPECS_DIR / _slug(idea["title"]) / f"v{version}"
        out.mkdir(parents=True, exist_ok=True)
        (out / "CONCEPT.md").write_text(markdown)
        (out / "concept.json").write_text(json.dumps(concept, indent=2))
        print(f"concept {job_id}: v{version} stored for idea {idea['id']} → {out}")
    except SpecError as exc:
        error = str(exc)
        print(f"Violet Scout: concept ingest failed: {exc}")
    except Exception as exc:  # jsonschema/other; must roll back
        error = str(exc)
        print(f"Violet Scout: concept ingest unexpected error: {exc}")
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
    print(f"Violet Scout: concept ingest failed: {reason}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("job_id", type=int)
    ap.add_argument("--mark-failed", action="store_true",
                    help="set the job to failed on validation failure (used after retries)")
    args = ap.parse_args(argv)
    return ingest(args.job_id, args.mark_failed)


if __name__ == "__main__":
    sys.exit(main())