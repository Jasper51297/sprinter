"""The heavy-job lock: re-entrant within a process, exclusive across processes (flock)."""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path

from sprinter_data.heavy_lock import HeavyJobLock

_HOLD = """
import sys, time
from pathlib import Path
from sprinter_data.heavy_lock import HeavyJobLock
lock = HeavyJobLock(Path(sys.argv[1]))
lock.acquire()
print("held", flush=True)
time.sleep(60)
"""


def test_reentrant_in_one_instance_exclusive_between_two(tmp_path: Path) -> None:
    path = tmp_path / "runtime" / ".heavy-jobs.lock"
    worker, fit = HeavyJobLock(path), HeavyJobLock(path)
    with worker:
        with worker:  # a job calling another job: no deadlock
            assert not fit.acquire(blocking=False)
        assert not fit.acquire(blocking=False)  # still held one level up
    assert fit.acquire(blocking=False)
    assert not worker.acquire(blocking=False)
    fit.release()
    assert worker.acquire(blocking=False)
    worker.release()


def test_threads_of_one_process_wait_for_each_other(tmp_path: Path) -> None:
    lock = HeavyJobLock(tmp_path / "lock")
    events: list[str] = []
    started = threading.Event()

    def job(name: str, hold_s: float) -> None:
        with lock:
            events.append(f"{name} start")
            started.set()
            time.sleep(hold_s)
            events.append(f"{name} end")

    first = threading.Thread(target=job, args=("first", 0.3))
    first.start()
    assert started.wait(5)
    second = threading.Thread(target=job, args=("second", 0))
    second.start()
    for t in (first, second):
        t.join(5)
    assert events == ["first start", "first end", "second start", "second end"]


def test_another_process_holds_it_until_it_ends(tmp_path: Path) -> None:
    """A fit started by hand in another process and the worker exclude each other; the kernel
    drops the lock of a process that dies (no stale lock after a kill)."""
    path = tmp_path / "lock"
    holder = subprocess.Popen(  # noqa: S603  (this interpreter, the test's own script)
        [sys.executable, "-c", _HOLD, str(path)], stdout=subprocess.PIPE, text=True
    )
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
        lock = HeavyJobLock(path)
        waited: list[bool] = []
        assert not lock.acquire(blocking=False)
        holder.kill()
        holder.wait(10)
        with lock.held(lambda: waited.append(True)):
            pass
        assert waited in ([], [True])  # taken at once once the holder is gone
    finally:
        holder.kill()
        holder.wait(10)


def test_held_says_when_it_waits(tmp_path: Path) -> None:
    path = tmp_path / "lock"
    other = HeavyJobLock(path)
    other.acquire()
    told: list[str] = []
    done = threading.Event()

    def fit() -> None:
        with HeavyJobLock(path).held(lambda: told.append("waiting")):
            done.set()

    thread = threading.Thread(target=fit)
    thread.start()
    time.sleep(0.2)
    assert told == ["waiting"] and not done.is_set()
    other.release()
    thread.join(5)
    assert done.is_set()
    quiet: list[str] = []
    with HeavyJobLock(path).held(lambda: quiet.append("waiting")):
        assert quiet == []  # free: no message
