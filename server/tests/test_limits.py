"""The rate limiter and the failure throttle: keys with open windows are never forgotten, a full
table fails closed where it must, IPv6 clients count per /64, attempts are counted before they
are evaluated, and a proxy uvicorn does not trust is reported once."""

from __future__ import annotations

import logging
import threading

import pytest
from starlette.datastructures import Headers

from sprinter_api import guard
from sprinter_api.auth import FailureThrottle, Reservation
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
    results: list[object] = []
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
    assert sum(isinstance(r, Reservation) for r in results) == 5  # only five go ahead
    assert throttle.locked("203.0.113.1") is not None
    # A success takes its reservation back.
    fresh = FailureThrottle(max_failures=2, window_s=600, lockout_s=900)
    for _ in range(3):
        held = fresh.reserve("a")
        assert isinstance(held, Reservation) and fresh.settle(held, True) is None
    held = fresh.reserve("a")
    assert isinstance(held, Reservation) and fresh.settle(held, False) is None
    held = fresh.reserve("a")
    assert isinstance(held, Reservation)
    assert fresh.settle(held, False) == 900  # the second failure locks it out


def test_a_refund_takes_back_exactly_its_own_reservation() -> None:
    clock = [0.0]
    throttle = FailureThrottle(max_failures=5, window_s=600, clock=lambda: clock[0])
    first = throttle.reserve("a")
    clock[0] = 1.0
    second = throttle.reserve("a")
    assert isinstance(first, Reservation) and isinstance(second, Reservation)
    throttle.settle(second, False)  # the later one failed
    throttle.refund(first)  # the earlier one was never tried
    assert [t for t, _ in throttle._failures["a"]] == [1.0]  # the failure stays, not the refund
    throttle.refund(first)  # twice changes nothing
    assert len(throttle._failures["a"]) == 1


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


# ---- the IPv6 /48 tier of the limiters that fail closed -------------------------------------


def test_a_slash_64_key_is_also_counted_under_its_slash_48() -> None:
    from sprinter_api.auth import WIDE_FACTOR, wider

    assert wider("2001:db8:1:2::/64") == "2001:db8:1::/48"
    assert wider("198.51.100.7") is None and wider("unknown") is None
    limiter = RateLimiter(2, 3600, clock=lambda: 0.0, fail_closed=True, max_keys=50, wide=True)
    allowed = 0
    for i in range(20):  # one /48, many /64s, two requests each
        for _ in range(2):
            allowed += limiter.hit(f"2001:db8:1:{i:x}::/64") is None
    assert allowed == 2 * WIDE_FACTOR  # the /48 got four /64s' worth
    assert len(limiter._hits) == WIDE_FACTOR  # so it cannot fill the table with its /64s
    assert limiter.hit("2001:db8:2:1::/64") is None  # another /48
    assert limiter.hit("198.51.100.7") is None  # IPv4: per address only


def test_failures_of_many_slash_64s_lock_their_slash_48_out() -> None:
    from sprinter_api.auth import WIDE_FACTOR

    throttle = FailureThrottle(clock=lambda: 0.0, fail_closed=True, max_keys=50, wide=True)
    for i in range(WIDE_FACTOR):  # four /64s, five failures each: the /48's twenty
        key = f"2001:db8:1:{i:x}::/64"
        for _ in range(5):
            held = throttle.reserve(key)
            if isinstance(held, Reservation):
                throttle.settle(held, False)
    assert throttle.locked("2001:db8:1:ff::/64") is not None  # a fresh /64 of that /48
    assert isinstance(throttle.reserve("2001:db8:1:fe::/64"), int)
    assert isinstance(throttle.reserve("2001:db8:2:1::/64"), Reservation)  # another /48
    # A success gives back only that attempt to the /48, never its other failures.
    other = FailureThrottle(clock=lambda: 0.0, wide=True)
    for _ in range(3):
        held = other.reserve("2001:db8:9:1::/64")
        assert isinstance(held, Reservation)
        other.settle(held, False)
    held = other.reserve("2001:db8:9:2::/64")
    assert isinstance(held, Reservation)
    other.settle(held, True)
    assert other._wide is not None and len(other._wide._failures["2001:db8:9::/48"]) == 3


def test_a_full_fail_closed_table_takes_little_memory() -> None:
    import tracemalloc

    from sprinter_api.limits import FAIL_CLOSED_KEYS

    tracemalloc.start()
    limiter = RateLimiter(10, 3600, fail_closed=True, max_keys=FAIL_CLOSED_KEYS)
    for i in range(FAIL_CLOSED_KEYS):
        limiter.hit(f"198.{i // 65536}.{i // 256 % 256}.{i % 256}")
    used = tracemalloc.get_traced_memory()[0]
    tracemalloc.stop()
    assert used < 10 * 2**20  # a list per key, not a deque (about 22 MiB)


def test_near_the_servers_ns_limit_only_light_accounts_get_a_call() -> None:
    from sprinter_api.limits import NsBudget

    clock = [0.0]
    budget = NsBudget(
        RateLimiter(20, 60, clock=lambda: clock[0]), RateLimiter(10, 60, clock=lambda: clock[0])
    )
    assert [budget.spend("heavy") for _ in range(10)] == [None] * 10
    assert budget.spend("heavy") is not None  # its own ten a minute
    assert [budget.spend("busy") for _ in range(5)] == [None] * 5  # 15 of 20: 75 % spent
    assert budget.spend("busy") is not None  # five calls already: it waits
    light = [budget.spend("light") for _ in range(4)]
    assert light[:3] == [None] * 3 and light[3] is not None  # fewer than three: it gets them
    assert [budget.spend("new") for _ in range(2)] == [None, None]  # 20 of 20
    assert budget.spend("other") is not None  # the server's minute is spent
    clock[0] += 61
    assert budget.spend("heavy") is None  # a new minute


def test_lockout_and_full_table_warnings_come_once_a_minute_with_a_count(
    caplog: pytest.LogCaptureFixture,
) -> None:
    clock = [0.0]
    throttle = FailureThrottle(max_failures=1, clock=lambda: clock[0], name="test")
    with caplog.at_level(logging.WARNING, logger="sprinter.auth"):
        for i in range(500):  # 500 addresses locked out within a minute
            throttle.failed(f"198.51.{i // 256}.{i % 256}")
        clock[0] = 61.0
        throttle.failed("203.0.113.1")
        limiter = RateLimiter(1, 60, clock=lambda: clock[0], fail_closed=True, max_keys=1)
        for i in range(300):
            limiter.hit(f"10.0.{i // 256}.{i % 256}")
    lines = [r.getMessage() for r in caplog.records]
    assert lines == [
        "test: keys locked out (1 since the previous line)",
        "test: keys locked out (500 since the previous line)",
        "rate limit: table full, new keys refused (1 since the previous line)",
    ]
