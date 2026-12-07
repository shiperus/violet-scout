"""Optional Reddit collector (v2).

Reddit no longer allows self-service API app creation and its RSS feeds are
gone, so this collector is not part of the MVP. It exists so the source is
wired and logged: without credentials it raises SkipCollector (logged as
'skipped', never fails the run). If credentials are ever provided *and* Reddit
approves an app, implement the OAuth flow here.
"""
from __future__ import annotations

import os

from collectors.base import CollectResult, Collector, SkipCollector

# Subreddits this collector would watch if it were implemented.
SUBREDDITS = ("r/gamedev", "r/IndieGaming", "r/SomebodyMakeThis", "r/AppIdeas")


class RedditCollector(Collector):
    name = "reddit"

    def collect(self, budget: int | None = None, conn=None) -> CollectResult:
        cid = os.environ.get("REDDIT_CLIENT_ID", "").strip()
        secret = os.environ.get("REDDIT_CLIENT_SECRET", "").strip()
        if not cid or not secret:
            raise SkipCollector(
                "REDDIT_CLIENT_ID/SECRET not set; Reddit collector skipped "
                "(Reddit no longer offers self-service API apps)")
        raise SkipCollector(
            "Reddit API app not approved; collector not implemented in v2")