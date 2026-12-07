"""Offline tests for the HN Algolia collector (MVP; no credentials)."""
from pathlib import Path

import config
from collectors import hn
from collectors.hn import HNCollector

from conftest import load_fixture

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
        if "tags=ask_hn" in url:
            return FakeResponse(lambda: load_fixture("hn_ask_hn.json"))
        if "tags=show_hn" in url:
            return FakeResponse(lambda: load_fixture("hn_show_hn.json"))
        raise AssertionError(f"unexpected url: {url}")


def test_hn_snapshots_and_complaints(monkeypatch):
    monkeypatch.setattr(hn, "make_session", lambda: FakeSession())
    monkeypatch.setattr(config, "HN_HITS", 30)
    res = HNCollector().collect(budget=None)

    assert res.status == "ok"
    snaps = res.snapshots
    assert snaps and all(s.source == "hn" and s.domain == "app" for s in snaps)

    # points metric for the ask_hn post, correctly categorized + url'd.
    ask = [s for s in snaps if s.item_id == "50791073"]
    assert any(s.metric == "points" and s.value == 4.0 and s.category == "ask_hn"
               for s in ask)
    assert any(s.metric == "comments" and s.value == 2.0 for s in ask)
    assert ask[0].url == "https://news.ycombinator.com/item?id=50791073"

    # show_hn category
    show = [s for s in snaps if s.item_id == "50791581"]
    assert any(s.metric == "points" and s.category == "show_hn" for s in show)

    # complaints: rating NULL, text = title + body (capped at 500)
    c = [x for x in res.complaints if x.item_id == "50791073"]
    assert c and c[0].rating is None
    assert c[0].text.startswith("Ask HN: How to use private apps")
    assert "Play Protect" in c[0].text


def test_hn_sorts_by_points(monkeypatch):
    # FakeSession returns archives unsorted; the collector must sort by points desc.
    monkeypatch.setattr(hn, "make_session", lambda: FakeSession())
    res = HNCollector().collect(budget=None)
    pts = [s.value for s in res.snapshots if s.metric == "points"]
    assert pts[:2] == [4.0, 1.0]  # highest points first within ask_hn