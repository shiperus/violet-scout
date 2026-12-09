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
            if r["metric"] not in DELTA_METRICS or not r["category"] or r["source"] == "hn":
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

    def new_categories(self) -> list[dict]:
        """Categories/tags with <7 days of history.

        Anything whose first observation falls in the window (<7 days old) gets
        NO change_7d and is listed here instead of rising_categories — a newly
        tracked tag must not report a fake +900%.
        """
        first = self.category_first_seen()
        seen = {(r["source"], r["category"])
                for r in self.latest() if r["category"] and r["source"] != "hn"}
        out = []
        for source, category in sorted(seen):
            fs = first.get((source, category))
            if fs is None or fs < self.window_start:
                continue  # has >=7 days of history → rising_categories territory
            n = self.conn.execute(
                """SELECT COUNT(DISTINCT item_id) FROM snapshot
                   WHERE source=? AND category=? AND captured_at>=?""",
                (source, category, self.window_start)).fetchone()[0]
            out.append({
                "ref": category_ref(source, category),
                "domain": "game" if source == "steam" else "app",
                "first_seen": date_str(fs),
                "items": n,
            })
        out.sort(key=lambda c: c["items"], reverse=True)
        return out[:CAP_NEW_CATEGORIES]

    def new_entrants(self) -> list[dict]:
        first_seen = {}
        for r in self.conn.execute(
                """SELECT source,item_id,MIN(captured_at) first FROM snapshot
                   GROUP BY 1,2""").fetchall():
            first_seen[(r["source"], r["item_id"])] = r["first"]
        out = []
        for r in self.latest():
            key = (r["source"], r["item_id"])
            first = first_seen.get(key)
            if first and first >= self.window_start and r["metric"] in ("rank", "new_release_rank"):
                out.append({
                    "ref": item_ref(*key),
                    "name": r["name"] or r["item_id"],
                    "rank": int(r["value"]),
                })
        # dedupe
        seen = set()
        uniq = []
        for e in out:
            if e["ref"] not in seen:
                seen.add(e["ref"])
                uniq.append(e)
        uniq.sort(key=lambda e: e["rank"])
        return uniq[:CAP_ENTRANTS]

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