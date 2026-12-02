"""Whether each post Reel Studio scheduled really went out, as Postiz reports it.

One GET /public/v1/posts for the whole date range, cached: Postiz's public API allows few
requests per hour (30 by default), so the dashboard asks at most every `refresh` seconds
(DASHBOARD_POSTIZ_REFRESH, default 300), however often the page reloads. A failed request keeps
the last answer and waits the same time before trying again. Read-only: nothing is ever sent."""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import httpx

log = logging.getLogger("studio.dashboard.postiz")

# Postiz post.state -> the dashboard's word for it
STATES = {"QUEUE": "queued", "PUBLISHED": "published", "ERROR": "failed", "DRAFT": "draft"}


class PostizStatus:
    def __init__(self, settings: dict[str, Any], refresh: float = 300.0,
                 client: httpx.Client | None = None, clock: Callable[[], float] = time.time):
        pub = (settings or {}).get("publish") or {}
        conf = pub.get("postiz") or {}
        self.enabled = pub.get("provider") == "postiz" and bool(conf.get("url")) and bool(conf.get("api_key"))
        self.refresh = refresh
        self._clock = clock
        self._lock = threading.Lock()
        self._posts: dict[str, dict[str, Any]] = {}
        self._checked: float | None = None    # last successful answer
        self._tried: float | None = None      # last attempt, ok or not
        self._range: tuple[datetime, datetime] | None = None
        self._error: str | None = None
        self._pub = None
        if self.enabled:
            from studio.providers.publish_postiz import PostizPublisher
            self._pub = PostizPublisher(conf, client=client or httpx.Client(timeout=httpx.Timeout(15.0, connect=5.0)))

    def snapshot(self, start: datetime | None, end: datetime | None) -> dict[str, Any]:
        """Post states for slots between start and end (None: nothing scheduled, no request)."""
        if not self.enabled:
            return {"enabled": False, "ok": None, "checked_at": None, "error": None, "posts": {}}
        with self._lock:
            if start is not None and end is not None and self._due(start, end):
                self._fetch(start, end)
            ok = False if self._error else (True if self._checked is not None else None)
            # ok None: never asked (nothing scheduled yet), not "down".
            # range/checked (internal): which slots the posts cover and when they were read, so a
            # post scheduled after that read, or outside that range, is not called missing.
            return {"enabled": True, "ok": ok, "checked_at": _iso(self._checked), "error": self._error,
                    "posts": dict(self._posts), "range": self._range,
                    "checked": (datetime.fromtimestamp(self._checked, timezone.utc)
                                if self._checked is not None else None)}

    def _due(self, start: datetime, end: datetime) -> bool:
        """Never asked, or the last ask is `refresh` seconds old. A slot outside the range
        asked for last time waits for the next refresh too: the rate limit comes first."""
        return self._tried is None or self._clock() - self._tried >= self.refresh

    def _fetch(self, start: datetime, end: datetime) -> None:
        self._tried = self._clock()
        lo, hi = start - timedelta(days=1), end + timedelta(days=1)
        params = {"startDate": _utc(lo), "endDate": _utc(hi)}
        try:
            data = self._pub._call("GET", "/posts", params=params)
        except Exception as exc:  # noqa: BLE001 - shown on the page, never an error page
            self._error = str(exc)[:300]
            log.warning("postiz status: %s", self._error)
            return
        rows = data.get("posts") if isinstance(data, dict) else data
        posts: dict[str, dict[str, Any]] = {}
        for p in rows or []:
            if not isinstance(p, dict) or not p.get("id"):
                continue
            integ = p.get("integration") or {}
            posts[str(p["id"])] = {
                "state": STATES.get(str(p.get("state") or "").upper(), str(p.get("state") or "unknown").lower()),
                "error": _error_text(p.get("error")),
                "url": p.get("releaseURL") or None,
                "platform": integ.get("providerIdentifier"),
                "account": integ.get("name"),
            }
        self._posts, self._range, self._error, self._checked = posts, (lo, hi), None, self._clock()


def _error_text(err: Any) -> str | None:
    if not err:
        return None
    if isinstance(err, str):
        return err[:300]
    if isinstance(err, dict):
        return str(err.get("message") or err.get("error") or err)[:300]
    return str(err)[:300]


def _utc(when: datetime) -> str:
    return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _iso(ts: float | None) -> str | None:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat() if ts is not None else None
