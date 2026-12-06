"""Offline tests for bin/trends.py against a seeded DB."""
import sqlite3
import time

import db
from bin import trends


DAY = trends.DAY
NOW = int(time.time())


def _mk(item, metric, value, captured, category=None, source="steam", domain="game"):
    from collectors.base import Snapshot
    return Snapshot(source, item, f"name-{item}", domain, category or "None",
                    metric, float(value), None, captured)


def test_trends_computes_rising_and_memory(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    db.init_db(conn)
    old, new = NOW - 8 * DAY, NOW

    snaps = [
        _mk("100", "review_count", 100, old, "FPS"),
        _mk("100", "review_count", 300, new, "FPS"),
        _mk("200", "rank", 50, old, "Roguelike"),
        _mk("200", "rank", 20, new, "Roguelike"),
        _mk("300", "installs", 10000, old, "Productivity", "gplay", "app"),
        _mk("300", "installs", 20000, new, "Productivity", "gplay", "app"),
        # new entrant — only present at new capture, ranked
        _mk("400", "rank", 40, new, "Cozy"),
    ]
    db.insert_snapshots(conn, snaps)

    # complaints for clustering
    from collectors.base import Complaint
    db.insert_complaints(conn, [
        Complaint("gplay", "300", "sync keeps failing offline mode is useless", 1, new),
        Complaint("gplay", "300", "offline mode never works please fix", 1, new),
        Complaint("gplay", "300", "subscription too expensive", 2, new),
    ])

    # ideas + feedback for memory (needs a report row for the FK)
    cur = conn.execute(
        "insert into report (report_date, summary_md, raw_json, created_at) "
        "values ('2026-12-07','x','{}',?)", (NOW,))
    rid = cur.lastrowid
    conn.execute("insert into idea (report_id,title,domain,pitch,evidence,status) "
                 "values (?,'Echo Shooter','game','p','[]','new')", (rid,))
    conn.execute("insert into idea (report_id,title,domain,pitch,evidence,status) "
                 "values (?,'Liked Car','app','p','[]','liked')", (rid,))
    conn.execute("insert into idea (report_id,title,domain,pitch,evidence,status) "
                 "values (?,'Rejected Thing','game','p','[]','rejected')", (rid,))
    liked_id = conn.execute("select id from idea where title='Liked Car'").fetchone()[0]
    rej_id = conn.execute("select id from idea where title='Rejected Thing'").fetchone()[0]
    conn.execute("insert into feedback (idea_id,status,note,created_at) values (?,?,?,?)",
                 (liked_id, 'liked', 'users want it', NOW))
    conn.execute("insert into feedback (idea_id,status,note,created_at) values (?,?,?,?)",
                 (rej_id, 'rejected', 'too niche', NOW))
    conn.commit()

    data = trends.TrendComputer(conn, days=7).compute()
    conn.close()

    # window
    assert data["window"]["to"] == time.strftime("%Y-%m-%d", time.gmtime(new))

    # rising items (review_count 100 -> 300 = +2.0 for item 100)
    refs = {r["ref"]: r for r in data["rising_items"]}
    assert "steam:100" in refs and refs["steam:100"]["change_7d"] > 1.0
    assert refs["steam:100"]["category"] == "FPS"

    # rising categories include FPS and Productivity
    cats = {c["ref"]: c for c in data["rising_categories"]}
    assert "steam-tag:FPS" in cats
    assert "gplay-cat:Productivity" in cats

    # new entrant (item 400, first seen this window, ranked in top 100)
    entrants = data["new_entrants"]
    assert any(e["ref"] == "steam:400" for e in entrants)

    # complaint cluster around "offline"
    clusters = data["complaint_clusters"]
    assert any("offline" in c["ref"] and c["count"] >= 2 for c in clusters)

    # memory: recent titles + liked/rejected with notes
    assert "Echo Shooter" in data["memory"]["recent_idea_titles"]
    assert data["memory"]["liked"] == [{"title": "Liked Car", "note": "users want it"}]
    assert data["memory"]["rejected"] == [{"title": "Rejected Thing", "note": "too niche"}]


def test_trends_empty_db_fails(tmp_path):
    conn = db.connect(tmp_path / "empty.db")
    db.init_db(conn)
    conn.close()
    try:
        trends.TrendComputer(db.connect(tmp_path / "empty.db"), days=7)
        raise AssertionError("should have raised SystemExit for no data")
    except SystemExit:
        pass