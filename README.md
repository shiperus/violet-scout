# Trend Scout

Self-hosted pipeline on the Raspberry Pi that collects **game and app market
signals**, uses Hermes to summarize trends and generate evidence-backed ideas,
and shows the results on a personal dashboard.

Implementation follows `trend-scout-design.md`. Built phase by phase;
**Phases 1–3 are built and live-verified on the Pi.**

## Status

| Phase | Scope | Status |
| --- | --- | --- |
| 1 | Schema, Steam + Google Play collectors, `collect_all`, `run_log` | ✅ built & live-verified |
| 2 | `trends.py`, `report.schema.json`, `ingest.py`, `trend-scout` skill, Telegram digest + alerts | ✅ built & tested |
| 3 | Dashboard (FastAPI + HTMX), systemd, feedback API | ✅ built & live (systemd) |
| 4 | More sources, better clustering, Hub tabs | pending |

## Layout

```
schema/             db.sql (the contract) + report.schema.json
config.py           env-driven configuration (.env at repo root)
db.py               SQLite (WAL) helpers + run_log
collectors/         base.py + steam.py + gplay.py
bin/
  collect_all.py    collection orchestration (per-source run_log)
  collect_all.sh    no-agent cron entry point (silent on success)
  trends.py         weekly delta/cluster computation → /tmp/trends.json
  ingest.py         validate report JSON, insert, print Telegram digest
  stale_check.py    daily "no collection in 24 h" watchdog
skill/trend-scout/  weekly synthesis instructions (symlinked into Hermes)
dashboard/          FastAPI app + Jinja2/HTMX templates + static
deploy/             systemd unit + install.sh
tests/              offline fixture-based tests (28)
```

## Cron jobs (Hermes, coding profile)

| Job | Schedule | Kind |
| --- | --- | --- |
| `trend-scout collect` | every 6 h | no-agent script (silent on success) |
| `trend-scout weekly report` | Mon 09:00 WIB | agent + `trend-scout` skill (delivery: local — read on the dashboard) |
| `trend-scout stale check` | daily 08:00 | no-agent watchdog |

## Setup / upgrade

```bash
./deploy/install.sh    # idempotent: venv, deps, DB, .env, skill symlink, systemd
```

## Dashboard

`http://127.0.0.1:8080` by default (local-only until Tailscale is set up).
Pages: **Ideas** board (rate ideas → shows up in next week's memory),
**Trends** (30-day sparklines), **Reports**, **Run health**. JSON API under
`/api/*` for a future Android client.

## Tests

```bash
.venv/bin/python -m pytest -q   # offline; real endpoints are marked `live`
```

## Conventions

- Secrets live only in `.env` (never committed); `.env.example` documents them.
- The SQLite DB and runtime data are git-ignored.
- Every collector is bounded by a per-source request budget and has an offline
  test seam (recorded fixtures).