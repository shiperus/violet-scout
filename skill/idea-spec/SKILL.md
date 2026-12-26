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

   **HTML nesting must be well-formed.** Each body section must be a SIBLING
   `<section>` under `<main>` — one `<section>…</section>` fully closed before
   the next one opens, exactly as:
   ```
   <main>
     <section id="concept">…</section>
     <section id="market">…</section>
     <section id="architecture">…</section>
   </main>
   ```
   Never emit all opening `<section>` tags grouped together with the closing
   `</section>` tags bunched at the end of the body — that nests every section
   inside the previous one (DOM depth grows 2→3→4…), which the dashboard serves
   verbatim. If you build the sections by looping in a template or script,
   open AND close each `<section>` within the same iteration. After writing
   DESIGN.html, sanity-check balanced open/close pairs per section and that
   each `<section>` is a direct child of `<main>` before ingesting.
5. Run `python3 "$ROOT/bin/spec_ingest.py" <job_id>`.
   If it fails, read the error, fix the files once, and run it again.
   If it fails a second time, run
   `python3 "$ROOT/bin/spec_ingest.py" <job_id> --mark-failed`
   and stop; the error is already logged.
6. Reply with `spec <job_id>: done` (or `spec <job_id>: failed`). No Telegram
   message; the dashboard Spec tab and Run health show the result.

## Pitfalls (learned the hard way)

- **Use the repo venv**: `python3 bin/spec_context.py` / `spec_ingest.py` fail
  with `ModuleNotFoundError: dotenv` under system python. Always
  `$ROOT/.venv/bin/python`.
- **Search engines are captcha-walled from the Pi** (DDG blocked, Bing serves
  poisoned results, Google/Mojeek show captchas). Do research against primary
  sources with curl instead — they count as searches and are more citable:
  - Steam: `store.steampowered.com/search/results/?term=..&json=1`,
    `/api/appdetails?appids=..` (prices/tags/review counts; on-sale prices are
    discounted, note base price separately).
  - The `appreviews` JSON API 302-redirects to the homepage without a session —
    use `steamcommunity.com/app/<appid>/reviews/?filterLanguage=english&reviewType=negative`
    (plain HTML) for review sentiment/complaint themes.
  - docs.godotengine.org and partner.steamgames.com are curl-friendly.
- **spec_ingest's mermaid lint is a literal char-count check**: every
  `{`/`[`/`"`/`'` must be balanced inside the block body. erDiagram crow's-feet
  like `||--o{` trip it — use brace-free `||--||` notation. Quote mermaid node
  labels containing commas/parens (`A["ratio = x / max(demand, 1)"]`), or
  mermaid.js itself fails to parse and the HTML diagram silently shows an error.
- **Verify DESIGN.html in a browser before ingest**: file:// URL, check all
  `.mermaid svg` render and the Enlarge overlay opens.
- **Nested sections**: LLMs generating DESIGN.html tend to emit all `<section>`
  opens up front and bunch the `</section>` closes at the end, nesting every
  section inside the previous one (DOM depth 2→3→4…, not siblings). The
  dashboard serves the stored html verbatim so the mis-nesting shows up live.
  Enforce one `<section>…</section>` open+close per iteration, as siblings of
  `<main>`, and grep the output for balanced open/close before ingest.
- **`/spec/doc` serves the STORED LLM HTML verbatim, if present.** In
  `dashboard/app.py` the route returns `ver["html"]` whenever it's non-empty
  (`if ver.get("html"): return HTMLResponse(ver["html"])`) and only falls back
  to `render_spec_doc(markdown)` when no html is stored. So any visual/DOM bug
  you see on that page is a defect in the stored generated HTML — NOT the
  source markdown and NOT the dashboard template.
- **"Section looks like a child of the section before it" = mis-nested
  `<section>` in the stored generated HTML.** Symptom on `/spec/doc`: each
  section appears nested inside the previous one (DOM depth climbs 2→3→4…→15
  instead of staying flat siblings). Root cause: the agent's `DESIGN.html` put
  all 14 `<section>` opening tags first and bunched all 14 `</section>` closes
  at the end of the body, so every section is a structural child of the prior
  one. It still *looks* fine (block elements + card borders) — check structure,
  not appearance. Diagnose by counting open/close order:
  `re.findall(r'</?section[^>]*>', html)` → 14 OPENS then 14 CLOSES = nested.
  The server-side fallback `render_spec_doc(markdown)` (→ `spec_document.html`)
  emits correct sibling `<section>`s. To fix a stored spec, regenerate that
  version's `html` from its markdown via `render_spec_doc`, or enforce in the
  agent's DESIGN.html writing that each `<section>` open is immediately matched
  by its close before the next section begins.

The same section shape (brief / concept+scope / market context / architecture /
data / screens+UX / tech choices / milestones / testing / risks+open questions /
sources) generalizes to a **tool-level technical design doc** for the pipeline
itself — used for Violet Scout (`DESIGN.md` in the repo root, "the technical doc
for Violet Scout"): each section then describes the tool, not
an idea, and Market-context becomes the signal-source table.