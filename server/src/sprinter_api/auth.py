"""Failure throttling, and the device token that claims the first admin account (decision D17).

``FailureThrottle`` counts failed attempts per key (a client address, or an account): a key that
fails ``max_failures`` times within ``window_s`` is locked out for ``lockout_s``; while locked
out it gets 429 without its attempt being evaluated. At most ``max_keys`` keys are remembered
(``MAX_TRACKED_CLIENTS`` unless given); a key with failures in its window is never dropped to
make room. With ``wide``, an IPv6 /64 key (``guard.client_of``) is also counted under its /48
(``wider``), which allows ``WIDE_FACTOR`` times as many failures, so one subscriber's many
/64s cannot fill the table. It holds a lock, so concurrent requests see consistent counts and
lockouts. The passkey sign-in, the recovery routes and the device token each use one.

``DeviceAuth`` checks ``Authorization: Bearer <token>`` on the claim routes only. The server
stores only the token's SHA-256 (hex) in ``.env`` and compares digests with
``hmac.compare_digest``, throttled per client (IP as seen after the trusted proxy, see
docs/deploy.md). If no valid hash is configured (missing, or not 64 hex characters), the claim
fails closed (503).
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

log = logging.getLogger("sprinter.auth")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
MAX_TOKEN_LEN = 512
MAX_TRACKED_CLIENTS = 10_000
WIDE_FACTOR = 4
"""How many times the per-/64 limit an IPv6 /48 may use (``wide`` limiters)."""


def wider(key: str) -> str | None:
    """The IPv6 /48 network an IPv6 /64 key lies in; None for any other key."""
    if not key.endswith("/64"):
        return None
    try:
        return str(ipaddress.IPv6Network(key).supernet(new_prefix=48))
    except ValueError:
        return None


def expire(times: list[float], cutoff: float, *, inclusive: bool) -> None:
    """Drop the leading times before ``cutoff`` (at it too when ``inclusive``); ``times`` is in
    order."""
    i = 0
    while i < len(times) and (times[i] <= cutoff if inclusive else times[i] < cutoff):
        i += 1
    if i:
        del times[:i]


@dataclass(frozen=True)
class AuthDecision:
    status: int  # 200 ok, 401 bad token, 429 locked out, 503 not configured
    retry_after_s: int | None = None


class FailureThrottle:
    """Failed attempts per key within a sliding window, and lockouts. Thread-safe.

    ``reserve`` counts an attempt as a failure *before* it is evaluated, so concurrent attempts
    cannot all pass the check before any of them is counted. ``settle`` gives the result: a
    success clears the key's failures, a failure stays counted. ``refund`` takes back just that
    one reservation, for an attempt that was never evaluated (another limit refused it, or the
    server was busy). A key whose window still holds failures is never dropped to make room; when
    ``max_keys`` keys all have open windows, a new key is refused (``fail_closed``) or not
    counted."""

    def __init__(
        self,
        *,
        max_failures: int = 5,
        window_s: float = 600.0,
        lockout_s: float = 900.0,
        clock: Callable[[], float] = time.monotonic,
        name: str = "auth",
        fail_closed: bool = False,
        max_keys: int = MAX_TRACKED_CLIENTS,
        wide: bool = False,
    ) -> None:
        self._max_failures = max_failures
        self._window_s = window_s
        self._lockout_s = lockout_s
        self._clock = clock
        self._name = name
        self._fail_closed = fail_closed
        self._max_keys = max_keys
        self._failures: OrderedDict[str, list[float]] = OrderedDict()
        self._locked_until: dict[str, float] = {}
        self._lock = threading.Lock()
        self._wide = (
            FailureThrottle(
                max_failures=max_failures * WIDE_FACTOR,
                window_s=window_s,
                lockout_s=lockout_s,
                clock=clock,
                name=f"{name}, /48",
                fail_closed=fail_closed,
                max_keys=max_keys,
            )
            if wide
            else None
        )

    def _wide_key(self, key: str) -> tuple[FailureThrottle, str] | None:
        if self._wide is None:
            return None
        wide_key = wider(key)
        return None if wide_key is None else (self._wide, wide_key)

    def locked(self, key: str) -> int | None:
        """Seconds until ``key`` (or its /48) may try again; None when it is not locked out."""
        wide = self._wide_key(key)
        if wide is not None:
            wait = wide[0].locked(wide[1])
            if wait is not None:
                return wait
        with self._lock:
            return self._locked(key, self._clock())

    def _locked(self, key: str, now: float) -> int | None:
        until = self._locked_until.get(key)
        if until is None:
            return None
        if now < until:
            return int(until - now) + 1
        del self._locked_until[key]
        return None

    def _times(self, key: str, now: float) -> list[float] | None:
        """The key's failures within the window (the caller holds the lock); None when there is
        no room to track a new key."""
        times = self._failures.get(key)
        if times is None:
            if len(self._failures) >= self._max_keys:
                for k in [
                    k for k, t in self._failures.items() if not t or now - t[-1] > self._window_s
                ]:
                    del self._failures[k]
            if len(self._failures) >= self._max_keys:
                return None
            times = []
            self._failures[key] = times
        self._failures.move_to_end(key)
        expire(times, now - self._window_s, inclusive=False)  # older than the window
        return times

    def _lock_out(self, key: str, now: float, failures: int) -> int:
        if len(self._locked_until) >= MAX_TRACKED_CLIENTS:
            self._locked_until = {c: t for c, t in self._locked_until.items() if t > now}
        self._locked_until[key] = now + self._lockout_s
        self._failures.pop(key, None)
        log.warning("%s: locked out after %d failures", self._name, failures)
        return int(self._lockout_s)

    def succeeded(self, key: str) -> None:
        """Clear ``key``'s failures (its /48's stay counted)."""
        with self._lock:
            self._failures.pop(key, None)

    def failed(self, key: str) -> int | None:
        """Count a failure; the lockout in seconds when this one locks ``key`` (or its /48)
        out."""
        wide = self._wide_key(key)
        widened = None if wide is None else wide[0].failed(wide[1])
        with self._lock:
            own = self._fail(key, self._clock())
        return _longest(own, widened)

    def _fail(self, key: str, now: float) -> int | None:
        times = self._times(key, now)
        if times is None:
            return int(self._lockout_s) if self._fail_closed else None
        times.append(now)
        if len(times) < self._max_failures:
            return None
        return self._lock_out(key, now, len(times))

    def reserve(self, key: str) -> int | None:
        """Count an attempt as failed before it is evaluated: None to go ahead, else the seconds
        until ``key`` may try again (locked out, or out of attempts; its /48 likewise)."""
        wide = self._wide_key(key)
        if wide is not None:
            wait = wide[0].reserve(wide[1])
            if wait is not None:
                return wait
        own = self._reserve(key)
        if own is not None and wide is not None:
            wide[0].refund(wide[1])
        return own

    def _reserve(self, key: str) -> int | None:
        with self._lock:
            now = self._clock()
            locked = self._locked(key, now)
            if locked is not None:
                return locked
            times = self._times(key, now)
            if times is None:
                return int(self._lockout_s) if self._fail_closed else None
            if len(times) >= self._max_failures:
                return self._lock_out(key, now, len(times))
            times.append(now)
            return None

    def settle(self, key: str, ok: bool) -> int | None:
        """The reserved attempt's result: a success takes it back (and clears the key's
        failures; its /48 gets back only this attempt); a failure stays counted, and locks the
        key out when it was the last one allowed (the lockout in seconds)."""
        wide = self._wide_key(key)
        widened = None
        if wide is not None:
            if ok:
                wide[0].refund(wide[1])
            else:
                widened = wide[0].settle(wide[1], False)
        return _longest(self._settle(key, ok), widened)

    def _settle(self, key: str, ok: bool) -> int | None:
        with self._lock:
            now = self._clock()
            times = self._failures.get(key)
            if ok:
                self._failures.pop(key, None)
                return None
            if times is not None and len(times) >= self._max_failures:
                return self._lock_out(key, now, len(times))
            return None

    def refund(self, key: str) -> None:
        """Take back one reserved attempt that was never evaluated (the key's other failures
        stay)."""
        wide = self._wide_key(key)
        if wide is not None:
            wide[0].refund(wide[1])
        with self._lock:
            times = self._failures.get(key)
            if times:
                times.pop()

    def attempt(self, key: str, ok: Callable[[], bool]) -> AuthDecision:
        """Evaluate ``ok`` unless ``key`` is locked out, and count the result: 200, 401 or 429.
        The whole check holds the lock, so concurrent attempts are counted one by one."""
        with self._lock:
            now = self._clock()
            locked = self._locked(key, now)
            if locked is not None:
                return AuthDecision(429, locked)
            if ok():
                self._failures.pop(key, None)
                return AuthDecision(200)
            lockout = self._fail(key, now)
            return AuthDecision(401) if lockout is None else AuthDecision(429, lockout)


def _longest(a: int | None, b: int | None) -> int | None:
    return b if a is None else a if b is None else max(a, b)


class DeviceAuth:
    def __init__(
        self,
        token_sha256: str | None,
        *,
        max_failures: int = 5,
        window_s: float = 600.0,
        lockout_s: float = 900.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        expected = (token_sha256 or "").strip().lower()
        self._expected = expected if _HEX64.match(expected) else None
        if token_sha256 and self._expected is None:
            log.error("SPRINTER_DEVICE_TOKEN_SHA256 is not a 64-character hex digest")
        self._throttle = FailureThrottle(
            max_failures=max_failures,
            window_s=window_s,
            lockout_s=lockout_s,
            clock=clock,
            name="device auth",
        )

    @property
    def configured(self) -> bool:
        return self._expected is not None

    def _token_ok(self, authorization: str | None) -> bool:
        assert self._expected is not None  # noqa: S101 - checked by caller
        scheme, _, token = (authorization or "").partition(" ")
        token = token.strip()
        if scheme.lower() != "bearer" or not token or len(token) > MAX_TOKEN_LEN:
            # Still burn one comparison so timing does not reveal the early exit.
            hmac.compare_digest(self._expected, "0" * 64)
            return False
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        return hmac.compare_digest(digest, self._expected)

    def check(self, client: str, authorization: str | None) -> AuthDecision:
        if self._expected is None:
            return AuthDecision(503)
        decision = self._throttle.attempt(client, lambda: self._token_ok(authorization))
        if decision.status == 401:
            log.info("device auth: rejected token")
        return decision
