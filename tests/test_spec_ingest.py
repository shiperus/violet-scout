"""Offline tests for concept generation: context building, validation, persistence."""
import json
import time

import config
import db
from bin import spec_context, spec_dispatch, spec_ingest


def _seed(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "d.db"))
    monkeypatch.setattr(config, "SPEC_TMP", tmp_path / "spec_tmp")
    monkeypatch.setattr(config, "SPECS_DIR", tmp_path / "specs")
    conn = db.ensure_db()
    now = int(time.time())
    trends = {"window": {"from": "2026-11-30", "to": "2026-12-07"},
              "rising_items": [{"ref": "steam:100"}],
              "rising_categories": [{"ref": "gplay-cat:PRODUCTIVITY", "change_7d": 0.4}],
              "complaint_clusters": [{"ref": "gplay-cat:PRODUCTIVITY#offline", "samples": ["a", "b"]}]}
    cur = conn.execute(
        "insert into report (report_date, summary_md, raw_json, trends_json, created_at) "
        "values ('2026-12-07', 'summary', '{}', ?, ?)",
        (json.dumps(trends), now))
    rid = cur.lastrowid
    cur = conn.execute(
        "insert into idea (report_id, title, domain, pitch, evidence, score_demand, "
        "score_gap, score_feasibility, score_reasons, mvp_weeks, status) "
        "values (?, 'Evergreen Climb', 'game', 'pitch', ?, 4, 3, 5, '{}', 8, 'building')",
        (rid, json.dumps(["steam:100", "gplay-cat:PRODUCTIVITY"])))
    iid = cur.lastrowid
    cur = conn.execute(
        "insert into doc_job (idea_id, kind, status, requested_at, started_at) "
        "values (?, 'generate', 'running', ?, ?)", (iid, now, now))
    jid = cur.lastrowid
    conn.commit()
    conn.close()
    return int(iid), int(jid)


def _big(label, n=12):
    return " ".join([label] * n)


def _concept_md():
    return f"""# Evergreen Climb — Concept

> **Judged as:** a climbing game. Closest: Alpha Peak, Beta Peak, Gamma Peak.

## Pitch
{_big('pitch')}
## Who it is for
{_big('who')}
## Core loop
{_big('loop')}
## Evidence
| Claim | Evidence/Guess | Source / would prove it |
| --- | --- | --- |
| Productivity category is trending on Play | Evidence | https://example.com/trend |
| People will pay for this | Guess | a signup-with-pledge survey |

## Assumption that could kill it
{_big('assume')}
## Prototype
{_big('proto')}
**Pass mark:** 2 of 3 people reopen it without being asked.
## Technical risk
{_big('risk')}
## Reasons not to build
- Reason one {_big('r1')}
- Reason two
- Reason three
## Verdict
Prototype: the core loop is cheap to mock in a weekend.
## Sources
https://example.com/trend
"""


def _concept():
    return {
        "searches": ["climbing", "mountain", "idle climb", "cozy mountain"],
        "competitors": [{"name": n, "url": "https://example.com/x", "overlap": "climbing",
                         "takeaway": "t"} for n in ("Alpha Peak", "Beta Peak", "Gamma Peak")],
        "verdict": "Prototype",
        "assumption": "this is fun after the first session",
        "prototype": {"days": 3, "pass_mark": "2 of 3 people reopen it without being asked"},
        "technical_risk": "offline persistence is the hard part",
        "reasons_not_to_build": ["reason one", "reason two", "reason three"],
        "evidence": [
            {"claim": "Productivity category is trending on Play", "kind": "Evidence",
             "source": "https://example.com/trend"},
            {"claim": "People will pay for this", "kind": "Guess",
             "source": "a signup-with-pledge survey"},
        ],
    }


def _write_files(tmp, jid, markdown, concept):
    d = tmp / "spec_tmp" / str(jid)
    d.mkdir(parents=True, exist_ok=True)
    (d / "CONCEPT.md").write_text(markdown)
    (d / "concept.json").write_text(json.dumps(concept))


def test_generate_store_concept(tmp_path, monkeypatch):
    iid, jid = _seed(tmp_path, monkeypatch)
    _write_files(tmp_path, jid, _concept_md(), _concept())
    assert spec_ingest.ingest(jid) == 0

    conn = db.connect()
    job = conn.execute("select status from doc_job where id=?", (jid,)).fetchone()
    run = conn.execute("select job, status from run_log").fetchone()
    idea_doc = conn.execute("select idea_id, version, decisions, markdown from idea_doc").fetchone()
    conn.close()
    assert job["status"] == "done"
    assert run["job"] == f"spec:{iid}" and run["status"] == "ok"
    assert idea_doc["idea_id"] == iid and idea_doc["version"] == 1
    assert json.loads(idea_doc["decisions"])["verdict"] == "Prototype"

    # files written under data/specs/<slug>/v<N>/
    f = tmp_path / "specs" / "evergreen-climb" / "v1" / "CONCEPT.md"
    assert f.exists() and "Evergreen Climb" in f.read_text()
    assert (tmp_path / "specs" / "evergreen-climb" / "v1" / "concept.json").exists()


def test_concept_rejects_missing_section(tmp_path, monkeypatch, capsys):
    _, jid = _seed(tmp_path, monkeypatch)
    md = _concept_md().replace("\n## Pitch\n", "\n")  # drop a required section
    _write_files(tmp_path, jid, md, _concept())
    assert spec_ingest.ingest(jid) == 1
    assert "missing section: ## Pitch" in capsys.readouterr().out


def test_concept_rejects_placeholder(tmp_path, monkeypatch, capsys):
    _, jid = _seed(tmp_path, monkeypatch)
    md = _concept_md().replace(_big("pitch"), "_Replace with: two sentences.")
    _write_files(tmp_path, jid, md, _concept())
    assert spec_ingest.ingest(jid) == 1
    assert "placeholder text remains" in capsys.readouterr().out


def test_concept_rejects_bad_json(tmp_path, monkeypatch, capsys):
    _, jid = _seed(tmp_path, monkeypatch)
    c = _concept()
    del c["verdict"]  # required by schema
    _write_files(tmp_path, jid, _concept_md(), c)
    assert spec_ingest.ingest(jid) == 1
    assert "concept:" in capsys.readouterr().out


def test_concept_rejects_too_few_reasons(tmp_path, monkeypatch, capsys):
    _, jid = _seed(tmp_path, monkeypatch)
    c = _concept()
    c["reasons_not_to_build"] = ["only one"]  # schema needs 3
    _write_files(tmp_path, jid, _concept_md(), c)
    assert spec_ingest.ingest(jid) == 1
    assert "concept:" in capsys.readouterr().out


def test_concept_rejects_evidence_mismatch(tmp_path, monkeypatch, capsys):
    _, jid = _seed(tmp_path, monkeypatch)
    c = _concept()
    c["evidence"].append({"claim": "extra", "kind": "Guess", "source": "hunch"})
    _write_files(tmp_path, jid, _concept_md(), c)
    assert spec_ingest.ingest(jid) == 1
    assert "don't match concept.json" in capsys.readouterr().out


def test_concept_rejects_no_pass_mark_number(tmp_path, monkeypatch, capsys):
    _, jid = _seed(tmp_path, monkeypatch)
    md = _concept_md().replace("**Pass mark:** 2 of 3 people reopen it without being asked.",
                              "**Pass mark:** most people reopen it.")
    _write_files(tmp_path, jid, md, _concept())
    assert spec_ingest.ingest(jid) == 1
    assert "pass mark" in capsys.readouterr().out


def test_spec_context_resolves_evidence(tmp_path, monkeypatch):
    iid, jid = _seed(tmp_path, monkeypatch)
    assert spec_context.main([str(jid)]) == 0
    ctx = json.loads((tmp_path / "spec_tmp" / str(jid) / "context.json").read_text())
    assert ctx["idea"]["domain"] == "game"
    ev = {e["ref"]: e for e in ctx["evidence"]}
    assert "gplay-cat:PRODUCTIVITY" in ev and ev["gplay-cat:PRODUCTIVITY"]["kind"] == "rising_categories"
    assert ev["steam:100"]["kind"] == "rising_items"
    assert ctx["job"]["version"] == 1


def test_e2e_dispatcher_to_done(tmp_path, monkeypatch):
    """Full mocked-LLM run: dispatcher claims -> 'skill' writes files -> ingest -> done."""
    _, jid = _seed(tmp_path, monkeypatch)
    conn = db.connect()
    conn.execute("update doc_job set status='queued', started_at=null where id=?", (jid,))
    conn.commit()
    conn.close()

    def fake_hermes(cmd, timeout=None, check=False):
        _write_files(tmp_path, jid, _concept_md(), _concept())  # the 'skill' writes the concept
        assert spec_ingest.ingest(jid) == 0                                          # then stores it

    monkeypatch.setattr(spec_dispatch.subprocess, "run", fake_hermes)
    assert spec_dispatch.main() == 0

    conn = db.connect()
    assert conn.execute("select status from doc_job where id=?", (jid,)).fetchone()["status"] == "done"
    assert conn.execute("select count(*) from idea_doc").fetchone()[0] == 1
    conn.close()

def test_spec_context_includes_only_current_note(tmp_path, monkeypatch):
    """Doc-gen context carries only the CURRENT note (idea.note) — the Note
    tab's live value — not the whole history or legacy feedback notes."""
    iid, jid = _seed(tmp_path, monkeypatch)
    conn = db.connect()
    # A history of past notes + a legacy feedback note must NOT bleed through.
    conn.execute("insert into idea_note (idea_id, version, note, created_at) "
                 "values (?, 1, 'older note', 1000)", (iid,))
    conn.execute("insert into idea_note (idea_id, version, note, created_at) "
                 "values (?, 2, 'latest note', 2000)", (iid,))
    conn.execute("insert into feedback (idea_id, status, note, created_at) "
                 "values (?, 'liked', 'legacy note', 1500)", (iid,))
    # idea.note is the live/current value the Note tab keeps in sync
    conn.execute("update idea set note=? where id=?", ("current live note", iid))
    conn.commit()
    conn.close()

    assert spec_context.main([str(jid)]) == 0
    ctx = json.loads((tmp_path / "spec_tmp" / str(jid) / "context.json").read_text())
    assert ctx["operator_notes"] == ["current live note"]


def test_spec_context_current_note_empty_is_omitted(tmp_path, monkeypatch):
    iid, jid = _seed(tmp_path, monkeypatch)
    conn = db.connect()
    conn.execute("insert into idea_note (idea_id, version, note, created_at) "
                 "values (?, 1, 'history only, no current note', 1000)", (iid,))
    conn.commit()
    conn.close()
    assert spec_context.main([str(jid)]) == 0
    ctx = json.loads((tmp_path / "spec_tmp" / str(jid) / "context.json").read_text())
    assert ctx["operator_notes"] == []


def _rejected(tmp_path, monkeypatch, capsys, md, concept):
    _, jid = _seed(tmp_path, monkeypatch)
    _write_files(tmp_path, jid, md, concept)
    assert spec_ingest.ingest(jid) == 1
    return capsys.readouterr().out


def test_rejects_pass_mark_based_on_opinion(tmp_path, monkeypatch, capsys):
    c = _concept()
    c["prototype"]["pass_mark"] = "3 of 5 people say they'd reopen it tomorrow"
    assert "what people say" in _rejected(tmp_path, monkeypatch, capsys, _concept_md(), c)


def test_rejects_too_few_competitors_or_searches(tmp_path, monkeypatch, capsys):
    for key in ("competitors", "searches"):
        c = _concept()
        c[key] = c[key][:2]
        sub = tmp_path / key
        sub.mkdir()
        assert key in _rejected(sub, monkeypatch, capsys, _concept_md(), c)


def test_rejects_competitor_missing_from_the_doc(tmp_path, monkeypatch, capsys):
    md = _concept_md().replace("Gamma Peak", "others")
    assert "Gamma Peak" in _rejected(tmp_path, monkeypatch, capsys, md, _concept())


def test_rejects_missing_judged_as(tmp_path, monkeypatch, capsys):
    md = _concept_md().replace("**Judged as:**", "Judged:")
    assert "Judged as" in _rejected(tmp_path, monkeypatch, capsys, md, _concept())
