"""The engine host starts its threads (the engine load and the calibration worker) while it
holds its lock, so ``wait_idle`` and the worker's own bookkeeping never see a thread that is
registered but not started."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from api_helpers import SAMPLE, SAMPLE_ID, install_snapshot
from sprinter_api.engine_host import EngineHost, HostOptions
from sprinter_data.settings import DataPaths


def watch_starts(monkeypatch: pytest.MonkeyPatch, host: EngineHost) -> list[tuple[str, bool]]:
    """(thread name, whether the host's lock was held) for every thread the host starts."""
    seen: list[tuple[str, bool]] = []
    real_start = threading.Thread.start

    def start(self: threading.Thread) -> None:
        if self.name.startswith("sprinter-"):
            seen.append((self.name, host._lock.locked()))
        real_start(self)

    monkeypatch.setattr(threading.Thread, "start", start)
    return seen


def test_the_calibration_worker_starts_under_the_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = EngineHost(DataPaths(tmp_path), HostOptions(calibration_debounce_s=3600))
    seen = watch_starts(monkeypatch, host)
    host.outcomes_changed("account")
    assert seen == [("sprinter-calibration", True)]
    worker = host._worker
    assert worker is not None and worker.is_alive()  # started, not only registered
    host.wait_idle(0.05)
    host.stop()
    worker.join(5)
    assert not worker.is_alive()


def test_the_engine_load_starts_under_the_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_snapshot(tmp_path, SAMPLE, SAMPLE_ID)
    host = EngineHost(DataPaths(tmp_path), HostOptions(), warmup=lambda loaded: None)
    seen = watch_starts(monkeypatch, host)
    assert host.check(force=True)
    assert seen[0] == ("sprinter-engine-load", True)
    host.wait_idle(60)
    assert host.state == "ready"
