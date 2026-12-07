"""Collector framework: the shared HTTP/rate-limit machinery and the
Collector interface every source implements.

Design rules applied here (see design doc "Rules for every collector"):
  * one requests.Session with a descriptive User-Agent
  * 15 s timeout
  * 3 retries with exponential backoff on 429 and 5xx
  * a per-source request budget per run, enforced by BudgetGuard even for
    third-party library-internal HTTP (it patches requests.Session.request)
"""
from __future__ import annotations

import dataclasses
import time
import urllib.request

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

USER_AGENT = "trend-scout/0.1 (+https://github.com/shiperus/trend-scout)"

RETRY_STATUS = frozenset({429, 500, 502, 503, 504})
DEFAULT_TIMEOUT = 15.0


@dataclasses.dataclass
class Snapshot:
    source: str           # 'steam', 'gplay'
    item_id: str          # stable id from the source (appid, package name)
    name: str
    domain: str           # 'game' | 'app'
    category: str | None  # tag, genre or Play category
    metric: str           # 'rank', 'ccu', 'review_count', 'installs', 'score'...
    value: float
    url: str | None = None
    captured_at: int | None = None

    def __post_init__(self) -> None:
        if self.captured_at is None:
            self.captured_at = int(time.time())


@dataclasses.dataclass
class Complaint:
    source: str
    item_id: str
    text: str
    rating: int | None = None
    captured_at: int | None = None

    def __post_init__(self) -> None:
        if self.captured_at is None:
            self.captured_at = int(time.time())


@dataclasses.dataclass
class CollectResult:
    """What one collector run produced, plus its health for run_log."""
    source: str
    snapshots: list[Snapshot]
    complaints: list[Complaint] = dataclasses.field(default_factory=list)
    status: str = "ok"            # 'ok' | 'partial' | 'failed'
    error: str | None = None
    rows_written: int = 0         # filled in by collect_all after insert


class BudgetExceeded(RuntimeError):
    """Raised by BudgetGuard when the per-source request cap is hit."""


class SkipCollector(Exception):
    """Raised when a collector can't run by design — e.g. missing credentials.

    collect_all(). catches this and logs a run_log row with status 'skipped'
    (never 'failed'); the run does not alert."""


class BudgetGuard:
    """Enforces a per-source request budget per run.

    Patches the HTTP transport seams our collectors actually use, so the budget
    counts every *logical* request and the design's timeout/User-Agent rules
    hold even for third-party-library-internal calls:

      * requests.Session.request            (our own sessions, steam collector)
      * google_play_scraper.utils.request.urlopen
        (google-play-scraper binds urlopen/get by value, but its get()/post()
         resolve the module-global urlopen at call time — the one reliable seam)

    Any import mismatch here is caught and only matters when the source
    actually uses that transport; each original gets restored on exit.
    """

    def __init__(self, budget: int | None = None, timeout: float = DEFAULT_TIMEOUT,
                 user_agent: str = USER_AGENT):
        self.budget = budget
        self.timeout = timeout
        self.user_agent = user_agent
        self.count = 0
        self.exceeded = False
        self._orig_requests = None
        self._orig_gp_urlopen = None

    def __enter__(self) -> "BudgetGuard":
        self._orig_requests = requests.sessions.Session.request

        def patched_requests(session, method, url, **kwargs):
            self._enforce()
            kwargs.setdefault("timeout", self.timeout)
            headers = dict(kwargs.get("headers") or {})
            headers.setdefault("User-Agent", self.user_agent)
            kwargs["headers"] = headers
            assert self._orig_requests is not None
            return self._orig_requests(session, method, url, **kwargs)

        requests.sessions.Session.request = patched_requests  # type: ignore[method-assign]

        # google-play-scraper seam. Import lazily: Steam-only runs need not have it.
        try:
            from google_play_scraper.utils import request as _gp
        except Exception:
            _gp = None
        if _gp is not None and hasattr(_gp, "urlopen"):
            self._orig_gp_urlopen = _gp.urlopen

            def patched_gp_urlopen(obj, *args, **kwargs):
                self._enforce()
                kwargs.setdefault("timeout", self.timeout)
                if isinstance(obj, urllib.request.Request):
                    obj.add_unredirected_header("User-Agent", self.user_agent)
                else:  # plain url string (google-play-scraper get())
                    obj = urllib.request.Request(
                        str(obj), headers={"User-Agent": self.user_agent})
                assert self._orig_gp_urlopen is not None
                return self._orig_gp_urlopen(obj, *args, **kwargs)

            _gp.urlopen = patched_gp_urlopen  # type: ignore[assignment]
        return self

    def _enforce(self) -> None:
        if self.budget is not None and self.count >= self.budget:
            self.exceeded = True
            raise BudgetExceeded(
                f"per-source request budget ({self.budget}) exceeded")
        self.count += 1

    def __exit__(self, *exc) -> None:
        if self._orig_requests is not None:
            requests.sessions.Session.request = self._orig_requests  # type: ignore[method-assign]
        if self._orig_gp_urlopen is not None:
            from google_play_scraper.utils import request as _gp
            _gp.urlopen = self._orig_gp_urlopen


def make_session() -> requests.Session:
    """A session with retries on 429/5xx and exponential backoff."""
    s = requests.Session()
    retry = Retry(
        total=3,
        backoff_factor=1.0,     # 0.5s, 1s, 2s between retries
        status_forcelist=list(RETRY_STATUS),
        allowed_methods=None,   # retry GET and POST alike
        raise_on_status=False,
    )
    s.mount("https://", HTTPAdapter(max_retries=retry))
    s.mount("http://", HTTPAdapter(max_retries=retry))
    s.headers.update({"User-Agent": USER_AGENT})
    return s


class Collector:
    """Base class. Subclasses set .name and implement collect()."""

    name: str = ""

    def collect(self, budget: int | None = None, conn=None) -> CollectResult:
        # `conn` is an optional sqlite connection for collectors that maintain
        # persistent state (e.g. the Steam tag watchlist). Most ignore it.
        raise NotImplementedError


def owners_midpoint(owners: str | None) -> int | None:
    """'200,000,000 .. 500,000,000' → midpoint as an int. None if unparseable."""
    if not owners or ".." not in owners:
        return None
    low_s, high_s = owners.split("..", 1)
    low = float(low_s.replace(",", "").strip())
    high = float(high_s.replace(",", "").strip())
    return int((low + high) / 2)