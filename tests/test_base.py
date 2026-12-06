"""Unit tests for the collector framework (budget guard, helpers)."""
import requests
import responses

from collectors import base
from collectors.base import BudgetExceeded, BudgetGuard


def test_owners_midpoint():
    assert base.owners_midpoint("200,000,000 .. 500,000,000") == 350_000_000
    assert base.owners_midpoint("10,000,000 .. 20,000,000") == 15_000_000
    assert base.owners_midpoint(None) is None
    assert base.owners_midpoint("not an interval") is None


@responses.activate
def test_budget_guard_counts_enforces_and_restores():
    responses.add(responses.GET, "https://example.test/a", json={"ok": 1})
    responses.add(responses.GET, "https://example.test/b", json={"ok": 1})

    with BudgetGuard(budget=1) as guard:
        requests.get("https://example.test/a")
        assert guard.count == 1
        # The second request must trip the budget.
        try:
            requests.get("https://example.test/b")
            raise AssertionError("BudgetGuard should have raised BudgetExceeded")
        except BudgetExceeded:
            pass
        assert guard.exceeded is True
        assert guard.count == 1

    # After the guard exits, Session.request is restored: a normal request
    # outside any guard no longer raises BudgetExceeded.
    responses.add(responses.GET, "https://example.test/c", json={"ok": 1})
    requests.get("https://example.test/c")


@responses.activate
def test_budget_guard_unlimited_by_default():
    responses.add(responses.GET, "https://example.test/x", json={"ok": 1})
    with BudgetGuard() as guard:
        for _ in range(10):
            requests.get("https://example.test/x")
        assert guard.count == 10
        assert guard.exceeded is False