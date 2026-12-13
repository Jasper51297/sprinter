"""``EngineHost.wait_idle`` against the host's own threads while they start."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from sprinter_api.engine_host import EngineHost, HostOptions
from sprinter_data.settings import DataPaths


def test_wait_idle_never_waits_on_a_worker_that_has_not_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = EngineHost(DataPaths(tmp_path), HostOptions(calibration_debounce_s=3600))
    errors: list[BaseException] = []
    waiters: list[threading.Thread] = []
    real_start = threading.Thread.start

    def waiter() -> None:
        try:
            host.wait_idle(0.05)
        except BaseException as exc:  # recorded and asserted below
            errors.append(exc)

    def start_after_a_waiter(self: threading.Thread) -> None:
        # Another thread calls ``wait_idle`` just before the calibration worker starts: the
        # moment a registered but unstarted thread would be waited on.
        if self.name == "sprinter-calibration":
            thread = threading.Thread(target=waiter)
            waiters.append(thread)
            real_start(thread)
            thread.join(0.3)
        real_start(self)

    monkeypatch.setattr(threading.Thread, "start", start_after_a_waiter)
    host.outcomes_changed("account")
    monkeypatch.undo()
    for thread in waiters:
        thread.join(5)
    assert waiters and not any(t.is_alive() for t in waiters)
    assert errors == []
    # Without an engine the due fit is dropped (it runs in the first request on one), and the
    # worker ends.
    host.wait_idle(5)
    worker = host._worker
    if worker is not None:
        worker.join(5)
    assert host._worker is None and not host._due
