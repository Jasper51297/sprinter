"""Request limits: body sizes per route, and the rate limits per account, per client address and
for the whole server.

Body sizes (``body_limit``, by method and route). The guard (``guard.py``) answers 413 before
reading when ``Content-Length`` declares more, and counts the bytes actually read, so a chunked
body is stopped at the limit too.

| Route | Limit |
|---|---|
| ``POST /api/search``, ``POST /api/reestimate``, ``POST /api/coach`` | 64 KiB |
| ``POST /api/outcomes``, ``PATCH /api/outcomes/{id}`` | 16 KiB |
| ``POST /api/outcomes/import`` | 26 MiB |
| the passkey ``…/finish`` routes (a credential with its attestation) | 16 KiB |
| ``PUT /api/profiles`` | 8 KiB |
| ``PUT /api/favourites`` | 16 KiB |
| any other request | 4 KiB |

The import limit holds an export of ``MAX_RECORDS`` (20,000) records of the largest size the
``OutcomeRecord`` contract allows, live context, inbound arrival and personal estimate included
(1,309 bytes each, 24.99 MiB in all), so every export the server writes can be imported again. A
typical record with an inbound arrival and a personal estimate, without live context, is about
617 bytes (11.79 MiB at the cap).

Rate limits (``RateLimiter``): at most ``limit`` requests per key within any ``window_s``
seconds (a sliding window); the next one gets 429 with ``Retry-After``. A key is an account id,
a client address (the address uvicorn derives from ``X-Forwarded-For`` behind the trusted proxy)
or one key for the whole server. At most ``MAX_TRACKED_CLIENTS`` keys are remembered, a key
with requests in its window never dropped to make room. The limiters of sign-up and of recovery
by address refuse a new key when their table is full (fail closed), track up to
``FAIL_CLOSED_KEYS`` keys, and count an IPv6 /64 also under its /48, which may use four times
the limit, so filling them takes many /48 networks, not one subscriber's /64s. ``Limits`` holds
every limiter the API uses; ``LimitSettings`` their sizes (from the server settings,
docs/deploy.md):

| What | Key | Default |
|---|---|---|
| search, re-estimate and coach advice | account | 30 per minute |
| search, re-estimate and coach advice | client address | 60 per minute |
| ``POST /api/live`` | account | 12 per minute |
| calls to NS behind ``/api/live`` (cached answers are free) | the server | 60 per minute |
| calls to NS behind ``/api/live`` (cached answers are free) | account | 10 per minute |
| calls to NS behind ``/api/coach`` (cached answers are free) | the server | 30 per minute |
| calls to NS behind ``/api/coach`` (cached answers are free) | account | 12 per minute |
| outcome import | account | 3 per hour |
| changes (outcomes, learning setting, profiles, favourites, settings) | account | 60 per minute |
| reads: outcomes, status, calibration, events, favourites, settings, stations | account | 120/min |
| exports (``/api/outcomes/export``, ``/api/account/export``) | account | 3 per hour |
| sign-ups completed | client address | the admin's cap (3 per hour) |
| sign-up options | client address | 10 per hour |
| sign-in and step-up options | client address | 30 per minute |
| recovery requests (codes and links, whatever their result) | client address | 10 per minute |
| failed passkey sign-ins, recovery codes and links | address (codes: also account) | 5 in 10 min |

Once 75 % of the server's NS calls of the minute are spent, only accounts that made fewer than
3 calls within the minute get another (``NsBudget``); live data and coach advice each have their
own ``NsBudget``.

Five failures within 10 minutes lock the key out for 15 minutes (``auth.FailureThrottle``).
Sign-ups within 24 hours and the number of accounts are counted in the database
(``accounts/store.py``), so they hold across restarts.
"""

from __future__ import annotations

import math
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field

from .auth import WIDE_FACTOR, FailureThrottle, Summarised, expire, wider

DEFAULT_BODY_BYTES = 4096
ROUTING_BODY_BYTES = 64 * 1024
OUTCOME_BODY_BYTES = 16 * 1024
IMPORT_BODY_BYTES = 26 * 1024 * 1024
MAX_TRACKED_CLIENTS = 10_000
FAIL_CLOSED_KEYS = 25_000
"""Keys tracked by the limiters that refuse new keys when full (sign-up, recovery)."""
RECOVERY_ACCOUNT_FAILURES = 30
"""Failed recovery codes per username within 24 hours before that username's code recovery
pauses for an hour (an admin's recovery link still works)."""

_OUTCOME_ITEM = re.compile(r"^/api/outcomes/[^/]+$")
PASSKEY_BODY_BYTES = 16 * 1024
PROFILES_BODY_BYTES = 8 * 1024
FAVOURITES_BODY_BYTES = 16 * 1024

_POST_LIMITS = {
    "/api/search": ROUTING_BODY_BYTES,
    "/api/reestimate": ROUTING_BODY_BYTES,
    "/api/coach": ROUTING_BODY_BYTES,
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
    if method == "PUT" and path == "/api/favourites":
        return FAVOURITES_BODY_BYTES
    return DEFAULT_BODY_BYTES


class RateLimiter:
    """Sliding-window request counter per key. Thread-safe.

    At most ``max_keys`` keys are tracked. A key whose window still holds requests is never
    dropped to make room (that would reset its count); keys whose windows have emptied are. When
    every tracked key still has an open window, a new key is refused (``fail_closed``, for
    sign-up and recovery) or let through without being counted. With ``wide``, an IPv6 /64 key
    is also counted under its /48, which may use ``WIDE_FACTOR`` times the limit."""

    def __init__(
        self,
        limit: int = 30,
        window_s: float = 60.0,
        *,
        clock: Callable[[], float] = time.monotonic,
        fail_closed: bool = False,
        max_keys: int = MAX_TRACKED_CLIENTS,
        wide: bool = False,
        name: str = "rate limit",
    ) -> None:
        if limit < 1 or window_s <= 0:
            raise ValueError("a rate limit needs a positive limit and window")
        self._limit = limit
        self._window_s = window_s
        self._clock = clock
        self._fail_closed = fail_closed
        self._max_keys = max_keys
        self._hits: OrderedDict[str, list[float]] = OrderedDict()
        self._lock = threading.Lock()
        self._full = Summarised(
            f"{name}: table full, new keys {'refused' if fail_closed else 'not counted'}",
            clock=clock,
        )
        self._wide = (
            RateLimiter(
                limit * WIDE_FACTOR,
                window_s,
                clock=clock,
                fail_closed=fail_closed,
                max_keys=max_keys,
                name=f"{name}, /48",
            )
            if wide
            else None
        )

    def hit(self, client: str, limit: int | None = None) -> int | None:
        """Count one request; None when allowed, else the seconds until the next is allowed.
        ``limit`` replaces the limiter's own for this call (a cap the admin can change)."""
        return self._check(client, limit, count=True)

    def blocked(self, client: str, limit: int | None = None) -> int | None:
        """Like ``hit``, without counting a request."""
        return self._check(client, limit, count=False)

    @property
    def limit(self) -> int:
        return self._limit

    def used(self, client: str) -> tuple[int, int]:
        """The requests ``client`` made within the window, and the seconds until the oldest of
        them leaves it (0 without any)."""
        now = self._clock()
        with self._lock:
            times = self._hits.get(client)
            if not times:
                return 0, 0
            expire(times, now - self._window_s, inclusive=True)
            if not times:
                return 0, 0
            return len(times), max(1, math.ceil(times[0] + self._window_s - now))

    def _make_room(self, now: float) -> bool:
        """Drop keys whose windows have emptied (the caller holds the lock); True when there is
        room for one more key."""
        if len(self._hits) < self._max_keys:
            return True
        for key in [k for k, t in self._hits.items() if not t or now - t[-1] >= self._window_s]:
            del self._hits[key]
        return len(self._hits) < self._max_keys

    def _check(self, client: str, limit: int | None, *, count: bool) -> int | None:
        wide_key = None if self._wide is None else wider(client)
        if self._wide is not None and wide_key is not None:
            wide_limit = None if limit is None else limit * WIDE_FACTOR
            wait = self._wide._check(wide_key, wide_limit, count=False)
            if wait is not None:
                return wait
            result = self._check_own(client, limit, count=count)
            if result is None and count:
                self._wide._check(wide_key, wide_limit, count=True)
            return result
        return self._check_own(client, limit, count=count)

    def _check_own(self, client: str, limit: int | None, *, count: bool) -> int | None:
        allowed = self._limit if limit is None else limit
        now = self._clock()
        with self._lock:
            times = self._hits.get(client)
            if times is None:
                if not self._make_room(now):
                    self._full.note()
                    return math.ceil(self._window_s) if self._fail_closed else None
                times = []
                self._hits[client] = times
            self._hits.move_to_end(client)
            expire(times, now - self._window_s, inclusive=True)
            if len(times) >= allowed:
                return max(1, math.ceil(times[0] + self._window_s - now))
            if count:
                times.append(now)
            return None


FAIR_SHARE_FROM = 0.75
"""The part of the server's NS calls per minute after which only light users get a call."""
FAIR_SHARE_CALLS = 3
"""Accounts that made this many NS calls within the minute wait once the server's minute is
``FAIR_SHARE_FROM`` spent."""


class NsBudget:
    """The NS calls behind one route (``/api/live``, ``/api/coach``): each account at most its
    own per-minute limit, all accounts together the server's; once ``FAIR_SHARE_FROM`` of the
    server's minute is spent, only an account that made fewer than ``FAIR_SHARE_CALLS`` calls
    within the minute gets one, so a few busy accounts cannot spend the minute for everyone.
    Thread-safe."""

    def __init__(self, server: RateLimiter, per_account: RateLimiter) -> None:
        self._server = server
        self._account = per_account
        self._lock = threading.Lock()

    def spend(self, account: str) -> int | None:
        """One NS call for ``account``: None when it may be made (and it is counted), else the
        seconds to wait."""
        with self._lock:
            wait = self._account.blocked(account)
            if wait is not None:
                return wait
            spent, frees_in = self._server.used("ns")
            if spent >= FAIR_SHARE_FROM * self._server.limit:
                mine, mine_frees_in = self._account.used(account)
                if mine >= FAIR_SHARE_CALLS:
                    return max(1, min(frees_in, mine_frees_in))
            wait = self._server.hit("ns")
            if wait is not None:
                return wait
            self._account.hit(account)
            return None


@dataclass(frozen=True, slots=True)
class LimitSettings:
    """The sizes of the limits (``Settings.limit_settings()`` reads them from the environment)."""

    search_per_account_minute: int = 30
    search_per_address_minute: int = 60
    live_per_account_minute: int = 12
    live_ns_calls_per_minute: int = 60
    live_ns_calls_per_account_minute: int = 10
    coach_ns_calls_per_minute: int = 30
    coach_ns_calls_per_account_minute: int = 12
    import_per_account_hour: int = 3
    sign_up_options_per_address_hour: int = 10
    sign_in_options_per_address_minute: int = 30
    recover_per_address_minute: int = 10
    ceremonies_per_account_minute: int = 10
    writes_per_account_minute: int = 60
    reads_per_account_minute: int = 120
    exports_per_account_hour: int = 3


@dataclass(frozen=True, slots=True)
class Limits:
    """Every limiter of the API (one set per app)."""

    search_account: RateLimiter
    search_address: RateLimiter
    live_account: RateLimiter
    live_ns: RateLimiter
    live_ns_account: RateLimiter
    coach_ns: RateLimiter
    coach_ns_account: RateLimiter
    import_account: RateLimiter
    write_account: RateLimiter
    read_account: RateLimiter
    export_account: RateLimiter
    sign_up_address: RateLimiter
    sign_up_options: RateLimiter
    sign_in_options: RateLimiter
    recover_requests: RateLimiter
    ceremony_account: RateLimiter
    sign_in_failures: FailureThrottle = field(
        default_factory=lambda: FailureThrottle(name="passkey sign-in")
    )
    recovery_address: FailureThrottle = field(
        default_factory=lambda: FailureThrottle(name="recovery (client)")
    )
    recovery_account: FailureThrottle = field(
        default_factory=lambda: FailureThrottle(name="recovery (account)")
    )
    live_ns_budget: NsBudget = field(init=False)
    """The NS budget over ``live_ns`` and ``live_ns_account``."""
    coach_ns_budget: NsBudget = field(init=False)
    """The NS budget over ``coach_ns`` and ``coach_ns_account``."""
    recovering: set[str] = field(default_factory=set)
    """Client addresses with a recovery attempt in flight (one at a time each)."""
    recovering_lock: threading.Lock = field(default_factory=threading.Lock)
    link_address: FailureThrottle = field(
        default_factory=lambda: FailureThrottle(name="recovery link")
    )

    def __post_init__(self) -> None:
        object.__setattr__(self, "live_ns_budget", NsBudget(self.live_ns, self.live_ns_account))
        object.__setattr__(self, "coach_ns_budget", NsBudget(self.coach_ns, self.coach_ns_account))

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
            live_ns_account=RateLimiter(s.live_ns_calls_per_account_minute, 60, clock=clock),
            coach_ns=RateLimiter(s.coach_ns_calls_per_minute, 60, clock=clock),
            coach_ns_account=RateLimiter(s.coach_ns_calls_per_account_minute, 60, clock=clock),
            import_account=RateLimiter(s.import_per_account_hour, 3600, clock=clock),
            write_account=RateLimiter(s.writes_per_account_minute, 60, clock=clock),
            read_account=RateLimiter(s.reads_per_account_minute, 60, clock=clock),
            export_account=RateLimiter(s.exports_per_account_hour, 3600, clock=clock),
            sign_up_address=RateLimiter(
                3,
                3600,
                clock=clock,
                fail_closed=True,
                max_keys=FAIL_CLOSED_KEYS,
                wide=True,
                name="sign-up",
            ),
            sign_up_options=RateLimiter(
                s.sign_up_options_per_address_hour,
                3600,
                clock=clock,
                fail_closed=True,
                max_keys=FAIL_CLOSED_KEYS,
                wide=True,
                name="sign-up options",
            ),
            sign_in_options=RateLimiter(
                s.sign_in_options_per_address_minute, 60, clock=clock, wide=True
            ),
            recover_requests=RateLimiter(s.recover_per_address_minute, 60, clock=clock, wide=True),
            ceremony_account=RateLimiter(s.ceremonies_per_account_minute, 60, clock=clock),
            sign_in_failures=FailureThrottle(clock=clock, name="passkey sign-in"),
            recovery_address=FailureThrottle(
                clock=clock,
                name="recovery (client)",
                fail_closed=True,
                max_keys=FAIL_CLOSED_KEYS,
                wide=True,
            ),
            # Fails open: made-up usernames filling its table must not close recovery for all;
            # the per-address limit bounds the attempts.
            recovery_account=FailureThrottle(
                max_failures=RECOVERY_ACCOUNT_FAILURES,
                window_s=86_400,
                lockout_s=3600,
                clock=clock,
                name="recovery (account)",
            ),
            link_address=FailureThrottle(
                clock=clock,
                name="recovery link",
                fail_closed=True,
                max_keys=FAIL_CLOSED_KEYS,
                wide=True,
            ),
        )
