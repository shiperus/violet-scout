"""Collection entry point.

Runs every collector, inserts its snapshots and complaints into the shared DB,
and writes a run_log row per source. A source that fails or is skipped does not
stop the others. stdout is *silent on ok/partial/skipped* so the no-agent cron
stays quiet (watchdog pattern); a failed source prints to stdout so the cron
delivers an alert line.
"""
from __future__ import annotations

import os
import sys
import time

# Make repo-root modules importable when running as `python3 bin/collect_all.py`.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import db
from collectors.base import CollectResult, SkipCollector
from collectors.gplay import GPlayCollector
from collectors.hn import HNCollector
from collectors.reddit import RedditCollector
from collectors.steam import SteamCollector

# MVP: Steam + Google Play + HN (no credentials). Reddit is optional and skips
# without credentials.
COLLECTORS = {
    "steam": (SteamCollector, config.BUDGET_STEAM),
    "gplay": (GPlayCollector, config.BUDGET_GPLAY),
    "hn": (HNCollector, config.BUDGET_HN),
    "reddit": (RedditCollector, 0),
}


def run_one(conn, name: str, collector, budget: int) -> CollectResult:
    started = int(time.time())
    result = collector.collect(budget=budget, conn=conn)
    rows_written = 0
    try:
        rows_written += db.insert_snapshots(conn, result.snapshots)
        rows_written += db.insert_complaints(conn, result.complaints)
    except Exception as exc:  # DB failure overrides the collector status.
        result.status = "failed"
        result.error = f"db insert failed: {exc}"
    result.rows_written = rows_written
    finished = int(time.time())
    db.log_run(conn, f"collect:{name}", started, finished,
               result.status, rows_written, result.error)
    return result


def main() -> int:
    conn = db.ensure_db()
    exit_code = 0
    for name, (cls, budget) in COLLECTORS.items():
        collector = cls()
        try:
            result = run_one(conn, name, collector, budget)
        except SkipCollector as exc:  # no credentials / disabled by design
            started = int(time.time())
            db.log_run(conn, f"collect:{name}", started, int(time.time()),
                       "skipped", 0, str(exc))
            continue
        except Exception as exc:  # unhandled — treat as failed
            started = int(time.time())
            db.log_run(conn, f"collect:{name}", started, int(time.time()),
                       "failed", 0, str(exc))
            print(f"Violet Scout: collect:{name} failed: {exc}")
            exit_code = 1
            continue

        if result.status == "failed":
            print(f"Violet Scout: collect:{name} failed: {result.error or 'unknown error'}")
            exit_code = 1
        # 'ok', 'partial' and 'skipped' are silent (no Telegram spam every 6 h).
    conn.close()
    return exit_code


if __name__ == "__main__":
    sys.exit(main())