"""Offline tests for the optional Reddit collector (skips without creds)."""
import pytest

from collectors.base import SkipCollector
from collectors.reddit import RedditCollector


def test_reddit_skips_without_credentials(monkeypatch):
    monkeypatch.delenv("REDDIT_CLIENT_ID", raising=False)
    monkeypatch.delenv("REDDIT_CLIENT_SECRET", raising=False)
    with pytest.raises(SkipCollector):
        RedditCollector().collect()


def test_reddit_skips_even_with_credentials(monkeypatch):
    # Reddit API apps are no longer self-service; the collector isn't implemented.
    monkeypatch.setenv("REDDIT_CLIENT_ID", "x")
    monkeypatch.setenv("REDDIT_CLIENT_SECRET", "y")
    with pytest.raises(SkipCollector):
        RedditCollector().collect()