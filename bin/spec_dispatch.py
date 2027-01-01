"""Spec generation dispatcher (v3). No-agent cron, every 10 minutes.

Claims the oldest queued doc_job and runs a single idea-concept generation
through Hermes one-shot mode. spec_ingest.py marks a job `done`; the dispatcher
only marks failures (timeout, hermes error, crashed run). When the queue is empty
it exits immediately without calling Hermes — no LLM tokens spent.

Stale handling: a job left `running` for more than STUCK_SECONDS (e.g. after a
reboot) is reset to `failed` with error 'stale'.
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import db  # noqa: E402

STUCK_SECONDS = 20 * 60   # a running job older than this is considered dead
RUN_TIMEOUT = 15 * 60     # hard cap per generation


def reset_stale(conn) -> None:
    now = int(time.time())
    conn.execute(
        """UPDATE doc_job SET status='failed', finished_at=?, error='stale'
           WHERE status='running' AND started_at IS NOT NULL AND started_at < ?""",
        (now, now - STUCK_SECONDS))
    conn.commit()


def claim(conn) -> dict | None:
    """Claim the oldest queued job (atomically -> running), or None."""
    now = int(time.time())
    row = conn.execute(
        """UPDATE doc_job SET status='running', started_at=?
           WHERE id = (SELECT id FROM doc_job
                       WHERE status='queued' ORDER BY requested_at LIMIT 1)
           RETURNING id, idea_id""", (now,)).fetchone()
    conn.commit()
    return dict(row) if row else None


def main(argv: list[str] | None = None) -> int:
    conn = db.connect()
    reset_stale(conn)
    job = claim(conn)
    if not job:
        conn.close()
        return 0  # empty queue: exit fast, no Hermes

    started = int(time.time())
    exit_code = 0
    reason = None
    try:
        subprocess.run(
            ["hermes", "chat", "-Q", "-s", "idea-concept",
             "-q", f"Run the idea-concept skill for doc_job {job['id']}"],
            timeout=RUN_TIMEOUT, check=True)
        # Success: the skill's spec_ingest.py marks the job done and logs run_log.
    except subprocess.TimeoutExpired:
        reason = f"timeout after {RUN_TIMEOUT // 60} minutes"
        exit_code = 1
    except Exception as exc:  # subprocess.CalledProcessError, FileNotFoundError, ...
        reason = str(exc)
        exit_code = 1
    finally:
        if reason:
            finished = int(time.time())
            conn.execute(
                "UPDATE doc_job SET status='failed', finished_at=?, error=? WHERE id=?",
                (finished, reason, job["id"]))
            db.log_run(conn, f"spec:{job['idea_id']}", started, finished,
                       "failed", 0, reason)
            conn.commit()
        conn.close()
    return exit_code


if __name__ == "__main__":
    sys.exit(main())