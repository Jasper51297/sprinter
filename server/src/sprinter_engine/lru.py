"""A bounded map that keeps the most recently used entries.

The engine caches work per profile (path choices, movement tables, calibration tables, validated
profiles). Profiles come from requests, so these caches hold at most ``PROFILE_CACHE_SIZE``
profiles and drop the least recently used one beyond that.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Hashable

PROFILE_CACHE_SIZE = 32


class Lru[K: Hashable, V]:
    """At most ``size`` entries; reading or writing an entry makes it the most recently used."""

    def __init__(self, size: int = PROFILE_CACHE_SIZE) -> None:
        if size < 1:
            raise ValueError("an Lru holds at least one entry")
        self._size = size
        self._items: OrderedDict[K, V] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: K) -> V | None:
        """The value for ``key``, or None when it is not (or no longer) held."""
        with self._lock:
            if key not in self._items:
                return None
            self._items.move_to_end(key)
            return self._items[key]

    def put(self, key: K, value: V) -> None:
        with self._lock:
            self._items[key] = value
            self._items.move_to_end(key)
            while len(self._items) > self._size:
                self._items.popitem(last=False)

    def __len__(self) -> int:
        return len(self._items)

    def __contains__(self, key: object) -> bool:
        return key in self._items
