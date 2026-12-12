"""Request limits: body sizes per route and the per-client rate limit of the routing routes.

Body sizes (``body_limit``): a POST, PUT or PATCH must declare a ``Content-Length`` of at most
the limit of its route, otherwise 413 before the body is read.

| Route | Limit |
|---|---|
| ``POST /api/search``, ``POST /api/reestimate`` | 64 KiB |
| ``POST /api/outcomes``, ``PATCH /api/outcomes/{id}`` | 16 KiB |
| ``POST /api/outcomes/import`` | 5,000,000 bytes (the app's import limit) |
| any other | 4 KiB |

Rate limit (``RateLimiter``): at most ``limit`` requests per client within any ``window_s``
seconds (a sliding window); the next one gets 429 with ``Retry-After``. The client is the
address uvicorn derives from ``X-Forwarded-For`` behind the trusted proxy, as for the login
throttle. At most ``MAX_TRACKED_CLIENTS`` clients are remembered (least recently seen dropped).
"""

from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable

DEFAULT_BODY_BYTES = 4096
ROUTING_BODY_BYTES = 64 * 1024
OUTCOME_BODY_BYTES = 16 * 1024
IMPORT_BODY_BYTES = 5_000_000
MAX_TRACKED_CLIENTS = 10_000

BODY_METHODS = frozenset({"POST", "PUT", "PATCH"})


def body_limit(method: str, path: str) -> int:
    """The largest request body accepted for ``method`` on ``path`` (a concrete URL path)."""
    if path in ("/api/search", "/api/reestimate"):
        return ROUTING_BODY_BYTES
    if path == "/api/outcomes/import":
        return IMPORT_BODY_BYTES
    if (method == "POST" and path == "/api/outcomes") or (
        method == "PATCH" and path.startswith("/api/outcomes/")
    ):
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
