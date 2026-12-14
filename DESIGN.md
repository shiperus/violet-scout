# Violet Scout — Technical Design

**Self-hosted game/app market-signal pipeline** · Raspberry Pi · Dec 2026 · CJ (`shiperus`)

> **Brief for the coding agent**
>
> - This is the technical design doc for **Violet Scout** (formerly Trend Scout), the
>   self-hosted pipeline that collects game/app market signals, synthesizes them into a
>   weekly evidence-backed idea report, generates technical design docs for ideas CJ
>   chooses to build, and shows it all on a personal dashboard.
> - **Scripts collect, the agent reasons.** Deterministic HTTP/SQL stays in Python
>   (`collectors/`, `bin/`); the LLM only explains, ideates and scores — and every LLM
>   output is validated before it touches the DB.
> - The SQL schema, `trends.json` shape and report schema are **contracts**. Change
>   them only via versioned migrations (`schema/migrations/NNN.sql`), never by editing
>   `schema/db.sql` retroactively for a live DB.
> - The database is the contract; the dashboard is replaceable. Nothing is formatted
>   for the UI by the agent.
> - Deploy is direct on CJ's Pi (no PR); feature-branch + bot identity
>   (`violet-coding-agent`) for commits, migrations applied via `db.migrate()`, backup
>   before schema changes.

## 1. Concept and scope

Violet Scout answers: **what is rising in games and mobile apps right now, and what
should CJ build next?** It turns raw public market signals into ranked, evidence-backed
idea suggestions, and once CJ commits to an idea (moves it to Building), it produces a
complete technical design document that a coding agent can build from.

**Core flow (the loop):**

1. **Collect** — every 6 hours, no-LLM Python collectors pull Steam, Google Play and
   HN Algolia signals into SQLite.
2. **Synthesize** — every Monday 09:00 WIB, `trends.py` reduces the week's raw rows to a
   compact `trends.json`, the LLM writes a 6-idea report (3 game / 3 app), and
   `ingest.py` validates (schema, evidence integrity, ranking, score spread, domain
   balance, near-duplicates) before inserting.
3. **Decide** — CJ rates ideas on the dashboard (like/reject/build/archive, 1–5 scores
   for manual ideas, notes). Feedback feeds the next report's memory.
4. **Spec** — ideas moved to Building get a queued `doc_job`; a 10-minute dispatcher
   runs the `idea-spec` skill, which researches, decides, and writes a validated
   `DESIGN.md` + pretty `DESIGN.html` stored per-idea per-version.
5. **Ship** — done ideas (product URL, completed date, shipped note) export to a
   `portfolio.json` snapshot CJ's future public portfolio site consumes.

**In scope (built):** Steam + Google Play + HN collectors; weekly synthesis with ranked
scores; hybrid Steam tag watchlist; manual idea submission; edit + rate manual ideas;
done/reopen lifecycle; spec generation with manual .md upload; portfolio export; LAN
dashboard with ideas/trends/reports/run-health.

**Non-goals:**
- Real-time monitoring (collect every 6h, synthesize weekly).
- Scraping sites that forbid it or working around rate limits / access gates.
- Building or validating products automatically — Violet Scout suggests; CJ decides.
- Public exposure: the dashboard is LAN-only, no auth, never expose to the internet.

## 2. Market context

Signals are chosen to answer three questions: **what people buy/play** (Steam), **what
people install and complain about** (Google Play), and **what builders want** (HN Ask/Show HN).

| Source | Signals | Notes |
| --- | --- | --- |
| Steam store + SteamSpy | Top sellers, new releases, ccu, owners, review counts, tags | No review *text*: the `appreviews` endpoint is session-gated headless (verified non-goal; SteamSpy gives counts only). |
| Google Play (`google-play-scraper`) | Search-based charts, installs, rating, low-star review text | Lib ships no `top_charts` (verified); `filter_score_with` is broken → low-star filtering is client-side. Play = search position, not a true chart rank. |
| HN Algolia (Ask/Show HN) | Post points/comments, first 500 chars of text | Free, no key. Replaced Reddit (no self-service API anymore). |

Complaint text (the "what people want" voice) comes from **Play low-star reviews + HN**;
Steam does not contribute complaint text by design. Tags are tracked with a **hybrid
watchlist**: pinned tags from `config.yaml` (roguelike, cozy, survival, automation,
horror, deckbuilder) always tracked; tags seen on top sellers/new releases are inserted
`source='discovered'` and deactivated after 28 days unseen.

## 3. Architecture

One shared SQLite database (WAL), producers write, consumers read, no component calls
another directly.

```mermaid
flowchart TD
    S[Steam / SteamSpy] -->|cron every 6h| C[bin/collect_all.py]
    G[Google Play] --> C
    H[HN Algolia] --> C
    C -->|Snapshot + Complaint rows| DB[(SQLite WAL<br/>data/trends.db)]
    DB --> T[bin/trends.py]
    T -->|trends.json| W[weekly cron 0900 Mon<br/>trend-scout skill + LLM]
    W -->|report.json| I[bin/ingest.py]
    I -->|validated report/trend/idea rows| DB
    DB --> D[dashboard/app.py<br/>FastAPI + HTMX]
    D --> U[CJ's phone / browser]
    DB -->|status building| Q[doc_job queue]
    Q -->|cron */10| SD[bin/spec_dispatch.py<br/>idea-spec skill]
    SD -->|DESIGN.md + DESIGN.html| SI[bin/spec_ingest.py]
    SI --> DB
    SI --> F[(data/specs/slug/vN/)]
    DB --> E[bin/export_portfolio.py]
    E --> P[(data/export/portfolio.json<br/>+ copied spec HTML)]
```

**Run triggers (Hermes cron, coding profile):**

| Job | Schedule | Kind |
| --- | --- | --- |
| `trend-scout collect` (`fcb6273b7bca`) | every 6h | no-agent script `trend-scout-collect.sh` → `collect_all.py` |
| `trend-scout weekly report` (`ac2967dcc7c0`) | Mon 09:00 WIB | agent + `trend-scout` skill, deliver **local** (dashboard only) |
| `trend-scout spec dispatch` (`72c4b35301e6`) | every 10 min | no-agent script → `spec_dispatch.py`, deliver local |
| `trend-scout stale check` (`72c644e3b5e1`) | daily 08:00 | no-agent watchdog |

## 4. Data

SQLite in WAL mode at `data/trends.db`; timestamps are Unix seconds UTC. Schema is
versioned (`schema_version` table), currently **v6**; live migrations under
`schema/migrations/`. `db.connect()` uses `check_same_thread=False` (FastAPI
threadpool-safe).

```mermaid
erDiagram
    report ||--o{ trend : "one per week"
    report ||--o{ idea : "6 ideas (3 game / 3 app)"
    report ||--|| report_meta : "trends_json raw_json"
    idea ||--o{ feedback : "CJ's actions + notes"
    idea ||--o{ doc_job : "spec queue (queued/run/done/failed)"
    idea ||--o{ idea_doc : "spec versions v1..vN"
    snapshot { } : "raw time series per item/metric"
    complaint { } : "low-star reviews + HN posts"
    run_log { } : "health per job run"
    steam_watchlist { } : "pinned + discovered tags"
```

Key entities and contracts:

- **`snapshot`** — PK `(source, item_id, metric, captured_at)`; metrics: `rank`,
  `new_release_rank`, `ccu`, `owners`, `review_count`, `installs`, `rating`, `tag_items`.
- **`complaint`** — deduped by `text_hash`; rating NULL for HN.
- **`report` / `trend` / `idea`** — report stores `raw_json` (audit) and
  `trends_json` (the weeks' signal the spec pipeline later resolves evidence against).
  Ideas carry `rank` (1–3 per domain), `score_demand/gap/feasibility` (1–5 ints),
  `score_reasons` (JSON), `source` (`llm`/`manual`), `mvp_weeks`, and v6
  `product_url` / `completed_at` / `shipped_note` for done ideas. Status:
  `new → liked/building/rejected/archived`, any → `done`, `done → building` (reopen).
- **`doc_job` / `idea_doc`** — spec queue; one job per idea unless queued/running
  (dedupe). `idea_doc.version` unique per idea; stores decisions JSON, Markdown, HTML,
  model; files also written to `data/specs/<slug>/v<N>/`.
- **`run_log`** — `job`, `started_at`, `finished_at`, `status`
  (`ok/partial/failed/skipped`), `rows_written`, `error`.

**`ref` conventions** (the evidence IDs the LLM must cite): `steam:<appid>`,
`steam-tag:<tag>`, `gplay:<package>`, `gplay-cat:<category>`, `hn:<object_id>`,
`gplay-cat:<cat>#<term>` / `hn-cat:…#<term>` for complaint clusters. `ingest.py`
rejects any idea whose evidence isn't in that week's `trends.json`, and requires at
least one ref from `rising_categories`/`new_categories`/`complaint_clusters`
(evidence-strength rule). The weekly skill prompt additionally asks for a concrete
item ref (`steam:<appid>`/`gplay:<package>`) beside the category ref when a suitable
one exists — a preference, not a validation rule.

**trends.json caps** (keeps the LLM prompt ≈8k tokens): 30 rising items, 15 rising
categories, 10 new categories, 15 new entrants, 20 complaint clusters. Items/categories
with <7 days of history get NO `change_7d` — they land in `new_*`, never in `rising_*`
(no fake +900%).

**Retention (design intent):** snapshots older than 180 days roll up to daily rows by a
monthly job, then raw rows delete. Reports/ideas/feedback kept indefinitely. *Not yet
implemented — see Open questions.*

## 5. Screens and UX

FastAPI + Jinja2 + HTMX; every interaction is a partial swap, no page build step.

- **Ideas board** — three panes: status/week sidebar (counts), compact list (rank,
  domain badge, D/G/F words, MVP weeks), detail pane with **Overview + Spec tabs**.
  URL state in the query string (`?status=&domain=&sort=&week=&id=`), keyboard
  shortcuts (j/k/l/r/b/a/n), one-click Like/Reject/Build/Archive, optional note. Mobile
  <768px collapses to tabbed single-view.
- **Manual ideas** — "+ New idea" inline form; manual ideas are editable + rate-able
  (1–5 D/G/F inputs) and gain a `manual` source badge; LLM ideas stay read-only.
- **Done lifecycle** — "Mark as done" form (product URL, date, note); done ideas show a
  shipped block + Reopen → Building.
- **Spec tab** — job status while queued/running, then version picker + **View doc**
  (self-contained HTML, client-side Mermaid) + Download .md + Rebuild Doc + Upload .md
  (manual, gated on Building). Never shows for non-building ideas except existing docs.
- **Trends / Reports / Run health** — rising items/categories with 30-day series,
  weekly report archives, per-job health table from `run_log`.

Score display is **qualitative words** (D Strong · G Some room · F Easy) over 1–5
inputs; DB stores ints, dashboard maps via `score_word` filter.

## 6. Tech choices

| Choice | Why |
| --- | --- |
| Python 3.13 + venv | Pi-native, PEP 668 handled via repo `.venv` |
| SQLite (WAL) + `sqlite3` stdlib | One file, concurrent readers, no server; same-thread flag set for FastAPI |
| FastAPI + Uvicorn (systemd) | Lightweight JSON API + HTML partials in one app; `check_same_thread=False` required |
| Jinja2 + HTMX | No build step, server-rendered fragments, small DOM swaps |
| `google-play-scraper` (urllib, not requests) | Only maintained Play path; budget guard patches both transport seams |
| SteamSpy + store `featuredcategories` | Tag/review-count discovery without Steam Web API key; `appreviews` text is a known gate |
| `markdown-it-py` | Server-side spec rendering; shared render env so Mermaid ids stay unique |
| Hermes cron (no-agent scripts + agent jobs) | Collect is script-only (no tokens); synthesis/specs are agent jobs; specs deliver local only |

Deploy: systemd unit `trend-scout-dashboard.service` runs uvicorn from the repo
worktree (`0.0.0.0:8080`, LAN-only, no auth). Collect/spec/stale jobs run fresh from
the worktree each tick. No Docker, no CI — CJ's own machine, direct deploy.

## 7. Milestones

| Version | What landed | Status |
| --- | --- | --- |
| v1 | Data foundation: schema, Steam/Play/HN collectors, collect-all + run_log | done |
| v2 | Weekly synthesis: trends.py, report schema + ingest checks, dashboard 3-pane, rank/score_reasons, hybrid Steam watchlist, HN replaces Reddit | done |
| v3 | Spec generation: doc_job queue, dispatcher, idea-spec skill, templates, validation, Spec tab, DESIGN.html | done |
| v5 | Manual ideas + edit/rate + **Violet Scout rebrand** (display-only rename; infra ids stay `trend-scout`) | done, deployed |
| v6 | Done status + finish-capture columns + `bin/export_portfolio.py` → portfolio.json | done, deployed |
| v6.1 | **Steam visibility fix** (`fb3f798`): source-fair caps + Steam tag presence in trends.json | done, deployed |
| next | 180-day snapshot rollup; GitHub publish (`gh repo create` — public/private TBD); Tailscale/remote dashboard; richer rising trends (needs full 7-day history — first expected Dec 21) | backlog |

## 8. Testing

Offline-first: `cd /home/shiperus/trend-scout && .venv/bin/python -m pytest -q`
(~90+ tests). Collectors run against recorded fixtures (FakeSession/`responses` /
function-level patches for google-play-scraper); live endpoints are `@pytest.mark.live`
and skipped by default. Migration tests assert version bumps + idempotency. Known
pre-existing failure: `test_health_page_readable_dates` (stale hardcoded date on clean
HEAD) — unrelated to features.

## 9. Risks and open questions

| Risk | Impact | Mitigation |
| --- | --- | --- |
| Endpoint drift (Steam, Play) | Collector stops, trends thin | One module per source, run_log alerts after 2 failures, fixture tests |
| LLM invents evidence / repeats ideas | Low-trust reports | ingest ref-check, near-duplicate check, evidence-strength rule, memory |
| Flat scores | Nothing rankable | Rank 1–3 per domain + ≥3 distinct values per dimension |
| SD card corruption | Lost history | Data on USB SSD, nightly backups, backups before every migration |
| LLM cost creep | Weekly bill | ~8k-token prompt, one agent run/week, docs generated on demand |

Open questions:

- [ ] 180-day snapshot rollup — implement, or keep full history (disk ≈100–300 MB/yr)?
- [ ] Publish repo to GitHub (public vs private)? Current repo is local-only, no remote.
- [ ] Remote access — bind to Tailscale and add auth token?
- [ ] Should the weekly report also deliver a Telegram digest, or stay dashboard-only?
- [ ] Steam `tag_items` values are 0/1 (presence in top pool) — worth a real per-tag game
      count later (would need a different source path; current is a deliberate non-goal)?

## 10. Sources / further reading

- `trend-scout-design.md` — the original design spec (CJ-authored, evolves per version)
- `schema/db.sql` + `schema/migrations/` — schema and version history
- `README.md` — fresh-machine Quickstart and LLM-feature enablement
- Skills (Hermes coding profile): `trend-scout` (weekly run), `trend-scout-dev`
  (pipeline/dashboard maintenance + gotchas), `idea-spec` (spec generation),
  `market-signal-collectors` (collector rules + verified endpoint facts)
- Live state: dashboard at `http://<pi>:8080/` (LAN), DB `data/trends.db`
