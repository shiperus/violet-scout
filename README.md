# Trend Scout

Self-hosted pipeline on the Raspberry Pi that collects **game and app market
signals**, uses Hermes to summarize trends and generate evidence-backed ideas,
and shows the results on a personal dashboard.

Implementation follows `trend-scout-design.md`. This repo is built phase by
phase; **Phase 1 (data foundation)** is current.

## Status

| Phase | Scope | Status |
| --- | --- | --- |
| 1 | Schema, Steam + Google Play collectors, `collect_all`, `run_log` | ✅ built & live-verified |
| 2 | Weekly synthesis (`trends.py`, `ingest.py`, `trend-scout` skill, Telegram) | pending |
| 3 | Dashboard (FastAPI + HTMX), systemd, Tailscale | pending |
| 4 | More sources, better clustering, Hub tabs | pending |

## Layout

```
schema/db.sql       SQLite schema (the contract)
config.py           env-driven configuration (.env at repo root)
db.py               SQLite (WAL) helpers + run_log
collectors/         base.py + steam.py + gplay.py
bin/collect_all.py  orchestration loop (runs each collector, writes run_log)
bin/collect_all.sh  no-agent cron entry point (silent on success)
tests/              offline fixture-based tests (no network)
```

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -r <deps from pyproject.toml>
cp .env.example .env      # fill in secrets (only Reddit needs real creds; skipped in Phase 1)
.venv/bin/python bin/collect_all.py
```

## Tests

```bash
.venv/bin/python -m pytest -q   # offline; real endpoints are marked `live`
```

## Conventions

- Secrets live only in `.env` (never committed); `.env.example` documents them.
- The SQLite DB and runtime data are git-ignored.
- Every collector is bounded by a per-source request budget and an offline
  test seam (recorded fixtures).