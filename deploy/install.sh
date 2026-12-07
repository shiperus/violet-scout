#!/usr/bin/env bash
# Trend Scout install/upgrade — idempotent. Run: ./deploy/install.sh
#
# Creates the venv + deps, initializes the DB, writes .env from .env.example if
# missing, symlinks the trend-scout skill for Hermes, installs+starts the
# dashboard systemd unit, and prints the cron commands.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
PY="$ROOT/.venv/bin/python"

echo "==> venv"
if [[ ! -x "$PY" ]]; then
    python3 -m venv .venv
fi
"$PY" -m pip install --quiet --upgrade pip
"$PY" -m pip install --quiet requests python-dotenv google-play-scraper \
    jsonschema fastapi uvicorn jinja2 python-multipart pyyaml

echo "==> .env"
if [[ ! -f .env ]]; then
    cp .env.example .env
    echo "    created .env from .env.example — edit it (host/port/secrets)."
fi

echo "==> database"
mkdir -p data
"$PY" -c "import sys; sys.path.insert(0, '$ROOT'); import db; db.ensure_db(); print('    db ready:', db.config.DB_PATH); print('    schema version:', [r['version'] for r in db.connect().execute('select version from schema_version')])"

echo "==> skill symlinks"
mkdir -p "$HOME/.hermes/profiles/coding/skills/trend-scout"
ln -sf "$ROOT/skill/trend-scout/SKILL.md" "$HOME/.hermes/profiles/coding/skills/trend-scout/SKILL.md"
mkdir -p "$HOME/.hermes/profiles/coding/skills/idea-spec"
ln -sf "$ROOT/skill/idea-spec/SKILL.md" "$HOME/.hermes/profiles/coding/skills/idea-spec/SKILL.md"
echo "    linked to ~/.hermes/profiles/coding/skills/trend-scout/SKILL.md"

echo "==> dashboard service"
sudo cp deploy/trend-scout-dashboard.service /etc/systemd/system/trend-scout-dashboard.service
sudo systemctl daemon-reload
sudo systemctl enable --now trend-scout-dashboard
sudo systemctl --no-pager status trend-scout-dashboard --lines=3 || true

echo
echo "==> cron (run once, if not already present):"
echo "  hermes cron create \"0 */6 * * *\" \"trend-scout collect\" --no-agent --script trend-scout-collect.sh"
echo "  hermes cron create \"0 9 * * 1\" \"Run the trend-scout skill weekly report\" --skill trend-scout"
echo "  hermes cron create \"*/10 * * * *\" \"trend-scout spec dispatch\" --no-agent --script trend-scout-spec-dispatch.sh"
echo
echo "Dashboard: http://\${TS_DASHBOARD_HOST:-127.0.0.1}:\${TS_DASHBOARD_PORT:-8080}"