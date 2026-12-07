#!/usr/bin/env bash
# v3: spec-generation dispatcher (no-agent cron, every 10 min).
# Silent on an empty queue; exits non-zero (and alerts) on a dispatch failure.
exec /home/shiperus/trend-scout/.venv/bin/python /home/shiperus/trend-scout/bin/spec_dispatch.py