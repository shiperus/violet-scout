#!/usr/bin/env bash
# Violet Scout install/upgrade — idempotent. Run: ./deploy/install.sh
#
# Creates the venv + deps, initializes the DB, writes .env from .env.example if
# missing, symlinks the Hermes skills (if Hermes is present), and installs+starts
# the dashboard systemd unit (generated from the portable template).
#
# All paths are derived from this file's location, so it works from anywhere.
set -euo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)"
cd "$ROOT"
PY="$ROOT/.venv/bin/python"

echo "==> venv"
if [[ ! -x "$PY" ]]; then
    python3 -m venv .venv
fi
"$PY" -m pip install --quiet --upgrade pip
"$PY" -m pip install --quiet requests python-dotenv google-play-scraper \
    jsonschema fastapi uvicorn jinja2 python-multipart pyyaml markdown-it-py

echo "==> .env"
if [[ ! -f .env ]]; then
    cp .env.example .env
    echo "    created .env from .env.example — edit it (host/port/secrets)."
fi

echo "==> database"
mkdir -p data
"$PY" -c "import sys; sys.path.insert(0, '$ROOT'); import db; db.ensure_db(); print('    db ready:', db.config.DB_PATH); print('    schema version:', [r['version'] for r in db.connect().execute('select version from schema_version')])"

# Hermes skills (optional). Symlinking only needs Hermes to be present; the
# skills' ROOT default line in SKILL.md is what points them at the repo.
HERMES_SKILLS_DIR="${TS_HERMES_SKILLS_DIR:-$HOME/.hermes/profiles/coding/skills}"
echo "==> Hermes skills (optional)"
if [[ -d "$HOME/.hermes" ]]; then
    mkdir -p "$HERMES_SKILLS_DIR/trend-scout" "$HERMES_SKILLS_DIR/idea-concept"
    ln -sf "$ROOT/skill/trend-scout/SKILL.md" "$HERMES_SKILLS_DIR/trend-scout/SKILL.md"
    ln -sf "$ROOT/skill/idea-concept/SKILL.md" "$HERMES_SKILLS_DIR/idea-concept/SKILL.md"
    echo "    linked skills into $HERMES_SKILLS_DIR"
    echo "    (if your repo path differs from the skills' ROOT default, edit the"
    echo "     'ROOT=' line at the top of each SKILL.md)"

else
    echo "    Hermes not found under ~/.hermes — skipped (collect + dashboard still work;"
    echo "    weekly reports / specs need Hermes + the skills)."
fi

echo "==> dashboard service"
sudo sed -e "s|@ROOT@|$ROOT|g" -e "s|@ROOT_USER@|$(id -un)|g" \
    deploy/trend-scout-dashboard.service.in > /etc/systemd/system/trend-scout-dashboard.service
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