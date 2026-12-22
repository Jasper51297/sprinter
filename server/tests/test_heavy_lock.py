"""The heavy-job lock: re-entrant within a process, exclusive across processes (flock)."""

from __future__ import annotations

import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from sprinter_data.heavy_lock import HeavyJobBusy, HeavyJobLock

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


def test_a_timeout_gives_up_while_another_holds_it(tmp_path: Path) -> None:
    """A suspended or hung holder (e.g. a fit started by hand, then stopped) cannot make a caller
    with a ``timeout`` wait for ever."""
    path = tmp_path / "lock"
    other = HeavyJobLock(path)
    other.acquire()
    lock = HeavyJobLock(path)
    started = time.monotonic()
    assert not lock.acquire(timeout=0.3)
    assert 0.25 <= time.monotonic() - started < 5
    told: list[str] = []
    with pytest.raises(HeavyJobBusy):
        with lock.held(lambda: told.append("waiting"), timeout=0.2):
            pass
    assert told == ["waiting"]
    other.release()
    with lock.held(lambda: told.append("again"), timeout=0.2):
        pass
    assert told == ["waiting"]  # free: taken at once, nothing said


def test_a_timeout_also_bounds_the_wait_for_another_thread(tmp_path: Path) -> None:
    lock = HeavyJobLock(tmp_path / "lock")
    taken, release = threading.Event(), threading.Event()

    def holder() -> None:
        with lock:
            taken.set()
            release.wait(5)

    thread = threading.Thread(target=holder)
    thread.start()
    assert taken.wait(5)
    assert not lock.acquire(timeout=0.2)
    release.set()
    thread.join(5)
    assert lock.acquire(timeout=1)
    lock.release()


def test_the_lock_file_is_readable_by_all_and_opened_read_only(tmp_path: Path) -> None:
    """A lock file another user created (read-only to this one) still serves: the lock opens it
    read-only, and creates it readable by everyone."""
    path = tmp_path / "runtime" / ".heavy-jobs.lock"
    with HeavyJobLock(path):
        assert stat.S_IMODE(path.stat().st_mode) & 0o644 == 0o644
    path.chmod(0o444)
    with HeavyJobLock(path):
        pass


def test_a_symbolic_link_in_place_of_the_lock_file_is_refused(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere"
    target.write_text("", encoding="utf-8")
    path = tmp_path / "lock"
    path.symlink_to(target)
    lock = HeavyJobLock(path)
    with pytest.raises(OSError):
        lock.acquire()
    path.unlink()
    with lock:
        pass
