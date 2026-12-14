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


def test_new_tag_appears_in_new_categories_not_rising(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    db.init_db(conn)
    old, new = NOW - 8 * DAY, NOW
    two_days_ago = NOW - 2 * DAY

    db.insert_snapshots(conn, [
        # mature category (8 days of history) -> rising, not new
        _mk("100", "review_count", 100, old, "cozy"),
        _mk("100", "review_count", 300, new, "cozy"),
        # tag first tracked only 2 days ago -> new_categories, NO change_7d
        _mk("500", "tag_items", 4, two_days_ago, "extraction"),
        _mk("500", "tag_items", 8, new, "extraction"),
    ])
    conn.close()

    data = trends.TrendComputer(db.connect(tmp_path / "t.db"), days=7).compute()
    new_cats = {c["ref"]: c for c in data["new_categories"]}
    rising = {c["ref"] for c in data["rising_categories"]}

    # a tag first tracked 2 days ago is new, not rising
    assert "steam-tag:extraction" in new_cats
    assert "steam-tag:extraction" not in rising
    ext = new_cats["steam-tag:extraction"]
    assert ext["first_seen"] == time.strftime("%Y-%m-%d", time.gmtime(two_days_ago))
    assert "change_7d" not in ext  # new items never get a fake percentage

    # a mature category is rising, not new
    assert "steam-tag:cozy" in rising
    assert "steam-tag:cozy" not in new_cats


def test_trends_empty_db_fails(tmp_path):
    conn = db.connect(tmp_path / "empty.db")
    db.init_db(conn)
    conn.close()
    try:
        trends.TrendComputer(db.connect(tmp_path / "empty.db"), days=7)
        raise AssertionError("should have raised SystemExit for no data")
    except SystemExit:
        pass


def test_new_entrants_interleave_gplay_and_steam(tmp_path):
    """Play's rank-1 search rows must not eat the whole new_entrants cap;
    Steam new-release ranks get their share via round-robin."""
    conn = db.connect(tmp_path / "t.db")
    db.init_db(conn)
    new = NOW
    snaps = []
    for i in range(20):  # 20 gplay apps all at search rank 1
        snaps.append(_mk(f"g{i}", "rank", 1, new, "Productivity", "gplay", "app"))
    for i in range(1, 21):  # steam new releases at real ranks 1..20
        snaps.append(_mk(str(4000 + i), "new_release_rank", i, new, None, "steam", "game"))
    db.insert_snapshots(conn, snaps)
    conn.close()

    data = trends.TrendComputer(db.connect(tmp_path / "t.db"), days=7).compute()
    refs = [e["ref"] for e in data["new_entrants"]]
    assert any(r.startswith("steam:") for r in refs), "steam got crowded out of new_entrants"
    assert any(r.startswith("gplay:") for r in refs)
    assert len(refs) <= trends.CAP_ENTRANTS


def test_new_categories_include_steam_tags(tmp_path):
    """Steam tags must reach new_categories even though their tag_items value
    is a 0/1 pool-presence flag, not a game count."""
    conn = db.connect(tmp_path / "t.db")
    db.init_db(conn)
    new = NOW
    two_days = NOW - 2 * DAY
    snaps = []
    # 10 gplay categories with 10 apps each (items=10 each)
    for i in range(10):
        for j in range(10):
            snaps.append(_mk(f"{i}_{j}", "installs", 1000, new, f"Cat{i}", "gplay", "app"))
    # 8 fresh steam tags (tag-presence rows)
    for tag in ["sandbox", "crafting", "cute", "base-building", "mining",
                "open world", "management", "resource management"]:
        snaps.append(_mk(f"tag:{tag}", "tag_items", 1, two_days, tag, "steam", "game"))
    db.insert_snapshots(conn, snaps)
    conn.close()

    data = trends.TrendComputer(db.connect(tmp_path / "t.db"), days=7).compute()
    refs = {c["ref"] for c in data["new_categories"]}
    assert any(r.startswith("steam-tag:") for r in refs), "no steam tags in new_categories"
    assert any(r.startswith("gplay-cat:") for r in refs)


def test_rising_categories_include_steam_tag_items(tmp_path):
    """A mature Steam tag's pool presence (tag_items 0 -> 1) can rise as a
    category, but must never leak into rising_items as a fake game."""
    conn = db.connect(tmp_path / "t.db")
    db.init_db(conn)
    old, new = NOW - 8 * DAY, NOW
    db.insert_snapshots(conn, [
        _mk("tag:cozy", "tag_items", 0, old, "cozy", "steam", "game"),
        _mk("tag:cozy", "tag_items", 1, new, "cozy", "steam", "game"),
    ])
    conn.close()

    data = trends.TrendComputer(db.connect(tmp_path / "t.db"), days=7).compute()
    cats = {c["ref"]: c for c in data["rising_categories"]}
    assert "steam-tag:cozy" in cats
    assert all(not r["ref"].startswith("steam:tag:") for r in data["rising_items"])