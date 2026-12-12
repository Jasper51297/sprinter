"""Polite poller for the OVapi GTFS-Realtime feeds (docs/data-sources.md section 2).

Etiquette, enforced here rather than left to callers:

- at most one request per feed per ``min_interval_s`` (default 60 s); an early call returns
  ``skipped`` without touching the network;
- conditional GET (``If-None-Match`` / ``If-Modified-Since``) and gzip;
- a User-Agent that names us and carries the operator's contact string from ``.env``;
- on HTTP 429, on any other status except 200 and 304, and on network errors, back off:
  ``Retry-After`` when given (at least ``min_interval_s``, at most 30 minutes), otherwise
  exponential from 2 minutes up to 30 minutes.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Final, Literal

import httpx

from sprinter_data.ns.client import retry_after_seconds

FEEDS: Final = {
    "trainUpdates": "https://gtfs.ovapi.nl/nl/trainUpdates.pb",
    "tripUpdates": "https://gtfs.ovapi.nl/nl/tripUpdates.pb",
}
MIN_INTERVAL_S: Final = 60.0
BACKOFF_START_S: Final = 120.0
BACKOFF_MAX_S: Final = 1800.0

log = logging.getLogger("sprinter.ovapi")

FetchStatus = Literal["new", "not-modified", "skipped", "rate-limited", "error"]


@dataclass(frozen=True)
class FetchResult:
    feed: str
    status: FetchStatus
    body: bytes | None = None
    fetched_at: float | None = None  # wall-clock epoch seconds of the response


@dataclass
class FeedState:
    etag: str | None = None
    last_modified: str | None = None
    next_allowed: float = 0.0  # monotonic seconds
    backoff_s: float = 0.0
    history: list[FetchStatus] = field(default_factory=list)


def user_agent(contact: str) -> str:
    return f"sprinter/0.1 (self-hosted journey planner; contact: {contact})"


class FeedPoller:
    def __init__(
        self,
        contact: str,
        *,
        feeds: dict[str, str] | None = None,
        min_interval_s: float = MIN_INTERVAL_S,
        transport: httpx.AsyncBaseTransport | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        timeout_s: float = 30.0,
    ) -> None:
        self.feeds = dict(feeds or FEEDS)
        self.state = {name: FeedState() for name in self.feeds}
        self._min_interval_s = max(min_interval_s, 1.0)
        self._monotonic = monotonic
        self._wall_clock = wall_clock
        self._client = httpx.AsyncClient(
            headers={"User-Agent": user_agent(contact), "Accept-Encoding": "gzip"},
            timeout=timeout_s,
            transport=transport,
            follow_redirects=True,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> FeedPoller:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    def _back_off(self, state: FeedState, now: float, retry_after: float | None) -> None:
        if retry_after is not None:
            state.backoff_s = min(max(retry_after, self._min_interval_s), BACKOFF_MAX_S)
        else:
            state.backoff_s = min(max(state.backoff_s * 2, BACKOFF_START_S), BACKOFF_MAX_S)
        state.next_allowed = now + state.backoff_s

    async def fetch(self, feed: str) -> FetchResult:
        state = self.state[feed]
        now = self._monotonic()
        if now < state.next_allowed:
            return FetchResult(feed, "skipped")
        state.next_allowed = now + self._min_interval_s
        headers: dict[str, str] = {}
        if state.etag:
            headers["If-None-Match"] = state.etag
        if state.last_modified:
            headers["If-Modified-Since"] = state.last_modified
        try:
            response = await self._client.get(self.feeds[feed], headers=headers)
        except httpx.HTTPError as exc:
            log.warning("OVapi %s: %s", feed, type(exc).__name__)
            self._back_off(state, now, None)
            return self._done(state, FetchResult(feed, "error"))
        log.info("OVapi %s -> %d", feed, response.status_code)
        if response.status_code == 304:
            state.backoff_s = 0.0
            return self._done(state, FetchResult(feed, "not-modified"))
        if response.status_code == 429:
            self._back_off(state, now, retry_after_seconds(response.headers.get("Retry-After")))
            log.warning("OVapi %s rate-limited; next try in %.0f s", feed, state.backoff_s)
            return self._done(state, FetchResult(feed, "rate-limited"))
        if response.status_code != 200:
            self._back_off(state, now, retry_after_seconds(response.headers.get("Retry-After")))
            return self._done(state, FetchResult(feed, "error"))
        state.backoff_s = 0.0
        state.etag = response.headers.get("ETag")
        state.last_modified = response.headers.get("Last-Modified")
        result = FetchResult(feed, "new", response.content, self._wall_clock())
        return self._done(state, result)

    @staticmethod
    def _done(state: FeedState, result: FetchResult) -> FetchResult:
        state.history = [*state.history[-19:], result.status]
        return result
