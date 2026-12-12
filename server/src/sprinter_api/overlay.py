"""The realtime overlay for searches: read from ``overlay.json`` and judged before each use.

The worker writes ``overlay.json`` (atomically) about once a minute. ``OverlaySource`` reads it
again only when its modification time, size or inode changes, so consecutive searches share one
parsed overlay object (the engine keeps its realtime timetable per overlay object).

The rules are those of the app's overlay client (``web/app/src/data/overlay.ts``):

- **Snapshot.** The overlay is used only when its ``snapshot_id`` is the loaded timetable's;
  otherwise planned times with reason ``mismatch``.
- **Age.** ``as_of`` more than ``MAX_AGE_S`` (10 minutes) before now: planned, ``stale``. More
  than ``MAX_AGE_S`` after now (a clock problem): planned, ``unavailable``. Otherwise ``live``,
  with ``ageS`` = now − ``as_of``, never negative.
- **Read failures.** A missing, unreadable or invalid file: the overlay read before, when it
  still passes the rules above, marked ``notRefreshed: "unavailable"``; without one, planned
  times with reason ``unavailable``.

Nothing here raises: a search never fails because of live data.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from sprinter_contracts.realtime import RealtimeOverlay

MAX_AGE_S = 600
"""An overlay is never used when its ``as_of`` is further than this from now (either way)."""
MAX_OVERLAY_BYTES = 64 * 1024 * 1024
"""A larger file is treated as unreadable."""

log = logging.getLogger("sprinter.overlay")


@dataclass(frozen=True, slots=True, eq=False)
class OverlayPick:
    """The overlay a search should use (None: planned times) and the status to report."""

    overlay: RealtimeOverlay | None
    status: dict[str, Any]
    """A ``RealtimeStatus`` (camelCase JSON)."""


def planned(reason: str) -> OverlayPick:
    return OverlayPick(None, {"kind": "planned", "reason": reason})


def judge(
    overlay: RealtimeOverlay, snapshot_id: str, now: int, not_refreshed: str | None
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
    """Reads ``path`` when it changes and picks the overlay for each search. Thread-safe."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()
        self._key: tuple[int, int, int] | None = None
        self._held: RealtimeOverlay | None = None
        self._failed = False

    def _refresh(self) -> None:
        try:
            st = self._path.stat()
        except OSError:
            self._key = None
            self._failed = True
            return
        key = (st.st_mtime_ns, st.st_size, st.st_ino)
        if key == self._key:
            return
        self._key = key
        try:
            if st.st_size > MAX_OVERLAY_BYTES:
                raise ValueError("overlay file too large")
            overlay = RealtimeOverlay.model_validate_json(self._path.read_bytes())
        except (OSError, ValueError, ValidationError) as exc:
            if not self._failed:
                log.warning("realtime overlay not usable (%s)", type(exc).__name__)
            self._failed = True
            return
        self._held = overlay
        self._failed = False

    def latest(self) -> RealtimeOverlay | None:
        """The newest overlay read successfully (whether or not it is usable now)."""
        with self._lock:
            self._refresh()
            return self._held

    def pick(self, snapshot_id: str, now: int) -> OverlayPick:
        with self._lock:
            self._refresh()
            held, failed = self._held, self._failed
        if not failed and held is not None:
            return judge(held, snapshot_id, now, None)
        if held is not None:
            pick = judge(held, snapshot_id, now, "unavailable")
            if pick.overlay is not None:
                return pick
        return planned("unavailable")
