# Violet Scout

Self-hosted pipeline on a Raspberry Pi (or any Linux box) that tracks **what's
trending in games and apps**, uses an LLM agent to turn it into evidence-backed
product ideas, auto-writes a **technical spec** for any idea you decide to
build, and shows everything on a local dashboard.

![Violet Scout dashboard](docs/trend-scout-recording-2026-12-25.gif)

- **Collect** — Steam (top sellers + tag watchlist), Google Play (charts +
  low-star reviews), Hacker News (Ask/Show HN). No credentials required.
- **Synthesize** — a weekly run computes 7-day deltas and an LLM agent writes
  a validated report: 3 game + 3 app ideas, each ranked, scored
  (demand/gap/feasibility) with reasons, citing real evidence.
- **Spec** — move an idea to **Building** and a technical design doc
  generates in the background, with the agent picking a stack per idea
  (Godot/Unity/Unreal for games; Compose/KMP/Flutter for apps).
- **Dashboard** — FastAPI + HTMX: ideas board, trends charts, reports, run
  health.

## Quickstart

Requires **Python 3.11+**. This sets up collection + the dashboard; the LLM
report/spec features need Hermes Agent — see **Advanced setup** below.

```bash
git clone <your-repo-url> trend-scout
cd trend-scout
./deploy/install.sh            # venv, deps, DB, .env (from .env.example), systemd unit

# one-off collection (the cron does this every 6h):
.venv/bin/python bin/collect_all.py

# dashboard (also started as a systemd unit by install.sh):
.venv/bin/uvicorn dashboard.app:app --host ${TS_DASHBOARD_HOST:-127.0.0.1} --port ${TS_DASHBOARD_PORT:-8080}
```

Open `http://<host>:8080`. Tests are fully offline:

```bash
.venv/bin/python -m pytest -q      # 92 tests, no network
```

## Architecture

One shared SQLite database (WAL) that producers write and consumers read; no
component calls another directly.

```text
                        ┌─────────────────────────────────────────────┐
 Steam ─┐               │                                             │
 Play  ─┼──► collectors ─► SQLite data/trends.db (WAL) ─► dashboard ──┤
 HN    ─┘    (no LLM,    │  snapshots / complaints / reports / ideas /  │
             budgeted,   │  feedback / run_log                        │
             6h cron)    │                                             │
                        │        ▲                                    │
                        │        │ trends.json (7-day deltas)          │
                        │  Hermes weekly skill (LLM) ──► ingest.py ────┤
                        │  trends.py → agent writes 6 ideas → validates │
                        │  → inserts → digest                          │
                        └─────────────────────────────────────────────┘

 Spec generation (click "Building"):
 feedback API → queued `doc_job` → 10-min dispatcher → Hermes `idea-spec`
 skill (context → decisions → markdown) → spec_ingest.py validates → stores a
 versioned spec → shown in the Spec tab.
```

Collectors write; the dashboard reads everything and writes only `feedback`;
Hermes (through the skills) writes validated reports and specs.

**Design principles**

1. **Scripts collect, the agent reasons.** Deterministic HTTP/SQL stays in
   Python; the LLM only reads `trends.json` (a few KB) and writes JSON, so
   runs stay cheap and reproducible.
2. **The DB is the contract.** Nothing is formatted for the UI by the agent —
   a replacement UI (e.g. an Android client) uses the same `/api/*` backend
   unchanged.
3. **Evidence or it didn't happen.** Every idea cites ≥2 `ref`s from
   `trends.json` (≥1 category/cluster-level) — enforced by `ingest.py`, so the
   LLM can't invent refs.
4. **Validate before insert.** LLM output is untrusted until it passes the
   JSON schema + rule checks.
5. **Fail loudly, skip gracefully, secrets stay local.** Every run writes a
   `run_log` row; a collector without credentials logs `skipped` instead of
   failing. Secrets live only in `.env` (never committed; `data/`, `.venv/`
   and `.env` are all git-ignored).

## Features

- Hybrid **Steam tag watchlist**: pinned tags always tracked + tags
  discovered from top sellers, kept for 28 days.
- Strong **validation** before anything hits the DB: ideas must be 3 game +
  3 app, ranks unique per domain, each score dimension uses ≥3 distinct
  values, no near-duplicate titles.
- **Spec generation** queue + worker: job dedup, 10-min dispatcher through a
  Hermes skill, offline validation (schema, sections, Mermaid, evidence
  refs), versioned (`v1`, `v2`, …) + per-version files.
- Each collector is request-budgeted and offline-testable against recorded
  fixtures.

## Layout

```
bin/           collect_all, trends, ingest, stale_check, spec_{context,dispatch,ingest}
collectors/    base + steam + gplay + hn (one module, shared interface)
dashboard/     FastAPI app + Jinja2/HTMX templates + static
schema/        db.sql, report.schema.json, decisions.schema.json, migrations/
templates/     spec_game.md / spec_app.md (stack chosen per idea)
skill/         trend-scout + idea-spec (Hermes skills)
deploy/        install.sh + systemd unit template
tests/         offline suite + recorded fixtures
```

## Config

- `.env` — real settings/secrets (never committed). `.env.example`
  documents every key with safe defaults.
- `config.yaml` — Steam pinned tags + discovery TTL, list caps.
- The SQLite DB lives in `data/trends.db` (WAL); `data/` is git-ignored.

<details>
<summary><strong>Advanced setup: enabling the LLM features (weekly report / specs)</strong></summary>

These run through **Hermes Agent** and need two things:

1. **Hermes with an LLM provider** configured.
2. **The two skills linked into Hermes.** `install.sh` does this
   automatically when it finds `~/.hermes`; otherwise set
   `TS_HERMES_SKILLS_DIR` to your Hermes skills dir and symlink
   `skill/trend-scout` and `skill/idea-spec`.

Then create the cron jobs (install.sh prints these):

```bash
hermes cron create "0 */6 * * *" "trend-scout collect" --no-agent --script trend-scout-collect.sh
hermes cron create "0 9 * * 1"   "Run the trend-scout skill weekly report" --skill trend-scout
hermes cron create "*/10 * * * *" "trend-scout spec dispatch" --no-agent --script trend-scout-spec-dispatch.sh
```

The skills reference the repo via `ROOT="${TS_REPO_ROOT:-<your-path>}"` — set
`TS_REPO_ROOT` (or edit that one default line in each `SKILL.md`) so the
agent finds your clone.

</details>
