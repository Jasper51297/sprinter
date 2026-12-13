"""Failure throttling, and the device token that claims the first admin account (decision D17).

``FailureThrottle`` counts failed attempts per key (a client address, or an account): a key that
fails ``max_failures`` times within ``window_s`` is locked out for ``lockout_s``; while locked
out it gets 429 without its attempt being evaluated. At most ``MAX_TRACKED_CLIENTS`` keys are
remembered (least recently failed dropped). It holds a lock, so concurrent requests see
consistent counts and lockouts. The passkey sign-in, the recovery routes and the device token
each use one.

``DeviceAuth`` checks ``Authorization: Bearer <token>`` on the claim routes only. The server
stores only the token's SHA-256 (hex) in ``.env`` and compares digests with
``hmac.compare_digest``, throttled per client (IP as seen after the trusted proxy, see
docs/deploy.md). If no valid hash is configured (missing, or not 64 hex characters), the claim
fails closed (503).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass

log = logging.getLogger("sprinter.auth")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
MAX_TOKEN_LEN = 512
MAX_TRACKED_CLIENTS = 10_000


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
    ) -> None:
        self._max_failures = max_failures
        self._window_s = window_s
        self._lockout_s = lockout_s
        self._clock = clock
        self._name = name
        self._fail_closed = fail_closed
        self._max_keys = max_keys
        self._failures: OrderedDict[str, deque[float]] = OrderedDict()
        self._locked_until: dict[str, float] = {}
        self._lock = threading.Lock()

    def locked(self, key: str) -> int | None:
        """Seconds until ``key`` may try again; None when it is not locked out."""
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

    def _times(self, key: str, now: float) -> deque[float] | None:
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
            times = deque()
            self._failures[key] = times
        self._failures.move_to_end(key)
        while times and now - times[0] > self._window_s:
            times.popleft()
        return times

    def _lock_out(self, key: str, now: float, failures: int) -> int:
        if len(self._locked_until) >= MAX_TRACKED_CLIENTS:
            self._locked_until = {c: t for c, t in self._locked_until.items() if t > now}
        self._locked_until[key] = now + self._lockout_s
        self._failures.pop(key, None)
        log.warning("%s: locked out after %d failures", self._name, failures)
        return int(self._lockout_s)

    def succeeded(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)

    def failed(self, key: str) -> int | None:
        """Count a failure; the lockout in seconds when this one locks ``key`` out."""
        with self._lock:
            return self._fail(key, self._clock())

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
        until ``key`` may try again (locked out, or out of attempts)."""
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
        failures); a failure stays counted, and locks the key out when it was the last one
        allowed (the lockout in seconds)."""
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
