"""Device-token authentication with per-client failure throttling (decision D4).

The phone sends ``Authorization: Bearer <token>``. The server stores only the token's SHA-256
(hex) in ``.env`` and compares digests with ``hmac.compare_digest``. A client (IP as seen after
the trusted proxy, see docs/deploy.md) that fails ``max_failures`` times within ``window_s`` is
locked out for ``lockout_s``; while locked out it gets 429 without its token being evaluated.
If no valid hash is configured (missing, or not 64 hex characters), the API fails closed (503).
``check`` holds a lock, so concurrent requests see consistent failure counts and lockouts.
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
        self._max_failures = max_failures
        self._window_s = window_s
        self._lockout_s = lockout_s
        self._clock = clock
        self._failures: OrderedDict[str, deque[float]] = OrderedDict()
        self._locked_until: dict[str, float] = {}
        self._lock = threading.Lock()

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
        with self._lock:
            return self._check(client, authorization)

    def _check(self, client: str, authorization: str | None) -> AuthDecision:
        now = self._clock()
        locked = self._locked_until.get(client)
        if locked is not None:
            if now < locked:
                return AuthDecision(429, int(locked - now) + 1)
            del self._locked_until[client]
        if self._token_ok(authorization):
            self._failures.pop(client, None)
            return AuthDecision(200)
        return self._fail(client, now)

    def _fail(self, client: str, now: float) -> AuthDecision:
        times = self._failures.pop(client, deque())
        times.append(now)
        while times and now - times[0] > self._window_s:
            times.popleft()
        self._failures[client] = times  # re-insert as most recent
        while len(self._failures) > MAX_TRACKED_CLIENTS:
            self._failures.popitem(last=False)
        if len(times) >= self._max_failures:
            if len(self._locked_until) >= MAX_TRACKED_CLIENTS:
                self._locked_until = {c: t for c, t in self._locked_until.items() if t > now}
            self._locked_until[client] = now + self._lockout_s
            self._failures.pop(client, None)
            log.warning("device auth: client locked out after %d failures", len(times))
            return AuthDecision(429, int(self._lockout_s))
        log.info("device auth: rejected token")
        return AuthDecision(401)
