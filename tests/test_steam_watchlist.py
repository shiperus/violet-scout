"""Offline tests for the v2 hybrid Steam tag watchlist."""
import json
import time
from pathlib import Path

import config
import db
from collectors import steam
from collectors.steam import SteamCollector

DAY = 86400
FIX = Path(__file__).parent / "fixtures"


class FakeResponse:
    def __init__(self, json_fn):
        self._json_fn = json_fn

    def json(self):
        return self._json_fn()

    def raise_for_status(self):
        pass


class FakeSession:
    def get(self, url, **kwargs):
        if "featuredcategories" in url:
            return FakeResponse(lambda: json.loads((FIX / "steam_featuredcategories.json").read_text()))
        if "top100in2weeks" in url:
            return FakeResponse(lambda: json.loads((FIX / "steamspy_top.json").read_text()))
        if "appdetails" in url:
            appid = url.split("appid=")[1]
            f = FIX / f"steamspy_app_{appid}.json"
            if f.exists():
                return FakeResponse(lambda: json.loads(f.read_text()))
            return FakeResponse(lambda: {"appid": int(appid), "name": f"App {appid}"})
        raise AssertionError(f"unexpected url {url}")


# ------------------------------------------------------------------ db sync --
def test_watchlist_sync_pinned_discovered_and_ttl(tmp_path):
    conn = db.connect(tmp_path / "w.db")
    db.init_db(conn)  # v1 schema; steam_watchlist comes from migration
    db.migrate(conn)
    now = int(time.time())

    active = db.sync_steam_watchlist(conn, ["a", "b"], ["b", "c"], 28, now)
    assert set(active) == {"a", "b", "c"}
    rows = {r["tag"]: r for r in conn.execute("SELECT * FROM steam_watchlist").fetchall()}
    assert rows["a"]["source"] == "pinned" and rows["a"]["active"] == 1
    assert rows["b"]["source"] == "pinned"  # pinned wins over discovered
    assert rows["c"]["source"] == "discovered"

    # ~29 days later, 'c' (discovered, not re-seen) is deactivated; pinned stay.
    later = now + 29 * DAY
    active2 = db.sync_steam_watchlist(conn, ["a", "b"], [], 28, later)
    assert "a" in active2 and "b" in active2 and "c" not in active2
    c_row = conn.execute("SELECT active FROM steam_watchlist WHERE tag='c'").fetchone()
    assert c_row["active"] == 0
    conn.close()


# ----------------------------------------------------------------- collector --
def test_steam_collector_persists_and_emits_tags(tmp_path, monkeypatch):
    monkeypatch.setattr(steam, "make_session", lambda: FakeSession())
    monkeypatch.setattr(config, "STEAM_TAG_TOP", 15)
    monkeypatch.setattr(config, "STEAM_PINNED_TAGS", ["cozy", "survival"])

    conn = db.connect(tmp_path / "s.db")
    db.init_db(conn)
    db.migrate(conn)

    res = SteamCollector().collect(budget=None, conn=conn)
    assert res.status == "ok"

    # discovered tags from the top-seller appdetails fixture (Baldur's Gate 3)
    rows = {r["tag"]: r for r in conn.execute("SELECT tag,source FROM steam_watchlist").fetchall()}
    assert rows["rpg"]["source"] == "discovered"   # top tag seen this run
    assert rows["cozy"]["source"] == "pinned"       # pinned persisted
    assert rows["survival"]["source"] == "pinned"

    # per-tag snapshots emitted for every active tag
    tag_snaps = {s.item_id: s for s in res.snapshots if s.metric == "tag_items"}
    assert "tag:rpg" in tag_snaps and tag_snaps["tag:rpg"].value >= 1  # BG3 carries rpg
    assert "tag:cozy" in tag_snaps  # pinned, possibly count 0
    assert all(s.category == s.item_id[len("tag:"):] for s in tag_snaps.values())
    conn.close()