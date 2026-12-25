"""Collectors package. Modules in this directory each implement one source
(steam, gplay). Reddit was removed (no longer viable — API apps aren't
self-service and the collector only ever skipped); HN was removed (net-new
"what builders want" signal never surfaced past GPlay complaints). Phase 2+
adds appstore/itch/igdb/twitch/producthunt."""
from collectors.base import (
    BudgetExceeded,
    BudgetGuard,
    CollectResult,
    Collector,
    Complaint,
    SkipCollector,
    Snapshot,
    make_session,
    owners_midpoint,
)

__all__ = [
    "BudgetExceeded",
    "BudgetGuard",
    "CollectResult",
    "Collector",
    "Complaint",
    "SkipCollector",
    "Snapshot",
    "make_session",
    "owners_midpoint",
]