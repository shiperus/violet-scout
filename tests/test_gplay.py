"""Offline tests for the Google Play collector (search-based, Option A).

google-play-scraper's search/app/reviews make urllib requests that are awkward
to fixture HTTP-level, so this test swaps those functions for canned data from
tests/fixtures/. (Budget-guard semantics themselves are unit-tested in
test_base.py; here we validate parsing and the chart-then-enrich flow.)
"""
import config
from collectors import gplay as gp
from collectors.gplay import GPlayCollector

from conftest import load_fixture


def _setup(monkeypatch, categories=("Productivity",)):
    hits = load_fixture("gplay_search_productivity.json")
    detail = load_fixture("gplay_app.json")
    revs = load_fixture("gplay_reviews.json")
    calls = {"search": 0, "app": 0, "reviews": 0}

    def fake_search(query, **kw):
        calls["search"] += 1
        return hits if query == "Productivity" else []

    def fake_app(appid, **kw):
        calls["app"] += 1
        d = dict(detail)
        d["appId"] = appid
        return d

    def fake_reviews(appid, **kw):
        calls["reviews"] += 1
        return revs, None

    monkeypatch.setattr(gp, "search", fake_search)
    monkeypatch.setattr(gp, "app", fake_app)
    monkeypatch.setattr(gp, "reviews", fake_reviews)
    monkeypatch.setattr(config, "gplay_category_list", lambda: list(categories))
    monkeypatch.setattr(config, "GPLAY_TOP_N", 10)
    monkeypatch.setattr(config, "GPLAY_REVIEW_COUNT", 20)
    return calls, hits


def test_gplay_complaint_filter_drops_high_star(monkeypatch):
    """The low-star filter is applied client-side now (filter_score_with is
    vetoed by the API); a 4-5 star review must NOT become a complaint."""
    calls, hits = _setup(monkeypatch)

    def mix_reviews(appid, **kw):
        return [
            {"score": 1, "content": "Total disaster, keeps crashing."},
            {"score": 5, "content": "Amazing app, love it!"},
            {"score": 2, "content": "Boring and slow."},
            {"score": 3, "content": "Okay but missing features."},
        ], None
    monkeypatch.setattr(gp, "reviews", mix_reviews)

    res = GPlayCollector().collect(budget=None)
    texts = [c.text for c in res.complaints]
    assert "Amazing app, love it!" not in texts          # 5-star never a complaint
    assert len([t for t in texts if t.startswith("Total disaster")]) == 1


def test_gplay_charts_and_complaints(monkeypatch):
    calls, hits = _setup(monkeypatch)
    res = GPlayCollector().collect(budget=None)

    assert res.status == "ok"
    assert calls["search"] == 1  # one category

    ranks = [s for s in res.snapshots if s.metric == "rank"]
    assert len(ranks) == len(hits)
    assert ranks[0].value == 1.0 and ranks[0].category == "Productivity"
    assert ranks[0].domain == "app" and ranks[0].source == "gplay"
    assert ranks[0].url == f"https://play.google.com/store/apps/details?id={hits[0]['appId']}"

    scores = [s for s in res.snapshots if s.metric == "score"]
    assert len(scores) >= len(hits)

    # Enrichment for the #1 hit: installs + review_count.
    top = hits[0]["appId"]
    assert any(s.item_id == top and s.metric == "installs" and s.value == 1_000_000
               for s in res.snapshots)
    assert any(s.item_id == top and s.metric == "review_count" and s.value == 890
               for s in res.snapshots)

    # Low-star complaints.
    assert len(res.complaints) == 3
    assert res.complaints[0].text == "Sync keeps failing on my phone, useless offline support."
    assert res.complaints[0].rating == 1
    assert res.complaints[1].rating == 2


def test_gplay_search_failure_skips_category_only(monkeypatch):
    _setup(monkeypatch)

    def broken(query, **kw):
        raise RuntimeError("Play geo-blocked this keyword")

    monkeypatch.setattr(gp, "search", broken)
    res = GPlayCollector().collect(budget=None)
    # No charts, and the run still reports ok (charted rows simply absent).
    assert res.status == "ok"
    assert res.snapshots == [] and res.complaints == []


def test_gplay_empty_hits_no_crash(monkeypatch):
    _setup(monkeypatch)

    def no_hits(query, **kw):
        return []

    monkeypatch.setattr(gp, "search", no_hits)
    res = GPlayCollector().collect(budget=None)
    assert res.status == "ok"
    assert res.snapshots == [] and res.complaints == []