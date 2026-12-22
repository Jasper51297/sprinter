"""One lock for the memory-heavy jobs on a data directory.

The worker's snapshot build and archive compaction (up to about 2.8 GiB each), the line delay
summaries (about 1.1 GiB a day) and the delay-model fits must not run at the same time, or their
peaks add up past the worker's 4 GB. They run in the worker's threads and, for a fit started by
hand (``python -m sprinter_data.delays.line_fit``), in another process. ``HeavyJobLock`` covers
both: re-entrant within a process (a ``threading.RLock``, so a job may call another that takes
the lock too) and exclusive across processes (``fcntl.flock`` on a lock file in the data
directory, ``<data>/runtime/.heavy-jobs.lock``). The kernel drops a dead process's lock with its
file descriptor, so a killed job never leaves the lock taken; a holder that is suspended or
hangs keeps it, so a caller that must not wait for ever gives a ``timeout`` and gets
``HeavyJobBusy``. The lock file is created readable by everyone (it holds nothing) and opened
read-only without following a symbolic link, so a file another user created still serves and a
link planted in its place is refused. Network downloads are not heavy and run outside the lock.
"""

from __future__ import annotations

import fcntl
import os
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import TracebackType
from typing import Final

POLL_S: Final = 1.0
"""While waiting with a ``timeout``, how often another process's lock is tried again."""


class HeavyJobBusy(TimeoutError):
    """The heavy-job lock was still held by another job when the caller's ``timeout`` ran out."""


class HeavyJobLock:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._local = threading.RLock()
        self._depth = 0
        self._fd: int | None = None

    def acquire(self, *, blocking: bool = True, timeout: float | None = None) -> bool:
        """Take the lock: wait for it unless ``blocking`` is False, at most ``timeout`` seconds
        when given. True when taken."""
        deadline = None if timeout is None else time.monotonic() + max(timeout, 0.0)
        if not blocking:
            got = self._local.acquire(blocking=False)
        elif deadline is None:
            got = self._local.acquire()
        else:
            got = self._local.acquire(timeout=max(deadline - time.monotonic(), 0.0))
        if not got:
            return False
        try:
            if self._depth == 0:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                fd = os.open(self.path, os.O_RDONLY | os.O_CREAT | os.O_NOFOLLOW, 0o644)
                try:
                    taken = _flock(fd, blocking, deadline)
                except BaseException:
                    os.close(fd)
                    raise
                if not taken:
                    os.close(fd)
                    self._local.release()
                    return False
                self._fd = fd
        except BaseException:
            self._local.release()
            raise
        self._depth += 1
        return True

    def release(self) -> None:
        """Release one level of the lock; the last level releases the lock file too."""
        self._depth -= 1
        if self._depth == 0 and self._fd is not None:
            fd, self._fd = self._fd, None
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)
        self._local.release()

    def __enter__(self) -> HeavyJobLock:
        self.acquire()
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.release()

    @contextmanager
    def held(self, on_wait: Callable[[], None], *, timeout: float | None = None) -> Iterator[None]:
        """The lock, calling ``on_wait`` first when another holder makes it wait; with
        ``timeout``, ``HeavyJobBusy`` when it is still held after that many seconds."""
        if not self.acquire(blocking=False):
            on_wait()
            if not self.acquire(timeout=timeout):
                raise HeavyJobBusy(f"another heavy job still holds the lock after {timeout:.0f} s")
        try:
            yield
        finally:
            self.release()


def _flock(fd: int, blocking: bool, deadline: float | None) -> bool:
    """``fd``'s exclusive lock: waiting without limit (``blocking``, no ``deadline``), until the
    ``deadline``, or not at all. True when taken."""
    if blocking and deadline is None:
        fcntl.flock(fd, fcntl.LOCK_EX)
        return True
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            if not blocking or deadline is None:
                return False
            left = deadline - time.monotonic()
            if left <= 0:
                return False
            time.sleep(min(POLL_S, left))
