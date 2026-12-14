"""Offline tests for spec generation: context building, validation, persistence."""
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


def _big(label, n=45):
    return " ".join([label] * n)


def _markdown():
    return f"""# Evergreen Climb — Technical Design
## Concept and scope
{_big('concept')}
## Market context
{_big('market')}
## Architecture

Prose. {_big('archwords')}
```mermaid
flowchart TD
    A[In] --> B[Core]
    B --> C[Out]
```
## Data

```mermaid
erDiagram
    GAME ||--|| SAVE : has
```
## Deep dive
{_big('deep')}
## Screens and UX

```mermaid
flowchart LR
    S[Start] --> E[End]
```
## Tech choices
{_big('tech')}
## Non-functional targets
{_big('targets')}
## Alternatives considered
{_big('alt')}
## Milestones
{_big('miles')}
## Testing
{_big('test')}
## Failure behavior
{_big('fails')}
## Risks and open questions
{_big('risk')}
## Sources
{_big('src')}
"""


def _decisions():
    return {
        "stack": {"engine_or_platform": "Godot 4 (C#)", "min_target": "Windows / Linux",
                  "key_libraries": ["Godot 4"]},
        "mvp": {"in_scope": ["core loop"], "out_of_scope": ["multiplayer"], "target_weeks": 8},
        "architecture": {"style": "scenes + autoload services", "components": ["Game", "SaveService"]},
        "data": {"storage": "Godot save file", "entities": ["SaveRecord"]},
        "monetization": "premium on itch.io",
        "risks": [{"risk": "scope", "mitigation": "cut features"}],
        "competitors": [{"name": "SampleGame", "url": "https://example.com", "takeaway": "good loop"}],
    }


def _write_files(tmp, jid, markdown, decisions):
    d = tmp / "spec_tmp" / str(jid)
    d.mkdir(parents=True, exist_ok=True)
    (d / "DESIGN.md").write_text(markdown)
    (d / "decisions.json").write_text(json.dumps(decisions))


def test_generate_store_spec(tmp_path, monkeypatch):
    iid, jid = _seed(tmp_path, monkeypatch)
    _write_files(tmp_path, jid, _markdown(), _decisions())
    assert spec_ingest.ingest(jid) == 0

    conn = db.connect()
    job = conn.execute("select status from doc_job where id=?", (jid,)).fetchone()
    run = conn.execute("select job, status from run_log").fetchone()
    idea_doc = conn.execute("select idea_id, version, decisions, markdown from idea_doc").fetchone()
    conn.close()
    assert job["status"] == "done"
    assert run["job"] == f"spec:{iid}" and run["status"] == "ok"
    assert idea_doc["idea_id"] == iid and idea_doc["version"] == 1

    # files written under data/specs/<slug>/v<N>/
    f = tmp_path / "specs" / "evergreen-climb" / "v1" / "DESIGN.md"
    assert f.exists() and "Evergreen Climb" in f.read_text()


def test_spec_rejects_missing_architecture(tmp_path, monkeypatch, capsys):
    _, jid = _seed(tmp_path, monkeypatch)
    md = _markdown().replace("\n## Architecture\n", "\n")  # remove the Architecture section entirely
    _write_files(tmp_path, jid, md, _decisions())
    assert spec_ingest.ingest(jid) == 1
    assert "missing section: ## Architecture" in capsys.readouterr().out


def test_spec_rejects_missing_quality_section(tmp_path, monkeypatch, capsys):
    _, jid = _seed(tmp_path, monkeypatch)
    md = _markdown().replace("\n## Deep dive\n", "\n")  # quality sections are required too
    _write_files(tmp_path, jid, md, _decisions())
    assert spec_ingest.ingest(jid) == 1
    assert "missing section: ## Deep dive" in capsys.readouterr().out


def test_spec_rejects_bad_decisions(tmp_path, monkeypatch, capsys):
    _, jid = _seed(tmp_path, monkeypatch)
    dec = _decisions()
    del dec["monetization"]  # required by schema
    _write_files(tmp_path, jid, _markdown(), dec)
    assert spec_ingest.ingest(jid) == 1
    assert "decisions:" in capsys.readouterr().out


def test_spec_rejects_bad_mermaid(tmp_path, monkeypatch, capsys):
    _, jid = _seed(tmp_path, monkeypatch)
    md = _markdown().replace("flowchart TD", "graph TD")  # 'graph' is not allowed
    _write_files(tmp_path, jid, md, _decisions())
    assert spec_ingest.ingest(jid) == 1
    assert "unknown diagram type 'graph'" in capsys.readouterr().out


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
        _write_files(tmp_path, jid, _markdown(), _decisions())  # the 'skill' writes the spec
        assert spec_ingest.ingest(jid) == 0                    # then validates + stores it

    monkeypatch.setattr(spec_dispatch.subprocess, "run", fake_hermes)
    assert spec_dispatch.main() == 0

    conn = db.connect()
    assert conn.execute("select status from doc_job where id=?", (jid,)).fetchone()["status"] == "done"
    assert conn.execute("select count(*) from idea_doc").fetchone()[0] == 1
    conn.close()