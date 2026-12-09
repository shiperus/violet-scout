#!/usr/bin/env bash
# Violet Scout collection entry point (no-agent cron, every 6 h).
#
# Silent on success/partial (empty stdout) so the cron doesn't spam Telegram;
# prints an alert line only if a source run failed (non-zero exit).
set -euo pipefail
# Resolve the real file path so this works whether invoked directly or through a
# symlink in ~/.hermes/profiles/coding/scripts/ (the cron scheduler's location).
SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
cd "$SCRIPT_DIR/.."            # repo root
VENV_PY="$(pwd)/.venv/bin/python"
if [[ ! -x "$VENV_PY" ]]; then
    echo "Violet Scout: .venv missing; run ./deploy/install.sh" >&2
    exit 1
fi
exec "$VENV_PY" bin/collect_all.py "$@"