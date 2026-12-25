---
name: idea-spec
description: Generate a technical design document for a Violet Scout idea that was
  moved to Building. Use when asked to run the idea-spec skill for a doc_job.
---
# Idea spec generation

The request tells you which `doc_job` to build (the number in "for doc_job N").
Use that as `<job_id>` below.

Set the repo root (edit this one default, or set TS_REPO_ROOT, if your clone
lives elsewhere):
ROOT="${TS_REPO_ROOT:-$HOME/trend-scout}"

1. Run `python3 "$ROOT/bin/spec_context.py" <job_id>` and read
   `/tmp/spec/<job_id>/context.json`.
2. Research with web search (at most 8 searches):
   - 3-5 closest existing products: what they do well, what users complain about.
   - Libraries, engine features or Android APIs the idea depends on, and their limits.
   - Store or platform rules that affect scope (e.g. Play policies for photo or
     finance apps). Keep every URL you rely on.
3. Decisions pass: write `/tmp/spec/<job_id>/decisions.json` matching
   `"$ROOT/schema/decisions.schema.json"`. Decide stack details,
   MVP scope (in and out), architecture style, data storage, and the 3-5 biggest
   risks. Follow `operator_notes` over your own preferences. Pick the stack
   that best fits this idea from `context.stack_options`; justify the choice
   against the other options in decisions.json's `stack` object and in the
   doc's Alternatives considered section.
4. Write pass: fill the template `"$ROOT/templates/spec_<domain>.md"`
   into `/tmp/spec/<job_id>/DESIGN.md`, replacing the `{TITLE}`/`{DOMAIN}`/
   `{STACK}` placeholders and every `_Replace with..._` line with real content. Rules:
   - Every decision in decisions.json must appear in the doc; never contradict it.
   - Architecture and Data each need at least one Mermaid diagram (keep them
     `flowchart TD`/`erDiagram`, under 30 content lines, balanced brackets).
   - Every required `##` section needs >= 40 words or a Mermaid diagram
     (spec_ingest enforces it). That includes the four quality sections —
     fill them with real content, never leave the template placeholder:
   - `## Non-functional targets`: a table of MEASURABLE targets an agent can
     check itself against (cold start, APK size, frame rate, peak memory,
     battery/network, min SDK/devices). If a number can't be known yet, give
     the reasoning and a placeholder requirement; never omit the row.
   - `## Alternatives considered`: at least 3 concrete rejected options with
     reasons (engine, storage, ads/ads-free, …) so an agent can't silently
     "improve" a decided choice later.
   - `## Deep dive`: pick the ONE trickiest logic, name it in the section
     body, and include a Mermaid `sequenceDiagram` or `flowchart` covering the
     edge cases most likely to be gotten wrong (timezone/day boundary, pool
     exhaustion, caps, clock changes). Prose alone does not satisfy this.
   - `## Failure behavior`: a small Error | Detection | Fallback table (corrupt
     save, ad fails to load, invalid pack, missing network, date rollover …),
     one place that says what the app does when things break.
   - Mark anything you're unsure of as an open question instead of guessing.
   - Cite research URLs in the Sources section.

   Then write a **standalone pretty HTML version** of the same doc to
   `/tmp/spec/<job_id>/DESIGN.html`. Make it a complete, self-contained page
   (inline CSS, no external framework) with the same content: a hero header
   with the idea title and a brief, a sticky table of contents, styled
   sections (concept, market, architecture, data, screens, tech, milestones,
   testing, risks, sources), Mermaid diagrams rendered client-side (from a CDN,
   with an "Enlarge" overlay/zoom), a light/dark color scheme via
   `prefers-color-scheme`, and mobile-friendly layout. It must read well on a
   desktop browser and a phone.
5. Run `python3 "$ROOT/bin/spec_ingest.py" <job_id>`.
   If it fails, read the error, fix the files once, and run it again.
   If it fails a second time, run
   `python3 "$ROOT/bin/spec_ingest.py" <job_id> --mark-failed`
   and stop; the error is already logged.
6. Reply with `spec <job_id>: done` (or `spec <job_id>: failed`). No Telegram
   message; the dashboard Spec tab and Run health show the result.

The same section shape (brief / concept+scope / market context / architecture /
data / screens+UX / tech choices / milestones / testing / risks+open questions /
sources) generalizes to a **tool-level technical design doc** for the pipeline
itself — used for Violet Scout (`DESIGN.md` in the repo root, "the technical doc
for Violet Scout"): each section then describes the tool, not
an idea, and Market-context becomes the signal-source table.