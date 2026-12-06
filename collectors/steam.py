"""Steam collector (Phase 1).

Signals (per design doc):
  * top sellers / new-releases ranks  -> store.steampowered.com featuredcategories
  * ccu, review counts, owners        -> SteamSpy top100in2weeks
  * tags (discovered from top sellers)-> SteamSpy appdetails

Metrics emitted (domain='game'):
  rank             position on the store's top-sellers list
  new_release_rank position on the new-releases list
  review_count     positive + negative reviews      (SteamSpy)
  ccu              current concurrent users         (SteamSpy)
  owners           owner-country midpoint           (SteamSpy)

No complaints are collected from Steam.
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

FEATURED_URL = "https://store.steampowered.com/api/featuredcategories/?cc=us&l=english"
STEAMSPY_TOP_URL = "https://steamspy.com/api.php?request=top100in2weeks"
STEAMSPY_APP_URL = "https://steamspy.com/api.php?request=appdetails&appid={appid}"
STORE_APP_URL = "https://store.steampowered.com/app/{appid}"

# Be polite to SteamSpy's ~1 req / 2 s expectation between appdetails calls.
STEAMSPY_DELAY = 1.5


def _store_url(appid: str) -> str:
    return STORE_APP_URL.format(appid=appid)


def _first_genre(genre: str | None) -> str | None:
    if not genre:
        return None
    return genre.split(",")[0].strip()


class SteamCollector(Collector):
    name = "steam"

    def collect(self, budget: int | None = None) -> CollectResult:
        captured = int(time.time())
        snapshots: list[Snapshot] = []
        complaints = []

        try:
            with BudgetGuard(budget=budget):
                session = make_session()

                # 1. Top sellers + new releases (ranks).
                r = session.get(FEATURED_URL)
                r.raise_for_status()
                fc = r.json()
                top_sellers = (fc.get("top_sellers") or {}).get("items") or []
                new_releases = (fc.get("new_releases") or {}).get("items") or []

                # 2. Discover tags of top sellers via appdetails. Build a
                #    category map so rank rows carry a category, and capture
                #    review/ccu/owners for these items too.
                category_map: dict[str, str] = {}
                for it in top_sellers[: config.STEAM_TAG_TOP]:
                    appid = str(it.get("id"))
                    detail = self._appdetails(session, appid, captured)
                    if detail is None:
                        continue
                    category = detail.get("_category")
                    if category:
                        category_map[appid] = category
                    snapshots.extend(self._snapshots_from_appdetails(detail, captured))
                    time.sleep(STEAMSPY_DELAY)

                # 3. Rank snapshots (now that categories are known).
                for i, it in enumerate(top_sellers, start=1):
                    appid = str(it.get("id"))
                    snapshots.append(Snapshot(
                        source=self.name, item_id=appid, name=it.get("name") or appid,
                        domain="game", category=category_map.get(appid),
                        metric="rank", value=float(i), url=_store_url(appid),
                        captured_at=captured))
                for i, it in enumerate(new_releases, start=1):
                    appid = str(it.get("id"))
                    snapshots.append(Snapshot(
                        source=self.name, item_id=appid, name=it.get("name") or appid,
                        domain="game", category=category_map.get(appid),
                        metric="new_release_rank", value=float(i),
                        url=_store_url(appid), captured_at=captured))

                # 4. Broad trending pool from SteamSpy (ccu/review_count/owners).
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