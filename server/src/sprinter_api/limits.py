"""Request limits: body sizes per route and the per-client rate limit of the routing routes.

Body sizes (``body_limit``, by method and route). The guard (``guard.py``) answers 413 before
reading when ``Content-Length`` declares more, and counts the bytes actually read, so a chunked
body is stopped at the limit too.

| Route | Limit |
|---|---|
| ``POST /api/search``, ``POST /api/reestimate`` | 64 KiB |
| ``POST /api/outcomes``, ``PATCH /api/outcomes/{id}`` | 16 KiB |
| ``POST /api/outcomes/import`` | 26 MiB |
| any other request | 4 KiB |

The import limit holds an export of ``MAX_RECORDS`` (20,000) records of the largest size the
``OutcomeRecord`` contract allows, live context, inbound arrival and personal estimate included
(1,309 bytes each, 24.99 MiB in all), so every export the server writes can be imported again. A
typical record with an inbound arrival and a personal estimate, without live context, is about
617 bytes (11.79 MiB at the cap).

Rate limit (``RateLimiter``): at most ``limit`` requests per client within any ``window_s``
seconds (a sliding window); the next one gets 429 with ``Retry-After``. The client is the
address uvicorn derives from ``X-Forwarded-For`` behind the trusted proxy, as for the login
throttle. At most ``MAX_TRACKED_CLIENTS`` clients are remembered (least recently seen dropped).
"""

from __future__ import annotations

import math
import re
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable

DEFAULT_BODY_BYTES = 4096
ROUTING_BODY_BYTES = 64 * 1024
OUTCOME_BODY_BYTES = 16 * 1024
IMPORT_BODY_BYTES = 26 * 1024 * 1024
MAX_TRACKED_CLIENTS = 10_000

_OUTCOME_ITEM = re.compile(r"^/api/outcomes/[^/]+$")
_POST_LIMITS = {
    "/api/search": ROUTING_BODY_BYTES,
    "/api/reestimate": ROUTING_BODY_BYTES,
    "/api/outcomes": OUTCOME_BODY_BYTES,
    "/api/outcomes/import": IMPORT_BODY_BYTES,
}


def body_limit(method: str, path: str) -> int:
    """The largest request body accepted for ``method`` on ``path`` (a concrete URL path)."""
    if method == "POST":
        return _POST_LIMITS.get(path, DEFAULT_BODY_BYTES)
    if method == "PATCH" and _OUTCOME_ITEM.match(path):
        return OUTCOME_BODY_BYTES
    return DEFAULT_BODY_BYTES


class RateLimiter:
    """Sliding-window request counter per client. Thread-safe."""

    def __init__(
        self,
        limit: int = 30,
        window_s: float = 60.0,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if limit < 1 or window_s <= 0:
            raise ValueError("a rate limit needs a positive limit and window")
        self._limit = limit
        self._window_s = window_s
        self._clock = clock
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    def hit(self, client: str) -> int | None:
        """Count one request; None when allowed, else the seconds until the next is allowed."""
        now = self._clock()
        with self._lock:
            times = self._hits.pop(client, None) or deque()
            while times and now - times[0] >= self._window_s:
                times.popleft()
            self._hits[client] = times  # most recently seen last
            while len(self._hits) > MAX_TRACKED_CLIENTS:
                self._hits.popitem(last=False)
            if len(times) >= self._limit:
                return max(1, math.ceil(times[0] + self._window_s - now))
            times.append(now)
            return None
