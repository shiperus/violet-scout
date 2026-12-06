"""Offline tests for the Steam collector.

Uses a FakeSession fed by the recorded fixtures in tests/fixtures/ — no network.
The collector's HTTP is exercised via a stand-in for `make_session`, so this is
testable anywhere.
"""
import json
from pathlib import Path

from collectors import steam

FIX = Path(__file__).parent / "fixtures"


def _json(name: str):
    return json.loads((FIX / name).read_text())


class FakeResponse:
    def __init__(self, json_fn):
        self._json_fn = json_fn

    def json(self):
        return self._json_fn()

    def raise_for_status(self):
        pass


class FakeSession:
    """Returns recorded fixtures keyed by URL fragment. Unrecorded steamspy
    appdetails fall back to a minimal entry (no tags)."""

    def get(self, url, **kwargs):
        if "featuredcategories" in url:
            return FakeResponse(lambda: _json("steam_featuredcategories.json"))
        if "top100in2weeks" in url:
            return FakeResponse(lambda: _json("steamspy_top.json"))
        if "appdetails" in url:
            appid = url.split("appid=")[1]
            return FakeResponse(lambda appid=appid: self._appdetails(appid))
        raise AssertionError(f"unexpected url in fixture: {url}")

    @staticmethod
    def _appdetails(appid: str) -> dict:
        f = FIX / f"steamspy_app_{appid}.json"
        if f.exists():
            return json.loads(f.read_text())
        return {"appid": int(appid), "name": f"App {appid}"}  # no tags


def test_steam_snapshots_and_tag_discovery(monkeypatch):
    monkeypatch.setattr(steam, "make_session", lambda: FakeSession())
    result = steam.SteamCollector().collect(budget=None)

    assert result.status == "ok"
    assert result.complaints == []
    snaps = result.snapshots
    assert snaps and all(s.source == "steam" and s.domain == "game" for s in snaps)

    # Rank rows: top seller at position 1, category discovered from its tags.
    bg3_rank = [s for s in snaps if s.item_id == "2379780" and s.metric == "rank"]
    assert bg3_rank and bg3_rank[0].value == 1.0
    assert bg3_rank[0].category == "RPG"  # top tag by tagger count
    dest_rank = [s for s in snaps if s.item_id == "1085660" and s.metric == "rank"]
    assert dest_rank and dest_rank[0].value == 2.0

    # New-release rank (no appdetails → category None).
    nr = [s for s in snaps if s.item_id == "2722710"]
    assert nr and any(s.metric == "new_release_rank" and s.value == 1.0 for s in nr)

    # SteamSpy broad pool metrics for 570 (Dota 2).
    rev = [s for s in snaps if s.item_id == "570" and s.metric == "review_count"]
    assert rev and rev[0].value == 2285196 + 559715
    assert any(s.item_id == "570" and s.metric == "ccu" and s.value == 1088741 for s in snaps)
    assert any(s.item_id == "570" and s.metric == "owners" and s.value == 350_000_000
               for s in snaps)


def test_steam_network_failure_propagates(monkeypatch):
    class Boom(FakeSession):
        def get(self, url, **kwargs):
            raise RuntimeError("connection reset")

    from pytest import raises

    monkeypatch.setattr(steam, "make_session", lambda: Boom())
    # A hard network error must propagate out of collect(); collect_all() is the
    # one that turns it into a 'failed' run_log row.
    with raises(RuntimeError):
        steam.SteamCollector().collect(budget=None)


def test_steam_budget_exhaustion_returns_partial(monkeypatch):
    from collectors.base import BudgetExceeded

    class Exhausted(FakeSession):
        def get(self, url, **kwargs):
            raise BudgetExceeded("per-source request budget (1) exceeded")

    monkeypatch.setattr(steam, "make_session", lambda: Exhausted())
    result = steam.SteamCollector().collect(budget=1)
    assert result.status == "partial"
    assert str(result.error).startswith("per-source request budget")
    assert result.snapshots == []  # nothing collected before the cap hit