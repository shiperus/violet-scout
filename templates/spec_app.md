# {TITLE} — Technical Design

> **Brief for the coding agent**
>
> - This is the technical design for `{TITLE}` ({DOMAIN}). Build it phase by phase
>   (see "Milestones"); implement one phase, verify it passes its exit criterion,
>   then stop for review before the next.
> - Stack: `{STACK}`. Target platforms decided per idea — see "Tech choices".
>   Keep dependencies light.
> - Treat this document as the contract. If you need to change an architectural
>   decision, say so explicitly in your summary and get approval first.
> - If an item under "Risks and open questions" blocks you, stop and ask rather
>   than guessing.
> - Never commit secrets. Put any credential in `.env` and document it in
>   `.env.example`.

## Concept and scope

_Replace with: the core user flow, MVP in/out scope, and non-goals._

## Market context

_Replace with trend evidence from Violet Scout and competitor takeaways. Cite
research URLs here and list them in Sources._

## Architecture

_Diagram below is illustrative (Android/Compose shape) — redraw it to match
the stack actually chosen._

```mermaid
flowchart TD
    UI[Compose UI] --> VM[ViewModel]
    VM --> R[Repository]
    R --> ROOM[(Room DB)]
    R --> PREFS[(DataStore)]
```

## Data

```mermaid
erDiagram
    USER ||--o{ ITEM : owns
    ITEM ||--o{ SETTING : has
```

## Deep dive

_Replace with ONE deep dive into the single trickiest logic of this design —
name it (e.g. "offline sync", "date-seeded daily pick", "reconnect backoff")
and include a Mermaid `sequenceDiagram` or `flowchart` that covers the edge
cases an agent would most likely get wrong (timezone/day boundary, pool
exhaustion, caps, clock changes). Prose alone is not enough — draw the flow._

## Screens and UX

```mermaid
flowchart LR
    S[Home] --> D[Detail]
    D --> E[Edit]
    E -->|Save| D
```

## Tech choices

_Replace with: framework/libraries, target platforms (e.g. min/targetSdk for
Android, deployment targets for KMP/Flutter), and why._

## Non-functional targets

_Replace with a table of MEASURABLE targets an agent can check itself against,
e.g. Area | Target — cold start (<2s), APK size (<40MB), frame rate (60fps in
the main flow), peak memory, battery/network, min SDK/devices. If a number
can't be known yet, give the reasoning and a placeholder requirement — never
omit the row._

## Alternatives considered

_Replace with a table of rejected options (3+ rows): Option | Why rejected —
include the other stacks from context.stack_options you didn't pick, Room vs
SQLDelight, prebuilt CI vs scripted release. This stops an agent "improving"
a decided choice on its own later._

## Milestones

_Replace with phased milestones (MVP -> beta -> release), each with an exit
criterion._

## Testing

_Replace with: unit tests, UI tests appropriate to the chosen stack (e.g.
Compose UI tests, Flutter widget tests), manual checklist._

## Failure behavior

_Replace with a small table in one place: Error | Detection | Fallback
behavior — e.g. corrupt database, API key invalid, missing network,
date rollover mid-session. Every realistic failure and what the app does;
nothing is left to agent improvisation._

## Risks and open questions

_Replace with a table of risks + mitigations and an open-questions checklist._

## Sources

_Replace with the URLs from research._