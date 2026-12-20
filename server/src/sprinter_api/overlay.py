"""The realtime overlay for searches: read from ``overlay.arrow`` and judged before each use.

The worker writes ``overlay.arrow`` (atomically) about once a minute. Only the engine host's
background refresh reads it (``refresh``), and only when its modification time, size or inode
changes; it reads the file straight into columns (``sprinter_data.realtime.overlay_file``).
Searches never read the file: they get the overlay *published* on the engine in service, the
newest one whose realtime timetable the host has built there, so consecutive searches share one
overlay object and its timetable.

Before each search the published overlay is judged by these rules:

- **Snapshot.** When the newest overlay read belongs to another snapshot than the loaded
  timetable, planned times with reason ``mismatch``; likewise a published overlay of another
  snapshot.
- **Age.** ``as_of`` more than ``MAX_AGE_S`` (10 minutes) before now: planned, ``stale``. More
  than ``MAX_AGE_S`` after now (a clock problem): planned, ``unavailable``. Otherwise ``live``,
  with ``ageS`` = now − ``as_of``, never negative.
- **Failures.** A missing, unreadable or invalid file, or one whose realtime timetable could not
  be built (``failed``): the overlay published before, when it still passes the rules above,
  marked ``notRefreshed: "unavailable"``; without one, planned times with reason
  ``unavailable``. Without a published overlay (none read yet, or its timetable still being
  built): planned times, ``unavailable``.

Nothing here raises: a search never fails because of live data.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sprinter_data.realtime.overlay_file import MAX_OVERLAY_BYTES, read_overlay
from sprinter_engine.realtime.overlay import OverlayColumns
from sprinter_engine.search.timetable import Timetable

MAX_AGE_S = 600
"""An overlay is never used when its ``as_of`` is further than this from now (either way)."""
__all__ = ["MAX_AGE_S", "MAX_OVERLAY_BYTES", "OverlayPick", "OverlaySource", "judge", "planned"]

log = logging.getLogger("sprinter.overlay")


@dataclass(frozen=True, slots=True, eq=False)
class OverlayPick:
    """The overlay a search should use (None: planned times) and the status to report."""

    overlay: OverlayColumns | None
    status: dict[str, Any]
    """A ``RealtimeStatus`` (camelCase JSON)."""
    timetable: Timetable | None = None
    """The overlay's realtime timetable, when the caller added it: a search that keeps the pick
    keeps the timetable alive."""


def planned(reason: str) -> OverlayPick:
    return OverlayPick(None, {"kind": "planned", "reason": reason})


def judge(
    overlay: OverlayColumns, snapshot_id: str, now: int, not_refreshed: str | None
) -> OverlayPick:
    """Is ``overlay`` usable for a search on ``snapshot_id`` at ``now``?"""
    if overlay.snapshot_id != snapshot_id:
        return planned("mismatch")
    age = now - overlay.as_of
    if age > MAX_AGE_S:
        return planned("stale")
    if age < -MAX_AGE_S:
        return planned("unavailable")  # the clocks disagree
    return OverlayPick(
        overlay,
        {"kind": "live", "asOf": overlay.as_of, "ageS": max(0, age), "notRefreshed": not_refreshed},
    )


class OverlaySource:
    """Reads ``path`` when it changes (``refresh``, the engine host's background thread only)
    and judges the published overlay for each search (``pick``). Thread-safe."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()
        self._key: tuple[int, int, int] | None = None
        self._held: OverlayColumns | None = None
        self._failed = False

    def refresh(self) -> OverlayColumns | None:
        """Read the file when it changed since the last read; the newest overlay read
        successfully (None when there is none). A file that cannot be read or does not meet
        the contract (any exception while reading it) counts as a failure (``pick``), keeps the
        overlay read before, and is not read again until it changes."""
        try:
            st = self._path.stat()
        except OSError:
            with self._lock:
                self._key = None
                self._failed = True
                return self._held
        key = (st.st_mtime_ns, st.st_size, st.st_ino)
        with self._lock:
            if key == self._key:
                return self._held
            self._key = key
        try:
            overlay = read_overlay(self._path)
        except Exception as exc:  # any reader error (pyarrow's, MemoryError too) is a failed read
            with self._lock:
                if not self._failed:
                    log.warning("realtime overlay not usable (%s)", type(exc).__name__)
                self._failed = True
                return self._held
        with self._lock:
            self._held = overlay
            self._failed = False
            return overlay

    def failed(self, overlay: OverlayColumns) -> None:
        """``overlay``'s realtime timetable could not be built: searches keep the overlay
        published before, as for a file that cannot be read."""
        with self._lock:
            if overlay is self._held:
                self._failed = True

    def latest(self) -> OverlayColumns | None:
        """The newest overlay read successfully (whether or not it is usable now)."""
        with self._lock:
            return self._held

    def pick(self, published: OverlayColumns | None, snapshot_id: str, now: int) -> OverlayPick:
        """What a search on ``snapshot_id`` at ``now`` uses, given the overlay ``published`` on
        the engine in service."""
        with self._lock:
            held, failed = self._held, self._failed
        if not failed and held is not None and held.snapshot_id != snapshot_id:
            return planned("mismatch")
        if published is None:
            return planned("unavailable")
        if not failed:
            return judge(published, snapshot_id, now, None)
        pick = judge(published, snapshot_id, now, "unavailable")
        return pick if pick.overlay is not None else planned("unavailable")
