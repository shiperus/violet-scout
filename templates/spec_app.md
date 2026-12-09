# {TITLE} — Technical Design

> **Brief for the coding agent**
>
> - This is the technical design for `{TITLE}` ({DOMAIN}). Build it phase by phase
>   (see "Milestones"); implement one phase, verify it passes its exit criterion,
>   then stop for review before the next.
> - Target: Android (Kotlin, Jetpack Compose). Keep dependencies light.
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

## Screens and UX

```mermaid
flowchart LR
    S[Home] --> D[Detail]
    D --> E[Edit]
    E -->|Save| D
```

## Tech choices

_Replace with: Compose, Hilt, libraries, min SDK, targetSdk, and why._

## Milestones

_Replace with phased milestones (MVP -> beta -> release), each with an exit
criterion._

## Testing

_Replace with: unit tests, Compose UI tests, manual checklist._

## Risks and open questions

_Replace with a table of risks + mitigations and an open-questions checklist._

## Sources

_Replace with the URLs from research._