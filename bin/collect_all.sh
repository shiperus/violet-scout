#!/usr/bin/env bash
# Trend Scout collection entry point (no-agent cron, every 6 h).
#
# Silent on success/partial (empty stdout) so the cron doesn't spam Telegram;
# prints an alert line only if a source run failed (non-zero exit).
set -euo pipefail
cd "$(dirname "$0")/.."          # repo root
VENV_PY="$(pwd)/.venv/bin/python"
if [[ ! -x "$VENV_PY" ]]; then
    echo "Trend Scout: .venv missing; run ./deploy/install.sh" >&2
    exit 1
fi
exec "$VENV_PY" bin/collect_all.py "$@"