"""One realtime cycle: poll both feeds, decode, archive changes, publish the overlay file.

The worker calls ``poll_once`` every minute. The overlay is written atomically to
``<runtime>/overlay.json`` and served by the API from there, so the API never talks to OVapi.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from pathlib import Path

from sprinter_contracts.realtime import RealtimeOverlay

from .archive import RealtimeArchive
from .decode import FeedDecodeError, decode_feed
from .overlay import FeedSnapshot, SnapshotIndex, build_overlay
from .poller import FeedPoller

log = logging.getLogger("sprinter.realtime")
# Rail-specific feed last, so its richer data (tracks) wins if a trip appears in both.
FEED_ORDER = ("tripUpdates", "trainUpdates")
STALE_AFTER_S = 15 * 60


def write_json_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


class RealtimeService:
    def __init__(
        self,
        poller: FeedPoller,
        archive: RealtimeArchive,
        overlay_path: Path,
        *,
        flush_every_s: float = 900.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.poller = poller
        self.archive = archive
        self.overlay_path = overlay_path
        self.index: SnapshotIndex | None = None
        self.latest: dict[str, FeedSnapshot] = {}
        self._flush_every_s = flush_every_s
        self._clock = clock
        self._last_flush = clock()

    def set_index(self, index: SnapshotIndex) -> None:
        self.index = index

    async def poll_once(self) -> RealtimeOverlay | None:
        changed = False
        for name in FEED_ORDER:
            if name not in self.poller.feeds:
                continue
            result = await self.poller.fetch(name)
            if result.status != "new" or result.body is None:
                continue
            try:
                feed = decode_feed(result.body)
            except FeedDecodeError:
                log.warning("OVapi %s: undecodable payload ignored", name)
                continue
            fetched_at = int(result.fetched_at or self._clock())
            self.latest[name] = FeedSnapshot(name, feed, fetched_at)
            self.archive.record(name, feed, fetched_at)
            changed = True

        now = self._clock()
        if now - self._last_flush >= self._flush_every_s:
            self.archive.flush()
            self._last_flush = now

        # Drop feeds we have not heard from in a while rather than serve stale delays.
        for name in [n for n, s in self.latest.items() if now - s.fetched_at > STALE_AFTER_S]:
            del self.latest[name]
            changed = True

        if not changed or self.index is None:
            return None
        feeds = [self.latest[n] for n in FEED_ORDER if n in self.latest]
        overlay = build_overlay(self.index, feeds, as_of=int(now))
        write_json_atomic(
            self.overlay_path,
            json.dumps(overlay.model_dump(mode="json"), separators=(",", ":"), sort_keys=True),
        )
        return overlay

    def close(self) -> None:
        self.archive.flush()
