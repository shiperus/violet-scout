"""Offline tests for bin/ingest.py against a seeded DB."""
import json
import time

import db
from bin import ingest


def _trends():
    return {
        "window": {"from": "2026-11-30", "to": "2026-12-07"},
        "rising_items": [
            {"ref": "steam:100", "name": "Cozy Survival", "domain": "game",
             "category": "Cozy Survival", "metric": "review_count", "change_7d": 0.6}],
        "rising_categories": [
            {"ref": "steam-tag:Cozy Survival", "domain": "game", "change_7d": 0.4, "items": 8},
            {"ref": "gplay-cat:PRODUCTIVITY", "domain": "app", "change_7d": 0.3, "items": 5}],
        "new_entrants": [{"ref": "steam:900", "name": "New Rogue", "rank": 12}],
        "complaint_clusters": [
            {"ref": "gplay-cat:PRODUCTIVITY#offline", "terms": ["offline"], "count": 48,
             "samples": ["a", "b"]}],
        "memory": {"recent_idea_titles": [], "liked": [], "rejected": []},
    }


def _idea(domain, n, evidence, scoring):
    rank, scores = scoring
    return {
        "title": f"{domain} idea {n}", "domain": domain, "pitch": "2-3 sentences pitch.",
        "evidence": evidence, "rank": rank, "scores": dict(scores),
        "score_reasons": {"demand": "reason-demand", "gap": "reason-gap",
                          "feasibility": "reason-feasibility"},
        "mvp_weeks": 3,
    }


# Ranks 1..5 per domain; scores chosen so each dimension spans >= 3 distinct
# values (demand {3,4,5}, gap {2,3,4}, feasibility {3,4,5}).
_DOMAIN_SCORING = [
    (1, {"demand": 5, "gap": 4, "feasibility": 3}),
    (2, {"demand": 4, "gap": 3, "feasibility": 5}),
    (3, {"demand": 4, "gap": 3, "feasibility": 5}),
    (4, {"demand": 3, "gap": 2, "feasibility": 4}),
    (5, {"demand": 3, "gap": 2, "feasibility": 4}),
]


def _valid_report(evidence):
    games = [_idea("game", i + 1, evidence, _DOMAIN_SCORING[i]) for i in range(5)]
    apps = [_idea("app", i + 1, evidence, _DOMAIN_SCORING[i]) for i in range(5)]
    return {
        "report_date": "2026-12-07",
        "summary_md": "A solid overview of the week's movements in games and apps.",
        "trends": [
            {"name": "Cozy survival", "domain": "game", "change_7d": 0.4,
             "why": "A streamer push", "sources": ["https://example.com/news"]}],
        "ideas": games + apps,
    }


def _db(tmp_path, monkeypatch):
    monkeypatch.setattr(db.config, "DB_PATH", str(tmp_path / "ingest.db"))
    conn = db.ensure_db()  # initializes schema
    conn.close()
    return


def test_ingest_valid_report(tmp_path, monkeypatch, capsys):
    _db(tmp_path, monkeypatch)
    ev = ["steam:100", "gplay-cat:PRODUCTIVITY"]
    rc = ingest.ingest(_valid_report(ev), _trends())
    assert rc == 0
    out = capsys.readouterr().out
    assert "Violet Scout · week of 2026-12-07" in out  # digest printed
    assert "Full report:" in out

    conn = db.connect()
    assert conn.execute("select count(*) from report").fetchone()[0] == 1
    assert conn.execute("select count(*) from idea").fetchone()[0] == 10
    assert conn.execute("select count(*) from trend").fetchone()[0] == 1
    row = conn.execute("select job,status from run_log where job='scout:weekly'").fetchone()
    assert (row["job"], row["status"]) == ("scout:weekly", "ok")
    conn.close()


def test_ingest_rejects_made_up_ref(tmp_path, monkeypatch, capsys):
    _db(tmp_path, monkeypatch)
    ev = ["steam:100", "steam:999999"]  # second ref is made up, not in trends
    rc = ingest.ingest(_valid_report(ev), _trends())
    assert rc == 1
    out = capsys.readouterr().out
    assert "ref 'steam:999999' not in trends.json" in out
    conn = db.connect()
    assert conn.execute("select count(*) from report").fetchone()[0] == 0
    assert conn.execute("select status from run_log where job='scout:weekly'"
                        ).fetchone()["status"] == "failed"
    conn.close()


def test_ingest_persists_trends_json(tmp_path, monkeypatch):
    _db(tmp_path, monkeypatch)
    conn = db.connect()
    try:
        rc = ingest.ingest(_valid_report(["steam:100", "gplay-cat:PRODUCTIVITY"]), _trends())
        assert rc == 0
        tj = conn.execute("select trends_json from report order by id desc limit 1").fetchone()["trends_json"]
        assert tj and json.loads(tj)["window"]["from"] == "2026-11-30"  # v3: trends persisted
    finally:
        conn.close()


def test_ingest_rejects_weak_evidence(tmp_path, monkeypatch, capsys):
    _db(tmp_path, monkeypatch)
    # Both refs exist (steam:100 in rising_items, steam:900 in new_entrants) but
    # neither is a category/cluster ref → evidence strength must fail.
    ev = ["steam:100", "steam:900"]
    rc = ingest.ingest(_valid_report(ev), _trends())
    assert rc == 1
    out = capsys.readouterr().out
    assert "needs at least 1 ref from rising_categories, new_categories or complaint_clusters" in out
    conn = db.connect()
    assert conn.execute("select count(*) from report").fetchone()[0] == 0
    conn.close()


def test_ingest_rejects_near_duplicate_title(tmp_path, monkeypatch, capsys):
    _db(tmp_path, monkeypatch)
    # Put an existing idea from last week in the DB.
    conn = db.connect()
    cur = conn.execute("insert into report (report_date,summary_md,raw_json,created_at) "
                       "values ('2026-11-30','x','{}',?)", (int(time.time()),))
    rid = cur.lastrowid
    conn.execute("insert into idea (report_id,title,domain,pitch,evidence,status) "
                 "values (?,'Cozy Surfing Slam','game','p','[]','new')", (rid,))
    conn.commit()
    conn.close()

    report = _valid_report(["steam:100", "gplay-cat:PRODUCTIVITY"])
    report["ideas"][0]["title"] = "Cozy Surfing Slam 2"  # near-dupe (ratio ~0.94 > 0.85)
    rc = ingest.ingest(report, _trends())
    assert rc == 1
    out = capsys.readouterr().out
    assert "near-duplicates" in out


def test_ingest_rejects_flat_scores(tmp_path, monkeypatch, capsys):
    _db(tmp_path, monkeypatch)
    report = _valid_report(["steam:100", "gplay-cat:PRODUCTIVITY"])
    for idea in report["ideas"]:
        if idea["domain"] == "game":
            idea["scores"] = {"demand": 3, "gap": 4, "feasibility": 4}
    rc = ingest.ingest(report, _trends())
    assert rc == 1
    out = capsys.readouterr().out
    assert "score 'demand' uses only 1 distinct value" in out


def test_ingest_rejects_duplicate_ranks(tmp_path, monkeypatch, capsys):
    _db(tmp_path, monkeypatch)
    report = _valid_report(["steam:100", "gplay-cat:PRODUCTIVITY"])
    games = [i for i in report["ideas"] if i["domain"] == "game"]
    games[0]["rank"] = games[1]["rank"] = 2
    rc = ingest.ingest(report, _trends())
    assert rc == 1
    out = capsys.readouterr().out
    assert "ranks must be exactly [1,2,3,4,5]" in out


def test_ingest_rejects_unbalanced_domains(tmp_path, monkeypatch, capsys):
    _db(tmp_path, monkeypatch)
    # 10 game, 0 app → pass schema (10 ideas) but fail domain balance.
    # (duplicate the 5 game ideas; the balance check runs before the ranking
    #  check, so the duplicated ranks never get reached.)
    report = _valid_report(["steam:100", "gplay-cat:PRODUCTIVITY"])
    games = [i for i in report["ideas"] if i["domain"] == "game"]
    report["ideas"] = games + games
    assert len(report["ideas"]) == 10 and all(i["domain"] == "game" for i in report["ideas"])
    rc = ingest.ingest(report, _trends())
    assert rc == 1
    out = capsys.readouterr().out
    assert "exactly 5 game + 5 app" in out
    conn = db.connect()
    assert conn.execute("select count(*) from report").fetchone()[0] == 0
    conn.close()


def test_ingest_schema_and_domain_rules(tmp_path, monkeypatch, capsys):
    _db(tmp_path, monkeypatch)
    # 6 games 4 apps → fail domain balance even if schema passes.
    report = _valid_report(["steam:100", "gplay-cat:PRODUCTIVITY"])
    report["ideas"].append(
        _idea("game", "extra", ["steam:100", "gplay-cat:PRODUCTIVITY"], _DOMAIN_SCORING[4]))
    del report["ideas"][5]  # remove one app → 6 game, 4 app
    rc = ingest.ingest(report, _trends())
    assert rc == 1
    assert "exactly 5 game + 5 app" in capsys.readouterr().out

    # Schema violation: score > 5.
    _db(tmp_path, monkeypatch)  # fresh DB to avoid dup report_date conflicts
    bad = _valid_report(["steam:100", "gplay-cat:PRODUCTIVITY"])
    bad["ideas"][0]["scores"]["demand"] = 6
    rc = ingest.ingest(bad, _trends())
    assert rc == 1
    assert "schema" in capsys.readouterr().out.lower()