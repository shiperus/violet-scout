# {TITLE} — Technical Design

> **Brief for the coding agent**
>
> - This is the technical design for `{TITLE}` ({DOMAIN}). Build it phase by phase
>   (see "Milestones"); implement one phase, verify it passes its exit criterion,
>   then stop for review before the next.
> - Stack: `{STACK}`. Target platforms and export settings are decided per
>   idea — see "Tech choices".
> - Treat this document as the contract. If you need to change an architectural
>   decision, say so explicitly in your summary and get approval first.
> - If an item under "Risks and open questions" blocks you, stop and ask rather
>   than guessing.
> - Never commit secrets. Put any credential in `.env` and document it in
>   `.env.example`.

## Concept and scope

_Replace with: the core loop, session length, MVP in/out scope, and non-goals._

## Market context

_Replace with trend evidence from Violet Scout and competitor takeaways. Cite
research URLs here and list them in Sources._

## Architecture

_Diagram below is illustrative (Godot's Autoload pattern) — redraw it to match
the engine actually chosen._

```mermaid
flowchart TD
    subgraph scene["Game scene"]
        A[Player input] --> B[Game state]
        B --> C[UI HUD]
    end
    D[Autoload: SaveService] --> E[(Save file)]
    D --> F[Autoload: Audio]
    B --> D
```

## Data

```mermaid
erDiagram
    GAME ||--|{ SAVE : has
    SAVE ||--|{ LEVEL_PROGRESS : contains
```

## Deep dive

_Replace with ONE deep dive into the single trickiest logic of this design —
name it (e.g. "daily pack selection", "save during suspend", "date-seeded
pick") and include a Mermaid `sequenceDiagram` or `flowchart` that covers the
edge cases an agent would most likely get wrong (timezone/day boundary, pool
exhaustion, caps, clock changes). Prose alone is not enough — draw the flow._

## Screens and UX

```mermaid
flowchart LR
    T[Title] --> PL[Play]
    PL --> HUD[In-game HUD]
    HUD --> P[Pause]
    P --> PL
```

## Tech choices

_Replace with: engine/version specifics, language details, key
plugins/addons, target platforms, export settings, and why._

## Non-functional targets

_Replace with a table of MEASURABLE targets an agent can check itself against,
e.g. Area | Target — cold start (<2s on the Pi), APK size (<40MB), frame rate
(60fps in the quiz screen), peak memory, battery/network, min SDK/devices. If a
number can't be known yet, give the reasoning and a placeholder requirement —
never omit the row._

## Alternatives considered

_Replace with a table of rejected options (3+ rows): Option | Why rejected —
include the other engines from context.stack_options you didn't pick, JSON vs
SQLite for content, ads vs no ads at launch. This stops an agent "improving"
a decided choice on its own later._

## Milestones

_Replace with phased milestones (prototype -> vertical slice -> release), each
with an exit criterion._

## Testing

_Replace with: unit tests appropriate to the chosen engine (e.g. GdUnit for
Godot, Unity Test Framework, Unreal Automation Spec), playtest checklist._

## Failure behavior

_Replace with a small table in one place: Error | Detection | Fallback
behavior — e.g. corrupt save file, ad fails to load, invalid/missing pack,
date rollover mid-session, connection lost. Every realistic failure and what
the app does; nothing is left to agent improvisation._

## Risks and open questions

_Replace with a table of risks + mitigations and an open-questions checklist._

## Sources

_Replace with the URLs from research._