"""Google Play collector (Phase 1).

NOTE: google-play-scraper removed its `top_charts` feature in long-ago
rewrites; the maintained surface is `search`, `app`, `reviews` / `reviews_all`
(CJ chose Option A: search-based). So "top charts per category" is approximated
as the top `search` hits per category. The `rank` metric is a *search-result
position*, NOT an authoritative Play chart rank — Play only serves true chart
ranks via scraping, which the design's non-goals forbid.

Per category (all categories, global/US country only):
  * search(top N)                 -> rank + score snapshots
  * app(#1 hit)      enrichment   -> installs, score, review_count snapshots
  * reviews(1-3 stars) enrichment -> low-star complaints (budget-limited)

Request flow is ordered so the all-category chart snapshots ALWAYS complete
first; app/review enrichment is best-effort inside the remaining per-source
budget. If the budget cuts enrichment short the run is marked 'partial'.
"""
from __future__ import annotations

import time
from typing import Any

from google_play_scraper import Sort, app, reviews, search

from collectors.base import (
    BudgetExceeded,
    BudgetGuard,
    CollectResult,
    Collector,
    Complaint,
    Snapshot,
)

import config

PLAY_APP_URL = "https://play.google.com/store/apps/details?id={appid}"


def _store_url(appid: str) -> str:
    return PLAY_APP_URL.format(appid=appid)


def _installs_from_detail(detail: dict) -> int | None:
    v = detail.get("minInstalls")
    if isinstance(v, int) and v > 0:
        return v
    # Fallback: parse the formatted string like "1,000,000+".
    s = detail.get("installs")
    if isinstance(s, str):
        digits = "".join(ch for ch in s if ch.isdigit())
        if digits:
            return int(digits)
    return None


class GPlayCollector(Collector):
    name = "gplay"

    def collect(self, budget: int | None = None, conn=None) -> CollectResult:
        captured = int(time.time())
        categories = config.gplay_category_list()
        snapshots: list[Snapshot] = []
        complaints: list[Complaint] = []
        chart_tops: dict[str, str | None] = {}

        try:
            with BudgetGuard(budget=budget) as guard:
                # Phase A: chart snapshots for every category (rank + score).
                for category in categories:
                    hits, snapped = self._chart_snapshots(category, captured)
                    chart_tops[category] = hits[0] if hits else None
                    snapshots.extend(snapped)

                # Phase B: enrich the #1 hit of each category (installs / rating /
                # review count, low-star complaints). Best-effort: stops when the
                # budget is exhausted; chart snapshots above are already complete.
                try:
                    for category in categories:
                        appid = chart_tops.get(category)
                        if not appid:
                            continue
                        self._enrich_top(appid, category, captured, snapshots, complaints)
                except BudgetExceeded:
                    pass  # charts done; enrichment just tapered off.

            return CollectResult(
                source=self.name,
                snapshots=snapshots,
                complaints=complaints,
                status="partial" if guard.exceeded else "ok",
                error=("request budget hit during Play enrichment; "
                       "all-category chart snapshots captured") if guard.exceeded else None,
            )

        except BudgetExceeded as exc:
            # Even charts were cut short (budget set below category count).
            return CollectResult(source=self.name, snapshots=snapshots,
                                 complaints=complaints, status="partial", error=str(exc))

    def _chart_snapshots(self, category: str, captured: int) -> tuple[list[str], list[Snapshot]]:
        try:
            hits = search(category, n_hits=config.GPLAY_TOP_N, lang="en", country="us")
        except Exception:
            # A category keyword that fails shouldn't kill the whole run.
            return [], []
        appids: list[str] = []
        out: list[Snapshot] = []
        for i, hit in enumerate(hits, start=1):
            appid = hit.get("appId")
            if not appid:
                continue
            appids.append(appid)
            name = hit.get("title") or appid
            out.append(Snapshot(
                source=self.name, item_id=appid, name=name, domain="app",
                category=category, metric="rank", value=float(i),
                url=_store_url(appid), captured_at=captured))
            score = hit.get("score")
            if isinstance(score, (int, float)):
                out.append(Snapshot(
                    source=self.name, item_id=appid, name=name, domain="app",
                    category=category, metric="score", value=float(score),
                    url=_store_url(appid), captured_at=captured))
        return appids, out

    def _enrich_top(self, appid: str, category: str, captured: int,
                    snapshots: list[Snapshot], complaints: list[Complaint]) -> None:
        try:
            detail: dict[str, Any] = app(appid, lang="en", country="us")
        except Exception:
            return  # app removed or geo-blocked; chart row already captured.

        name = detail.get("title") or appid
        url = _store_url(appid)

        installs = _installs_from_detail(detail)
        if installs:
            snapshots.append(Snapshot(self.name, appid, name, "app", category,
                                      "installs", float(installs), url, captured))
        score = detail.get("score")
        if isinstance(score, (int, float)):
            snapshots.append(Snapshot(self.name, appid, name, "app", category,
                                      "score", float(score), url, captured))
        n_reviews = detail.get("reviews")
        if isinstance(n_reviews, int):
            snapshots.append(Snapshot(self.name, appid, name, "app", category,
                                      "review_count", float(n_reviews), url, captured))

        # Low-star complaints, capped per item. google-play-scraper's
        # `filter_score_with=[1,2,3]` returns empty in practice (vetoed server-side,
        # verified live), so fetch the raw newest reviews and filter low-star here.
        try:
            raw, _ = reviews(appid, sort=Sort.NEWEST,
                             count=config.GPLAY_REVIEW_COUNT * 3,
                             lang="en", country="us")
        except Exception:
            return
        low = [r for r in raw if r.get("score") is not None and int(r["score"]) <= 3][:config.GPLAY_REVIEW_COUNT]
        for rev in low:
            text = (rev.get("content") or "").strip()
            if not text:
                continue
            complaints.append(Complaint(
                source=self.name, item_id=appid, text=text[:2000],
                rating=int(rev["score"]) if rev.get("score") else None,
                captured_at=captured))