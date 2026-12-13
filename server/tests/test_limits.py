"""The rate limiter and the failure throttle: keys with open windows are never forgotten, a full
table fails closed where it must, IPv6 clients count per /64, attempts are counted before they
are evaluated, and a proxy uvicorn does not trust is reported once."""

from __future__ import annotations

import logging
import threading

import pytest
from starlette.datastructures import Headers

from sprinter_api import guard
from sprinter_api.auth import FailureThrottle
from sprinter_api.guard import client_of, warn_untrusted_forwarding
from sprinter_api.limits import RateLimiter


def test_a_blocked_key_stays_blocked_however_many_others_come() -> None:
    clock = [0.0]
    limiter = RateLimiter(3, 3600, clock=lambda: clock[0], max_keys=100)
    for _ in range(3):
        assert limiter.hit("2001:db8::/64") is None
    assert limiter.hit("2001:db8::/64") is not None
    for i in range(500):
        limiter.hit(f"198.51.100.{i}")  # fail open: not tracked once the table is full
    assert limiter.hit("2001:db8::/64") is not None  # still blocked within the hour
    clock[0] = 3601
    assert limiter.hit("2001:db8::/64") is None
    assert limiter.hit("fresh") is None  # emptied windows made room


def test_a_full_table_fails_closed_for_sign_up_and_recovery() -> None:
    clock = [0.0]
    limiter = RateLimiter(3, 3600, clock=lambda: clock[0], max_keys=10, fail_closed=True)
    for i in range(10):
        assert limiter.hit(f"a{i}") is None
    assert limiter.hit("newcomer") == 3600  # refused rather than letting a key go
    assert limiter.blocked("newcomer") == 3600
    clock[0] = 3600
    assert limiter.hit("newcomer") is None


def test_the_throttle_keeps_open_windows_and_fails_closed_when_full() -> None:
    clock = [0.0]
    throttle = FailureThrottle(
        max_failures=5, window_s=600, lockout_s=900, clock=lambda: clock[0],
        max_keys=10, fail_closed=True,
    )  # fmt: skip
    for _ in range(4):
        assert throttle.failed("victim") is None
    for i in range(9):
        throttle.failed(f"other{i}")
    assert throttle.failed("newcomer") == 900  # full: refused, and "victim" kept its count
    assert throttle.failed("victim") == 900  # the fifth failure locks it out
    open_throttle = FailureThrottle(max_keys=1, clock=lambda: clock[0])
    assert open_throttle.failed("one") is None
    assert open_throttle.failed("two") is None  # not counted, not refused


def test_attempts_are_counted_before_they_are_evaluated() -> None:
    throttle = FailureThrottle(max_failures=5, window_s=600, lockout_s=900)
    barrier = threading.Barrier(20)
    results: list[int | None] = []
    lock = threading.Lock()

    def attempt() -> None:
        barrier.wait()
        reserved = throttle.reserve("203.0.113.1")
        with lock:
            results.append(reserved)

    threads = [threading.Thread(target=attempt) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count(None) == 5  # only five go ahead, however many arrive at once
    assert throttle.locked("203.0.113.1") is not None
    # A success takes its reservation back.
    fresh = FailureThrottle(max_failures=2, window_s=600, lockout_s=900)
    for _ in range(3):
        assert fresh.reserve("a") is None
        assert fresh.settle("a", True) is None
    assert fresh.reserve("a") is None
    assert fresh.settle("a", False) is None
    assert fresh.reserve("a") is None
    assert fresh.settle("a", False) == 900  # the second failure locks it out


def test_ipv6_clients_count_per_64() -> None:
    def scope(address: str) -> dict[str, object]:
        return {"client": (address, 1)}

    assert client_of(scope("2001:db8:1:2::1")) == client_of(scope("2001:db8:1:2:ffff::9"))
    assert client_of(scope("2001:db8:1:2::1")) == "2001:db8:1:2::/64"
    assert client_of(scope("2001:db8:1:3::1")) != client_of(scope("2001:db8:1:2::1"))
    assert client_of(scope("198.51.100.7")) == "198.51.100.7"
    assert client_of({}) == "unknown"


def test_forwarding_from_an_untrusted_peer_is_reported_once(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    caplog.set_level(logging.WARNING, logger="sprinter.api")
    monkeypatch.setattr(guard, "_untrusted_warned", False)
    trusted = Headers({"x-forwarded-for": "203.0.113.5, 172.18.0.2"})
    warn_untrusted_forwarding({"client": ("203.0.113.5", 1)}, trusted)  # uvicorn used it
    assert "SPRINTER_PROXY_IPS" not in caplog.text
    untrusted = Headers({"x-forwarded-for": "203.0.113.5"})
    for _ in range(3):
        warn_untrusted_forwarding({"client": ("172.18.0.2", 1)}, untrusted)
    assert caplog.text.count("SPRINTER_PROXY_IPS") == 1
    assert "203.0.113.5" not in caplog.text
