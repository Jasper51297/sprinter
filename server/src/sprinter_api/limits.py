"""Request limits: body sizes per route, and the rate limits per account, per client address and
for the whole server.

Body sizes (``body_limit``, by method and route). The guard (``guard.py``) answers 413 before
reading when ``Content-Length`` declares more, and counts the bytes actually read, so a chunked
body is stopped at the limit too.

| Route | Limit |
|---|---|
| ``POST /api/search``, ``POST /api/reestimate`` | 64 KiB |
| ``POST /api/outcomes``, ``PATCH /api/outcomes/{id}`` | 16 KiB |
| ``POST /api/outcomes/import`` | 26 MiB |
| the passkey ``…/finish`` routes (a credential with its attestation) | 16 KiB |
| ``PUT /api/profiles`` | 8 KiB |
| any other request | 4 KiB |

The import limit holds an export of ``MAX_RECORDS`` (20,000) records of the largest size the
``OutcomeRecord`` contract allows, live context, inbound arrival and personal estimate included
(1,309 bytes each, 24.99 MiB in all), so every export the server writes can be imported again. A
typical record with an inbound arrival and a personal estimate, without live context, is about
617 bytes (11.79 MiB at the cap).

Rate limits (``RateLimiter``): at most ``limit`` requests per key within any ``window_s``
seconds (a sliding window); the next one gets 429 with ``Retry-After``. A key is an account id,
a client address (the address uvicorn derives from ``X-Forwarded-For`` behind the trusted proxy)
or one key for the whole server. At most ``MAX_TRACKED_CLIENTS`` keys are remembered (least
recently seen dropped). ``Limits`` holds every limiter the API uses; ``LimitSettings`` their
sizes (from the server settings, docs/deploy.md):

| What | Key | Default |
|---|---|---|
| search and re-estimate | account | 30 per minute |
| search and re-estimate | client address | 60 per minute |
| ``POST /api/live`` | account | 12 per minute |
| calls to NS behind ``/api/live`` (cached answers are free) | the server | 60 per minute |
| outcome import | account | 3 per hour |
| sign-ups completed | client address | the admin's cap (3 per hour) |
| sign-up options | client address | 10 per hour |
| sign-in and step-up options | client address | 30 per minute |
| failed passkey sign-ins, recovery codes and links | address (codes: also account) | 5 in 10 min |

Five failures within 10 minutes lock the key out for 15 minutes (``auth.FailureThrottle``).
Sign-ups within 24 hours and the number of accounts are counted in the database
(``accounts/store.py``), so they hold across restarts.
"""

from __future__ import annotations

import math
import re
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass, field

from .auth import FailureThrottle

DEFAULT_BODY_BYTES = 4096
ROUTING_BODY_BYTES = 64 * 1024
OUTCOME_BODY_BYTES = 16 * 1024
IMPORT_BODY_BYTES = 26 * 1024 * 1024
MAX_TRACKED_CLIENTS = 10_000

_OUTCOME_ITEM = re.compile(r"^/api/outcomes/[^/]+$")
PASSKEY_BODY_BYTES = 16 * 1024
PROFILES_BODY_BYTES = 8 * 1024

_POST_LIMITS = {
    "/api/search": ROUTING_BODY_BYTES,
    "/api/reestimate": ROUTING_BODY_BYTES,
    "/api/outcomes": OUTCOME_BODY_BYTES,
    "/api/outcomes/import": IMPORT_BODY_BYTES,
    "/api/auth/signup/finish": PASSKEY_BODY_BYTES,
    "/api/auth/signin/finish": PASSKEY_BODY_BYTES,
    "/api/auth/claim/finish": PASSKEY_BODY_BYTES,
    "/api/auth/step-up/finish": PASSKEY_BODY_BYTES,
    "/api/account/passkeys/finish": PASSKEY_BODY_BYTES,
}


def body_limit(method: str, path: str) -> int:
    """The largest request body accepted for ``method`` on ``path`` (a concrete URL path)."""
    if method == "POST":
        return _POST_LIMITS.get(path, DEFAULT_BODY_BYTES)
    if method == "PATCH" and _OUTCOME_ITEM.match(path):
        return OUTCOME_BODY_BYTES
    if method == "PUT" and path == "/api/profiles":
        return PROFILES_BODY_BYTES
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

    def hit(self, client: str, limit: int | None = None) -> int | None:
        """Count one request; None when allowed, else the seconds until the next is allowed.
        ``limit`` replaces the limiter's own for this call (a cap the admin can change)."""
        return self._check(client, limit, count=True)

    def blocked(self, client: str, limit: int | None = None) -> int | None:
        """Like ``hit``, without counting a request."""
        return self._check(client, limit, count=False)

    def _check(self, client: str, limit: int | None, *, count: bool) -> int | None:
        allowed = self._limit if limit is None else limit
        now = self._clock()
        with self._lock:
            times = self._hits.pop(client, None) or deque()
            while times and now - times[0] >= self._window_s:
                times.popleft()
            self._hits[client] = times  # most recently seen last
            while len(self._hits) > MAX_TRACKED_CLIENTS:
                self._hits.popitem(last=False)
            if len(times) >= allowed:
                return max(1, math.ceil(times[0] + self._window_s - now))
            if count:
                times.append(now)
            return None


@dataclass(frozen=True, slots=True)
class LimitSettings:
    """The sizes of the limits (``Settings.limit_settings()`` reads them from the environment)."""

    search_per_account_minute: int = 30
    search_per_address_minute: int = 60
    live_per_account_minute: int = 12
    live_ns_calls_per_minute: int = 60
    import_per_account_hour: int = 3
    sign_up_options_per_address_hour: int = 10
    sign_in_options_per_address_minute: int = 30


@dataclass(frozen=True, slots=True)
class Limits:
    """Every limiter of the API (one set per app)."""

    search_account: RateLimiter
    search_address: RateLimiter
    live_account: RateLimiter
    live_ns: RateLimiter
    import_account: RateLimiter
    sign_up_address: RateLimiter
    sign_up_options: RateLimiter
    sign_in_options: RateLimiter
    sign_in_failures: FailureThrottle = field(
        default_factory=lambda: FailureThrottle(name="passkey sign-in")
    )
    recovery_address: FailureThrottle = field(
        default_factory=lambda: FailureThrottle(name="recovery (client)")
    )
    recovery_account: FailureThrottle = field(
        default_factory=lambda: FailureThrottle(name="recovery (account)")
    )
    link_address: FailureThrottle = field(
        default_factory=lambda: FailureThrottle(name="recovery link")
    )

    @classmethod
    def build(
        cls, sizes: LimitSettings | None = None, clock: Callable[[], float] = time.monotonic
    ) -> Limits:
        s = sizes or LimitSettings()
        return cls(
            search_account=RateLimiter(s.search_per_account_minute, 60, clock=clock),
            search_address=RateLimiter(s.search_per_address_minute, 60, clock=clock),
            live_account=RateLimiter(s.live_per_account_minute, 60, clock=clock),
            live_ns=RateLimiter(s.live_ns_calls_per_minute, 60, clock=clock),
            import_account=RateLimiter(s.import_per_account_hour, 3600, clock=clock),
            sign_up_address=RateLimiter(3, 3600, clock=clock),
            sign_up_options=RateLimiter(s.sign_up_options_per_address_hour, 3600, clock=clock),
            sign_in_options=RateLimiter(s.sign_in_options_per_address_minute, 60, clock=clock),
            sign_in_failures=FailureThrottle(clock=clock, name="passkey sign-in"),
            recovery_address=FailureThrottle(clock=clock, name="recovery (client)"),
            recovery_account=FailureThrottle(clock=clock, name="recovery (account)"),
            link_address=FailureThrottle(clock=clock, name="recovery link"),
        )
