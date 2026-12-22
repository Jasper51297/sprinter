"""One lock for the memory-heavy jobs on a data directory.

The worker's snapshot build and archive compaction (up to about 2.8 GiB each), the line delay
summaries (about 1.1 GiB a day) and the delay-model fits must not run at the same time, or their
peaks add up past the worker's 4 GB. They run in the worker's threads and, for a fit started by
hand (``python -m sprinter_data.delays.line_fit``), in another process. ``HeavyJobLock`` covers
both: re-entrant within a process (a ``threading.RLock``, so a job may call another that takes
the lock too) and exclusive across processes (``fcntl.flock`` on a lock file in the data
directory, ``<data>/runtime/.heavy-jobs.lock``). The kernel drops a dead process's lock with its
file descriptor, so a killed job never leaves the lock taken. Network downloads are not heavy
and run outside the lock.
"""

from __future__ import annotations

import fcntl
import os
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import TracebackType


class HeavyJobLock:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._local = threading.RLock()
        self._depth = 0
        self._fd: int | None = None

    def acquire(self, *, blocking: bool = True) -> bool:
        """Take the lock (waiting for it unless ``blocking`` is False). True when taken."""
        if not self._local.acquire(blocking=blocking):
            return False
        try:
            if self._depth == 0:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
                except BaseException:
                    os.close(fd)
                    raise
                self._fd = fd
        except BlockingIOError:
            self._local.release()
            return False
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
    def held(self, on_wait: Callable[[], None]) -> Iterator[None]:
        """The lock, calling ``on_wait`` first when another holder makes it wait."""
        if not self.acquire(blocking=False):
            on_wait()
            self.acquire()
        try:
            yield
        finally:
            self.release()
