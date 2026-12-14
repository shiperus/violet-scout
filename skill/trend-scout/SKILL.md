---
name: trend-scout
description: Weekly market trend research for game and app ideas. Use when asked
  for a trend report, market research, or new game or app ideas.
---
# Violet Scout weekly run

You are producing the weekly Violet Scout report. The market data has already
been collected by scripts; your job is to interpret it, generate grounded
ideas, and validate/insert them.

Set the repo root (edit this one default, or set TS_REPO_ROOT, if your clone
lives elsewhere):
ROOT="${TS_REPO_ROOT:-/home/shiperus/trend-scout}"

1. Run: `python3 "$ROOT/bin/trends.py" --days 7 --out /tmp/trends.json`.
   If it exits non-zero, send "Violet Scout: trends.py failed" plus stderr and stop.
2. Read /tmp/trends.json. It has: `window`, `rising_items`, `rising_categories`,
   `new_entrants`, `complaint_clusters`, and `memory` (your past ideas + liked/rejected).
3. For the top 5 `rising_categories`, use web search to find WHY each is rising
   (a streamer, a platform change, a release, a news event). Keep 1-3 URLs each.
4. Generate exactly 3 game ideas and 3 app ideas (6 total — quality over
   volume; only include ideas the data genuinely supports). Rules:
   - Each idea cites at least 2 `ref` values from trends.json in `evidence`.
   - At least 1 of those refs must be from `rising_categories`, `new_categories`
     or `complaint_clusters`. Chart entries alone (rising_items/new_entrants)
     are not evidence of demand or a gap.
   - Ground each idea in a concrete product too: whenever a suitable item ref
     exists (`steam:<appid>` or `gplay:<package>` from `rising_items` /
     `new_entrants` — e.g. the chart leader a complaint cluster points at, or a
     rising game in that tag), cite it alongside the category/cluster ref. An
     evidence array made only of category refs reads as ungrounded. If no
     suitable item exists this week, category refs alone are acceptable —
     never invent an item ref.
   - Do not repeat or lightly reword anything in `memory.recent_idea_titles`.
   - Lean toward themes in `memory.liked` and away from `memory.rejected`.
   - Feasible for one developer: Godot/C# for games, Kotlin/Android for apps.
5. Rank and score the ideas against each other, not in isolation:
   - Give each idea a `rank` from 1 (best) to 3 within its domain; no ties.
   - Score demand, gap and feasibility 1-5. Within each domain, each dimension
     must use at least 3 different values. Use the full range: a 5 is rare, a 1
     is allowed.
   - Give a one-line reason per score in `score_reasons`, citing the signal.
   - Estimate `mvp_weeks` (1-26). Scores are integers.
6. Write the result to /tmp/report.json, matching
   "$ROOT/schema/report.schema.json" (exactly 6 ideas, 3 per
   domain; every `evidence` array has >= 2 refs).
7. Run: `python3 "$ROOT/bin/ingest.py" /tmp/report.json`.
   If it fails, read the error, fix report.json once, and run it again.
   If it fails twice, send "Violet Scout: ingest failed" with the error and stop.
8. Reply with the digest text printed by ingest.py, unchanged. (The cron's
   delivery setting decides where it goes — currently saved locally; the full
   report is always on the dashboard at /reports.)