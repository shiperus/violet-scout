"""Steam collector (v2 — hybrid tag watchlist).

Signals:
  * top sellers / new-releases ranks  -> featuredcategories
  * ccu, review counts, owners        -> SteamSpy top100in2weeks
  * tags (pinned + discovered)        -> SteamSpy appdetails of top sellers/new

v2: Steam tags are tracked via a hybrid watchlist (steam_watchlist):
  * pinned tags come from config.yaml and are always tracked;
  * tags seen on this run's top sellers / new releases are discovered and added
    automatically, kept for `discovered_ttl_days` after they're last seen, then
    deactivated (active=0, kept for history).
The collector persists/watchlist reads through the optional `conn` argument
(passed by collect_all); without one it falls back to in-memory pinned+seen.

Metrics (domain='game'):
  rank / new_release_rank   positions on store lists
  review_count, ccu, owners  SteamSpy
  tag_items                  # top games currently carrying each active tag

No complaints from Steam (deliberate): Steam's review-text endpoint
(store.steampowered.com/appreviews, verified 2026-12) redirects to the store
homepage for unattended scripts, and working around that is against the repo's
non-goal of not bypassing access restrictions. Steam contributes counts/owners/
ccu/tags; low-star review-text complaints come from the Play and HN collectors.
"""
from __future__ import annotations

import time

from collectors.base import (
    BudgetExceeded,
    BudgetGuard,
    CollectResult,
    Collector,
    Snapshot,
    make_session,
    owners_midpoint,
)

import config
import db

FEATURED_URL = "https://store.steampowered.com/api/featuredcategories/?cc=us&l=english"
STEAMSPY_TOP_URL = "https://steamspy.com/api.php?request=top100in2weeks"
STEAMSPY_APP_URL = "https://steamspy.com/api.php?request=appdetails&appid={appid}"
STORE_APP_URL = "https://store.steampowered.com/app/{appid}"
TAG_URL = "https://store.steampowered.com/tags/en/{tag}/"

# Be polite to SteamSpy's ~1 req / 2 s expectation between appdetails calls.
STEAMSPY_DELAY = 1.5
# How many new releases to probe for tag discovery on top of top sellers.
RELEASE_TAG_TOP = 5


def _store_url(appid: str) -> str:
    return STORE_APP_URL.format(appid=appid)


def _first_genre(genre: str | None) -> str | None:
    if not genre:
        return None
    return genre.split(",")[0].strip()


class SteamCollector(Collector):
    name = "steam"

    def collect(self, budget: int | None = None, conn=None) -> CollectResult:
        captured = int(time.time())
        snapshots: list[Snapshot] = []
        complaints = []
        top_cat: dict[str, str | None] = {}  # appid -> top tag (display name)
        game_tags: dict[str, set[str]] = {}  # appid -> lowercased tag set
        seen_tags: set[str] = set()

        try:
            with BudgetGuard(budget=budget):
                session = make_session()

                # 1. Top sellers + new releases (ranks).
                r = session.get(FEATURED_URL)
                r.raise_for_status()
                fc = r.json()
                top_sellers = (fc.get("top_sellers") or {}).get("items") or []
                new_releases = (fc.get("new_releases") or {}).get("items") or []

                # 2. Discover tags of top sellers + new releases via appdetails.
                probe_ids = []
                seen_ids = set()
                for it in top_sellers[: config.STEAM_TAG_TOP] + new_releases[: RELEASE_TAG_TOP]:
                    appid = str(it.get("id"))
                    if appid in seen_ids:
                        continue
                    seen_ids.add(appid)
                    probe_ids.append((appid, it.get("name") or appid))
                for appid, name in probe_ids:
                    detail = self._appdetails(session, appid, captured)
                    if detail is None:
                        continue
                    tags = detail.get("tags") or {}
                    top_cat[appid] = detail.get("_category")
                    game_tags[appid] = {t.lower() for t in tags}
                    seen_tags |= game_tags[appid]
                    snapshots.extend(self._snapshots_from_appdetails(detail, captured))
                    time.sleep(STEAMSPY_DELAY)

                # 3. Maintain the hybrid watchlist -> tags to track.
                if conn is not None:
                    active_tags = db.sync_steam_watchlist(
                        conn, config.STEAM_PINNED_TAGS,
                        sorted(seen_tags), config.STEAM_TTL_DAYS, captured)
                else:
                    active_tags = sorted(set(config.STEAM_PINNED_TAGS) | seen_tags)

                # 4. Per-tag snapshots (continuous history for the LLM).
                for tag in active_tags:
                    count = sum(1 for gtags in game_tags.values() if tag in gtags)
                    snapshots.append(Snapshot(
                        self.name, f"tag:{tag}", tag, "game", tag, "tag_items",
                        float(count), TAG_URL.format(tag=tag), captured))

                # 5. Rank snapshots (categories now known).
                for i, it in enumerate(top_sellers, start=1):
                    appid = str(it.get("id"))
                    snapshots.append(Snapshot(
                        self.name, appid, it.get("name") or appid, "game",
                        top_cat.get(appid), "rank", float(i),
                        _store_url(appid), captured))
                for i, it in enumerate(new_releases, start=1):
                    appid = str(it.get("id"))
                    snapshots.append(Snapshot(
                        self.name, appid, it.get("name") or appid, "game",
                        top_cat.get(appid), "new_release_rank", float(i),
                        _store_url(appid), captured))

                # 6. Broad trending pool from SteamSpy.
                r2 = session.get(STEAMSPY_TOP_URL)
                r2.raise_for_status()
                for appid, info in r2.json().items():
                    snapshots.extend(self._snapshots_from_steamspy(info, appid, captured))

            return CollectResult(source=self.name, snapshots=snapshots, complaints=complaints)

        except BudgetExceeded as exc:
            return CollectResult(source=self.name, snapshots=snapshots,
                                 complaints=complaints, status="partial", error=str(exc))

    def _appdetails(self, session, appid: str, captured: int) -> dict | None:
        r = session.get(STEAMSPY_APP_URL.format(appid=appid))
        r.raise_for_status()
        data = r.json()
        data["_category"] = self._top_tag(data.get("tags"))
        return data

    def _snapshots_from_appdetails(self, detail: dict, captured: int) -> list[Snapshot]:
        out = []
        appid = str(detail["appid"])
        name = detail.get("name") or appid
        category = detail.get("_category")
        pos = detail.get("positive") or 0
        neg = detail.get("negative") or 0
        if pos or neg:
            out.append(Snapshot(self.name, appid, name, "game", category,
                                "review_count", float(pos + neg), _store_url(appid), captured))
        ccu = detail.get("ccu")
        if ccu:
            out.append(Snapshot(self.name, appid, name, "game", category,
                                "ccu", float(ccu), _store_url(appid), captured))
        mid = owners_midpoint(detail.get("owners"))
        if mid is not None:
            out.append(Snapshot(self.name, appid, name, "game", category,
                                "owners", float(mid), _store_url(appid), captured))
        return out

    def _snapshots_from_steamspy(self, info: dict, appid: str, captured: int) -> list[Snapshot]:
        out = []
        name = info.get("name") or appid
        category = _first_genre(info.get("genre"))
        pos = info.get("positive") or 0
        neg = info.get("negative") or 0
        if pos or neg:
            out.append(Snapshot(self.name, appid, name, "game", category,
                                "review_count", float(pos + neg), _store_url(appid), captured))
        ccu = info.get("ccu")
        if ccu:
            out.append(Snapshot(self.name, appid, name, "game", category,
                                "ccu", float(ccu), _store_url(appid), captured))
        mid = owners_midpoint(info.get("owners"))
        if mid is not None:
            out.append(Snapshot(self.name, appid, name, "game", category,
                                "owners", float(mid), _store_url(appid), captured))
        return out

    @staticmethod
    def _top_tag(tags: dict | None) -> str | None:
        if not tags:
            return None
        # Top tag by tagger count.
        return max(tags, key=tags.get)  # type: ignore[arg-type]