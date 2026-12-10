"""Configuration for Violet Scout collectors.

All secrets and tunables come from the environment / a .env file at the repo
root (never committed). Bare-metal defaults keep the collector runnable without
a .env for development.
"""
from __future__ import annotations

import os
from pathlib import Path

import yaml
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent
load_dotenv(REPO_ROOT / ".env")


def env_path(name: str, default: str) -> Path:
    return Path(os.environ.get(name, default)).expanduser()


def _load_yaml() -> dict:
    p = REPO_ROOT / "config.yaml"
    if not p.exists():
        return {}
    try:
        return yaml.safe_load(p.read_text()) or {}
    except Exception:
        return {}


YAML_CONFIG = _load_yaml()
STEAM_PINNED_TAGS = sorted({t.lower() for t in (YAML_CONFIG.get("steam", {}).get("pinned_tags") or [])})
STEAM_TTL_DAYS = int(YAML_CONFIG.get("steam", {}).get("discovered_ttl_days", 28))


###############################################################################
# Paths
###############################################################################
DB_PATH = env_path("TS_DB_PATH", str(REPO_ROOT / "data" / "trends.db"))
SCHEMA_PATH = Path(os.environ.get("TS_SCHEMA_PATH", str(REPO_ROOT / "schema" / "db.sql"))).expanduser()

# Public base URL used in the Telegram digest's report link (Phase 3 dashboard).
TS_PUBLIC_URL = os.environ.get("TS_PUBLIC_URL", "http://127.0.0.1:8080")

# v3 spec generation: scratch dir for the LLM passes, and where stored specs go.
SPEC_TMP = Path(os.environ.get("TS_SPEC_TMP", "/tmp/spec"))
SPECS_DIR = Path(os.environ.get("TS_SPECS_DIR", str(REPO_ROOT / "data" / "specs")))

# v6 portfolio export: where bin/export_portfolio.py writes portfolio.json and
# the copied spec HTML files. A self-contained folder you can upload anywhere.
PORTFOLIO_OUT = env_path("TS_PORTFOLIO_OUT", str(REPO_ROOT / "data" / "export"))

###############################################################################
# Per-source request budget (anti-hammer guard, per run)
###############################################################################
BUDGET_STEAM = int(os.environ.get("TS_BUDGET_STEAM", "60"))
# Higher default because "all categories" ≈ 48 chart searches + per-category
# app/review enrichment (≈3 requests/category ≈ 144 total, so 160 gives the
# run headroom to finish 'ok' instead of 'partial'). ~27 req/hour cumulative.
BUDGET_GPLAY = int(os.environ.get("TS_BUDGET_GPLAY", "160"))
BUDGET_HN = int(os.environ.get("TS_BUDGET_HN", "30"))

# How many top sellers to call SteamSpy appdetails for, to discover their tags.
STEAM_TAG_TOP = int(os.environ.get("TS_STEAM_TAG_TOP", "15"))

# Comma-separated list of Google Play categories to chart-search. Empty means
# "all" (the built-in taxonomy below).
GPLAY_CATEGORIES = [c.strip() for c in os.environ.get("TS_GPLAY_CATEGORIES", "").split(",") if c.strip()]
# How many results per category search → chart snapshots.
GPLAY_TOP_N = int(os.environ.get("TS_GPLAY_TOP_N", "10"))
# How many low-star reviews to capture per enriched app.
GPLAY_REVIEW_COUNT = int(os.environ.get("TS_GPLAY_REVIEW_COUNT", "20"))
# HN Algolia: hits per fetch (ask_hn and show_hn each).
HN_HITS = int(os.environ.get("TS_HN_HITS", "30"))


def gplay_category_list() -> list[str]:
    """The category set to chart-search. Override via TS_GPLAY_CATEGORIES."""
    if GPLAY_CATEGORIES:
        return GPLAY_CATEGORIES
    # The full Android channel / category taxonomy (apps + game genres).
    return _ALL_GPLAY_CATEGORIES


_ALL_GPLAY_CATEGORIES = [
    # Apps
    "Art & Design", "Auto & Vehicles", "Beauty", "Books & Reference",
    "Business", "Comics", "Communication", "Dating", "Education",
    "Entertainment", "Finance", "Food & Drink", "Health & Fitness",
    "House & Home", "Libraries & Demo", "Lifestyle", "Maps & Navigation",
    "Medical", "Music & Audio", "News & Magazines", "Parenting",
    "Personalization", "Photography", "Productivity", "Shopping", "Social",
    "Sports", "Tools", "Travel & Local", "Video Players & Editors", "Weather",
    # Game genres
    "Action", "Adventure", "Arcade", "Board", "Card", "Casino", "Casual",
    "Educational", "Music", "Puzzle", "Racing", "Role Playing", "Simulation",
    "Sports", "Strategy", "Trivia", "Word",
]