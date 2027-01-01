---
name: idea-concept
description: Write a one-page concept document for a Violet Scout idea that was
  moved to Building, so the operator can decide whether to prototype, park or
  drop it. Use when asked to run the idea-concept skill for a doc_job.
---
# Idea concept generation

The request tells you which `doc_job` to build (the number in "for doc_job N").
Use that as `<job_id>` below.

**The goal is a decision, not a plan.** The operator reads this in five minutes
and chooses: prototype, park or drop. The idea is untested, so do not design the
product. No architecture, data model, milestones, library choices or feature
lists. A separate skill (`idea-spec`) writes the technical design later, after a
prototype has passed.

Set the repo root (edit this one default, or set TS_REPO_ROOT, if your clone
lives elsewhere):
ROOT="${TS_REPO_ROOT:-$HOME/trend-scout}"
PY="$ROOT/.venv/bin/python"   # system python lacks the dependencies

1. **Context.** Run `"$PY" "$ROOT/bin/spec_context.py" <job_id>` and read
   `/tmp/spec/<job_id>/context.json`. `operator_notes` outrank your own
   preferences. If `previous_spec` is set, this is a rewrite: keep what the notes
   did not question and change what they did.

2. **Research** (at most 6 lookups). Find out:
   - The 2-4 closest existing products, and what their users complain about.
   - Whether something already does exactly this. Look for it honestly. Finding
     it is a good result, because it saves the operator weeks.
   - Any store or platform rule that could block the idea.
   Keep the URL of every fact you use.

3. **Draft** from `"$ROOT/templates/concept.md"` into
   `/tmp/spec/<job_id>/CONCEPT.md`. Replace `{TITLE}` and every
   `_Replace with..._` line. Keep the headings and their order exactly, so ideas
   can be compared side by side.

4. **Attack the draft**, then fix it. Read it twice:
   - *As the player or user:* would I open this a second time? When would I get
     bored, or go back to what I use now?
   - *As a tester:* how do I break or exploit the rules? What happens if I do
     nothing? Does the very first session work with only what I start with?
   If the core loop depends on numbers (prices, rewards, difficulty, limits),
   write a short throwaway Python script that simulates it, including a player who
   tries to exploit it. Report what you saw, and label invented inputs as invented.
   Put what you find in "Assumption that could kill it" or "Reasons not to build".
   Do not add a review section.

5. **Write `/tmp/spec/<job_id>/concept.json`**, matching
   `"$ROOT/schema/concept.schema.json"`. It must say the same thing as the
   document.

6. **Store it.** Run `"$PY" "$ROOT/bin/spec_ingest.py" <job_id>`.
   If it fails, read the error, fix the files once, and run it again. If it fails
   a second time, run
   `"$PY" "$ROOT/bin/spec_ingest.py" <job_id> --mark-failed` and stop.

7. Reply with `concept <job_id>: done` (or `concept <job_id>: failed`). No
   Telegram message. Do not write an HTML version; the dashboard renders the
   Markdown.

## What each section must do

- **Pitch:** two sentences. Name the closest product and the real difference. If
  the difference is only "but better" or "but simpler", say that in "Reasons not
  to build".
- **Who it is for:** one specific person and moment, not "casual players" or
  "busy professionals".
- **Core loop:** what they do minute to minute, then why they come back tomorrow.
  For an app, that is the job they open it for and how often that job comes up.
- **Evidence:** a table with one claim per row. `Evidence` means a source says it:
  give the URL or the Violet Scout ref. `Guess` means you believe it: say what
  would prove it. Anything about what people *will* like, buy or return to is a
  Guess. A rising category shows interest in the category, not in this idea.
- **Assumption that could kill it:** exactly one. Choose the one that makes the
  rest pointless if it is wrong, not the easiest one to test. For a game it is
  usually "this is fun after the first session". For an app it is usually "people
  will switch from what they use now".
- **Prototype:** 1-5 days, ugly on purpose, and it tests that assumption and
  nothing else. Prefer something without the final engine: a web page, a
  spreadsheet, paper. Say what to leave out. The pass mark describes behavior and
  has a number, such as "2 of 3 people reopen it without being asked". "People
  say they like it" is not a pass mark.
- **Technical risk:** the one thing that may not work at all. If it could end the
  idea, give a separate quick check for it.
- **Reasons not to build:** at least 3, strongest first. Argue the case properly.
  Include what the operator would give up by spending the time here. If you cannot
  find a strong reason, look again at existing products before you decide there
  is none.
- **Verdict:** Prototype, Park or Drop, and why. Drop is a useful answer. Do not
  say Prototype to be encouraging.

## Writing rules

- At most 900 words, not counting Sources. Aim for 600. The ingest script
  rejects longer documents.
- Plain words and short sentences. Specifics, not adjectives: cut "engaging",
  "unique", "seamless", "rich".
- Never invent a number, quote, review or product. If you could not find
  something, write that you could not find it.
- Do not repeat the same point in two sections.

## What the ingest script checks

All 10 headings in order, no placeholder text left, 900 words at most, every
Evidence row labeled `Evidence` or `Guess` with a source for each `Evidence`, at
least 3 reasons not to build, and a pass mark with a number.

## Research from the Pi

Search engines are captcha-walled from the Pi (DuckDuckGo blocked, Bing serves
poisoned results, Google and Mojeek show captchas). Use curl on primary sources:

- Steam: `store.steampowered.com/search/results/?term=..&json=1` and
  `/api/appdetails?appids=..`. Prices may be on sale; note the base price.
- Steam reviews: `steamcommunity.com/app/<appid>/reviews/?filterLanguage=english&reviewType=negative`
  (plain HTML). The `appreviews` JSON API redirects without a session.
- Google Play: the app's store page for installs, rating and recent reviews.