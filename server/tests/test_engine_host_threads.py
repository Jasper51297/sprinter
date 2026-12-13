"""``EngineHost.wait_idle`` against the host's own threads and timers while they start."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from sprinter_api.engine_host import EngineHost, HostOptions
from sprinter_data.settings import DataPaths


def test_wait_idle_never_joins_a_timer_that_has_not_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = EngineHost(DataPaths(tmp_path), HostOptions())
    errors: list[BaseException] = []
    waiters: list[threading.Thread] = []
    real_start = threading.Timer.start

    def waiter() -> None:
        try:
            host.wait_idle(0.05)
        except BaseException as exc:  # recorded and asserted below
            errors.append(exc)

    def start_after_a_waiter(self: threading.Timer) -> None:
        # Another thread calls ``wait_idle`` just before the timer starts: the moment a
        # registered but unstarted timer would be joined.
        thread = threading.Thread(target=waiter)
        waiters.append(thread)
        thread.start()
        thread.join(0.3)
        real_start(self)

    monkeypatch.setattr(threading.Timer, "start", start_after_a_waiter)
    host._schedule_calibration(3600)
    monkeypatch.undo()
    for thread in waiters:
        thread.join(5)
    timer = host._cal_timer
    assert timer is not None
    timer.cancel()
    assert waiters and not any(t.is_alive() for t in waiters)
    assert errors == []
