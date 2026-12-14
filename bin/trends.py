"""Weekly trend computation.

Reads raw snapshots from the shared DB, turns them into the compact market
signal the LLM reads (trends.json). Raw rows never reach the prompt.

Usage: python3 bin/trends.py --days 7 --out /tmp/trends.json

Output shape and `ref` conventions are the contract with ingest.py and the
`trend-scout` skill (see design doc). Every entry carries a stable `ref` the LLM
must quote as idea evidence.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import db  # noqa: E402
import config  # noqa: E402

DAY = 86400

# Per-metric floors so tiny items don't show +900%.
FLOORS = {
    "review_count": 50,
    "ccu": 100,
    "installs": 1_000,
    "owners": 500_000,
}

# Which metrics can drive a "rising item" delta.
DELTA_METRICS = ("review_count", "ccu", "installs", "owners")

# Caps to keep the prompt under ~8k tokens.
CAP_RISING = 30
CAP_CATEGORIES = 15
CAP_NEW_CATEGORIES = 10
CAP_ENTRANTS = 15
CAP_CLUSTERS = 20

_STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "it", "is", "are", "of", "to", "in",
    "on", "for", "with", "my", "i", "me", "get", "got", "app", "apps", "use",
    "used", "using", "just", "can", "cant", "dont", "not", "this", "that",
    "there", "you", "your", "we", "be", "as", "by", "at", "from", "like",
    "have", "has", "had", "more", "most", "than", "so", "too", "very",
    "please", "please", "fix", "help", "want", "need", "should", "would",
    "really", "update", "version", "still",
}


def metric_floor(metric: str) -> int:
    return FLOORS.get(metric, 1)


def change(metric: str, old: float | None, new: float | None) -> float | None:
    """Normalized 7-day change. Returns None when data is missing/meaningless."""
    if old is None or new is None:
        return None
    if metric == "score":  # 0-5 range, tiny absolute deltas; skip
        return None
    if metric in ("rank", "new_release_rank"):
        if old <= 0:
            return None
        return (old - new) / old  # lower rank is better → positive = rising
    denom = max(old, metric_floor(metric))
    if denom <= 0:
        return None
    return (new - old) / denom


def item_ref(source: str, item_id: str) -> str:
    return f"{source}:{item_id}"


def category_ref(source: str, category: str) -> str:
    if source == "steam":
        return f"steam-tag:{category}"
    return f"gplay-cat:{category}"


def date_str(ts: int) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(ts))


def _tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z][a-z0-9\-']{2,}", text.lower())
    return [w for w in words if w not in _STOPWORDS]


def _top_terms(texts: list[str], n: int = 3) -> list[str]:
    from collections import Counter
    cnt: Counter = Counter()
    for t in texts:
        cnt.update(set(_tokens(t)))  # one vote per term per complaint
    return [w for w, _ in cnt.most_common(n) if cnt[w] >= 2]


class TrendComputer:
    def __init__(self, conn, days: int = 7):
        self.conn = conn
        self.ref = self.conn.execute("SELECT MAX(captured_at) FROM snapshot").fetchone()[0]
        if self.ref is None:
            raise SystemExit("no snapshot data yet")
        self.days = days
        self.window_start = self.ref - days * DAY

    # -- latest row per (source, item, metric) within the window ------------
    def latest(self) -> list[dict]:
        rows = self.conn.execute(
            """WITH newest AS (
                 SELECT source,item_id,metric, MAX(captured_at) ts
                 FROM snapshot
                 WHERE captured_at BETWEEN ? AND ?
                 GROUP BY 1,2,3
               )
               SELECT s.* FROM newest n
               JOIN snapshot s
                 ON s.source=n.source AND s.item_id=n.item_id
                AND s.metric=n.metric AND s.captured_at=n.ts""",
            (self.window_start, self.ref)).fetchall()
        return [dict(r) for r in rows]

    # -- value nearest to (ref - days) for each (source, item, metric) -------
    def older(self) -> dict:
        """{(source,item,metric): (captured_at, value)} closest to window_start
        but strictly earlier, so deltas compare against the true ~7-day-ago value."""
        target = self.window_start
        out = {}
        recent = self.latest()
        latest_kv = {(r["source"], r["item_id"], r["metric"]): r["value"] for r in recent}
        rows = self.conn.execute(
            """SELECT source,item_id,metric,captured_at,value
               FROM snapshot WHERE captured_at < ?""", (target,)).fetchall()
        # newest observation at or before window_start per group
        best = {}
        for r in rows:
            key = (r["source"], r["item_id"], r["metric"])
            cur = best.get(key)
            if cur is None or r["captured_at"] > cur[0]:
                best[key] = (r["captured_at"], r["value"])
        for key, (ts, val) in best.items():
            # require it's actually ~a day-or-more before the window, not the same capture
            if latest_kv.get(key) is not None and ts < target - DAY * 0.9:
                out[key] = val
        return out

    # -- grouped monogram helpers -------------------------------------------
    def rising_items(self) -> list[dict]:
        old = self.older()
        agg: dict = {}
        newest_by_item: dict = {}
        for r in self.latest():
            key = (r["source"], r["item_id"])
            newest_by_item.setdefault(key, r)
        for key, runit in newest_by_item.items():
            if runit["metric"] not in DELTA_METRICS:
                continue
            o = old.get((runit["source"], runit["item_id"], runit["metric"]))
            c = change(runit["metric"], o, runit["value"])
            if c is None:
                continue
            source, item_id = key
            k2 = (source, item_id)
            if news := agg.get(k2):
                if c > news["change_7d"]:
                    news.update({
                        "change_7d": round(c, 3),
                        "metric": runit["metric"],
                        "category": runit["category"],
                        "name": runit["name"] or item_id,
                        "domain": runit["domain"],
                        "ref": item_ref(source, item_id),
                    })
            else:
                agg[k2] = {
                    "ref": item_ref(source, item_id),
                    "name": runit["name"] or item_id,
                    "domain": runit["domain"],
                    "category": runit["category"],
                    "metric": runit["metric"],
                    "change_7d": round(c, 3),
                }
        out = [v for v in agg.values() if v["change_7d"] > 0.02]
        out.sort(key=lambda v: v["change_7d"], reverse=True)
        return out[:CAP_RISING]

    def rising_categories(self) -> list[dict]:
        old = self.older()
        agg: dict[tuple, dict] = {}
        for r in self.latest():
            if not r["category"] or r["source"] == "hn":
                continue
            # Steam tag pool rows (metric tag_items, 0/1 presence in the top
            # pool) are category-level signals. They are allowed here but are
            # deliberately NOT in DELTA_METRICS, so rising_items never lists a
            # fake "steam:tag:cozy" item.
            if r["metric"] not in DELTA_METRICS and not (
                    r["source"] == "steam" and r["metric"] == "tag_items"):
                continue
            o = old.get((r["source"], r["item_id"], r["metric"]))
            c = change(r["metric"], o, r["value"])
            if c is None:
                continue
            k = (r["source"], r["category"], r["domain"])
            d = agg.setdefault(k, {"sum": 0.0, "n": 0})
            d["sum"] += c
            d["n"] += 1
        out = []
        for (source, category, domain), d in agg.items():
            out.append({
                "ref": category_ref(source, category),
                "domain": domain,
                "change_7d": round(d["sum"] / d["n"], 3),
                "items": d["n"],
            })
        out = [d for d in out if d["change_7d"] > 0.01]
        out.sort(key=lambda d: d["change_7d"], reverse=True)
        return out[:CAP_CATEGORIES]

    def category_first_seen(self) -> dict:
        """{(source, category): first captured_at} across all history."""
        rows = self.conn.execute(
            """SELECT source, category, MIN(captured_at) AS first FROM snapshot
               WHERE category IS NOT NULL AND category != ''
               GROUP BY source, category""").fetchall()
        return {(r["source"], r["category"]): r["first"] for r in rows}

    def _latest_tag_items(self, source: str, category: str) -> int:
        """Latest tag_items value for a tag (Steam tags are stored as
        item_id='tag:<name>'; the value is how many games in the current top
        pool carry the tag — usually 0 or 1)."""
        row = self.conn.execute(
            """SELECT value FROM snapshot
               WHERE source=? AND metric='tag_items' AND category=?
               ORDER BY captured_at DESC LIMIT 1""",
            (source, category)).fetchone()
        return int(row[0]) if row else 0

    @staticmethod
    def _interleave(by_source: dict[str, list[dict]], cap: int) -> list[dict]:
        """Merge per-source lists round-robin so one source can't fill the cap
        and crowd the others out (Play's rank-1 rows vs Steam's real ranks)."""
        sources = sorted(by_source)
        out: list[dict] = []
        idx = {s: 0 for s in sources}
        while len(out) < cap:
            added = False
            for s in sources:
                if idx[s] < len(by_source[s]):
                    out.append(by_source[s][idx[s]])
                    idx[s] += 1
                    added = True
                    if len(out) >= cap:
                        break
            if not added:
                break
        return out

    def new_categories(self) -> list[dict]:
        """Categories/tags with <7 days of history, per source.

        Anything whose first observation falls in the window (<7 days old) gets
        NO change_7d and is listed here instead of rising_categories — a newly
        tracked tag must not report a fake +900%.  The cap is interleaved
        across sources so Steam tags (whose tag_items value is a 0/1 pool
        presence flag, not a game count) can't be crowded out by Play
        categories; Steam sorts by discovery recency, gplay by item count.
        """
        first = self.category_first_seen()
        by_source: dict[str, dict[str, int]] = {}
        for r in self.latest():
            if not r["category"] or r["source"] == "hn":
                continue
            fs = first.get((r["source"], r["category"]))
            if fs is None or fs < self.window_start:
                continue  # has >=7 days of history → rising_categories territory
            by_source.setdefault(r["source"], {})[r["category"]] = fs

        per_source: dict[str, list[dict]] = {}
        for source, cats in by_source.items():
            items = []
            for category, fs in cats.items():
                if source == "steam":
                    n = self._latest_tag_items(source, category)
                    if n <= 0:
                        continue  # tag tracked but absent from the top pool → no signal
                else:
                    n = self.conn.execute(
                        """SELECT COUNT(DISTINCT item_id) FROM snapshot
                           WHERE source=? AND category=? AND captured_at>=?""",
                        (source, category, self.window_start)).fetchone()[0]
                items.append({
                    "ref": category_ref(source, category),
                    "domain": "game" if source == "steam" else "app",
                    "first_seen": date_str(fs),
                    "items": n,
                })
            if source == "steam":
                # tag_items value is tiny (0/1); discovery recency is the signal
                items.sort(key=lambda c: (c["first_seen"], c["items"]), reverse=True)
            else:
                items.sort(key=lambda c: c["items"], reverse=True)
            per_source[source] = items
        return self._interleave(per_source, CAP_NEW_CATEGORIES)

    def new_entrants(self) -> list[dict]:
        first_seen = {}
        for r in self.conn.execute(
                """SELECT source,item_id,MIN(captured_at) first FROM snapshot
                   GROUP BY 1,2""").fetchall():
            first_seen[(r["source"], r["item_id"])] = r["first"]
        by_source: dict[str, list[dict]] = {}
        for r in self.latest():
            key = (r["source"], r["item_id"])
            first = first_seen.get(key)
            if first and first >= self.window_start and r["metric"] in ("rank", "new_release_rank"):
                by_source.setdefault(r["source"], []).append({
                    "ref": item_ref(*key),
                    "name": r["name"] or r["item_id"],
                    "rank": int(r["value"]),
                })
        # dedupe + sort per source, then interleave so one source (Play's many
        # rank-1 search rows) can't eat the whole cap before Steam is compared.
        for src, entries in by_source.items():
            seen: set[str] = set()
            uniq = []
            for e in entries:
                if e["ref"] not in seen:
                    seen.add(e["ref"])
                    uniq.append(e)
            uniq.sort(key=lambda e: e["rank"])
            by_source[src] = uniq
        return self._interleave(by_source, CAP_ENTRANTS)

    def complaint_clusters(self) -> list[dict]:
        # category isn't on the complaint row; derive it from the item's chart snapshot.
        cat_of: dict = {}
        for r in self.latest():
            if r["category"]:
                cat_of.setdefault((r["source"], r["item_id"]), r["category"])

        rows = self.conn.execute(
            """SELECT source,item_id,text FROM complaint
               WHERE captured_at BETWEEN ? AND ?""",
            (self.window_start, self.ref)).fetchall()
        by_cat: dict = defaultdict(list)
        for r in rows:
            cat = cat_of.get((r["source"], r["item_id"]), "general")
            by_cat[(r["source"], cat)].append(r["text"])
        out = []
        for (source, category), texts in by_cat.items():
            terms = _top_terms(texts)
            if not terms:
                continue
            for term in terms[:3]:
                samples = [t for t in texts if term in _tokens(t)][:2]
                out.append({
                    "ref": f"{source}-cat:{category}#{term}",
                    "terms": terms[:3],
                    "count": sum(1 for t in texts if term in _tokens(t)),
                    "samples": samples,
                })
        out.sort(key=lambda c: c["count"], reverse=True)
        return out[:CAP_CLUSTERS]

    def memory(self) -> dict:
        recent = [r["title"] for r in self.conn.execute(
            """SELECT title FROM idea ORDER BY id DESC LIMIT 8""").fetchall()]
        liked = [dict(r) for r in self.conn.execute(
            """SELECT i.title, COALESCE(f.note,'') AS note FROM idea i
               JOIN feedback f ON f.idea_id=i.id
               WHERE f.status='liked' ORDER BY f.id DESC LIMIT 5""").fetchall()]
        rejected = [dict(r) for r in self.conn.execute(
            """SELECT i.title, COALESCE(f.note,'') AS note FROM idea i
               JOIN feedback f ON f.idea_id=i.id
               WHERE f.status='rejected' ORDER BY f.id DESC LIMIT 5""").fetchall()]
        return {
            "recent_idea_titles": list(reversed(recent)),
            "liked": liked,
            "rejected": rejected,
        }

    def compute(self) -> dict:
        return {
            "window": {"from": date_str(self.window_start), "to": date_str(self.ref)},
            "rising_items": self.rising_items(),
            "rising_categories": self.rising_categories(),
            "new_categories": self.new_categories(),
            "new_entrants": self.new_entrants(),
            "complaint_clusters": self.complaint_clusters(),
            "memory": self.memory(),
        }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--out", default="/tmp/trends.json")
    args = ap.parse_args(argv)

    conn = db.connect()
    try:
        data = TrendComputer(conn, days=args.days).compute()
    finally:
        conn.close()

    Path(args.out).write_text(json.dumps(data, indent=2))
    print(json.dumps(data))
    return 0


if __name__ == "__main__":
    sys.exit(main())