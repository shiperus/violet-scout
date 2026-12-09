# {TITLE} — Technical Design

> **Brief for the coding agent**
>
> - This is the technical design for `{TITLE}` ({DOMAIN}). Build it phase by phase
>   (see "Milestones"); implement one phase, verify it passes its exit criterion,
>   then stop for review before the next.
> - Target: Raspberry Pi–compatible desktop (Linux) and Android. Godot 4 + C#.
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

## Screens and UX

```mermaid
flowchart LR
    T[Title] --> PL[Play]
    PL --> HUD[In-game HUD]
    HUD --> P[Pause]
    P --> PL
```

## Tech choices

_Replace with: Godot version, C# specifics, addons, export targets, and why._

## Milestones

_Replace with phased milestones (prototype -> vertical slice -> release), each
with an exit criterion._

## Testing

_Replace with: GdUnit / C# unit tests, playtest checklist._

## Risks and open questions

_Replace with a table of risks + mitigations and an open-questions checklist._

## Sources

_Replace with the URLs from research._