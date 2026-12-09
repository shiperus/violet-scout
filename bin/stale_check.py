"""Daily watchdog: alert if no successful collection ran in the past 24 h.

Used by a no-agent cron. Prints an alert line (delivered verbatim) only when
stale; silent otherwise.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import db  # noqa: E402


def main() -> int:
    conn = db.connect()
    since = int(time.time()) - 24 * 3600
    n = conn.execute(
        """SELECT COUNT(*) AS n FROM run_log
           WHERE job LIKE 'collect:%' AND status IN ('ok','partial')
             AND started_at >= ?""", (since,)).fetchone()["n"]
    conn.close()
    if n == 0:
        print("Violet Scout: no successful collection in the past 24h")
    return 0  # empty stdout = silent; alert text delivered when stale


if __name__ == "__main__":
    sys.exit(main())