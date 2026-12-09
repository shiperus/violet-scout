#!/usr/bin/env bash
# v3: spec-generation dispatcher (no-agent cron, every 10 min).
# Silent on an empty queue; exits non-zero (and alerts) on a dispatch failure.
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
exec "$VENV_PY" bin/spec_dispatch.py "$@"