"""HN Algolia collector (MVP, no credentials).

Queries hn.algolia.com/api/v1 for Ask HN and Show HN posts from the past
7 days, sorted by points. Points and comment counts become snapshots
(domain='app', category='ask_hn' / 'show_hn'); each post's title + first 500
chars of body becomes a complaint row (rating NULL) so trends.py can cluster
the "what people want" and "pain point" signals.

Metrics: points, comments.
"""
from __future__ import annotations

import time

from collectors.base import (
    BudgetExceeded,
    BudgetGuard,
    CollectResult,
    Collector,
    Complaint,
    Snapshot,
    make_session,
)

import config

HN_SEARCH_URL = "https://hn.algolia.com/api/v1/search"
HN_ITEM_URL = "https://news.ycombinator.com/item?id={oid}"

TAGS = ("ask_hn", "show_hn")


def _fetch(session, tag: str, since: int, hits: int) -> list[dict]:
    url = (f"{HN_SEARCH_URL}?tags={tag}"
           f"&numericFilters=created_at_i%3E{since}&hitsPerPage={hits}")
    r = session.get(url)
    r.raise_for_status()
    return r.json().get("hits") or []


class HNCollector(Collector):
    name = "hn"

    def collect(self, budget: int | None = None, conn=None) -> CollectResult:
        captured = int(time.time())
        since = captured - 7 * 86400
        snapshots: list[Snapshot] = []
        complaints: list[Complaint] = []

        try:
            with BudgetGuard(budget=budget):
                session = make_session()
                for tag in TAGS:
                    hits = _fetch(session, tag, since, config.HN_HITS)
                    # Sorted by points, highest first (as the design specifies).
                    hits.sort(key=lambda h: h.get("points") or 0, reverse=True)
                    for h in hits:
                        oid = str(h.get("objectID"))
                        name = h.get("title") or oid
                        url = HN_ITEM_URL.format(oid=oid)
                        pts = h.get("points")
                        nc = h.get("num_comments")
                        if isinstance(pts, (int, float)):
                            snapshots.append(Snapshot(
                                "hn", oid, name, "app", tag, "points",
                                float(pts), url, captured))
                        if isinstance(nc, (int, float)):
                            snapshots.append(Snapshot(
                                "hn", oid, name, "app", tag, "comments",
                                float(nc), url, captured))
                        body = (h.get("story_text") or "").strip()
                        text = (f"{name}\n\n{body}" if body else name)[:500]
                        complaints.append(Complaint("hn", oid, text, None, captured))

            return CollectResult("hn", snapshots, complaints)

        except BudgetExceeded as exc:
            return CollectResult("hn", snapshots, complaints, "partial", str(exc))