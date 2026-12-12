"""Looking up and integrating the empirical arrival-delay histograms of the DelayModel
(docs/risk-model.md). Entries are pooled hierarchically; the engine takes the most specific one
with enough samples: series+station+bucket → station+bucket → station → global.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from sprinter_contracts.delay_model import DelayEntry, DelayModel

from ..jsmath import num_str
from ..time_ams import TimeBucket
from .normal import normal_cdf

MIN_SAMPLES = 30
"""A specific entry is used only with at least this many samples; the global entry, the last
resort, needs only one."""

MINUTE_S = 60
"""Delays are recorded in whole minutes."""

_DIGITS = re.compile(r"[0-9]+")


@dataclass(frozen=True, slots=True)
class DelayKey:
    series: str | None
    station: str | None
    bucket: TimeBucket


def series_of(train_number: str | None) -> str | None:
    """Train series: 3567 → '3500', 28527 → '28500'; None for a missing or non-numeric number."""
    if train_number is None or _DIGITS.fullmatch(train_number) is None:
        return None
    return num_str(math.floor(float(train_number) / 100) * 100)


def _key(level: str, series: str | None, station: str | None, bucket: str | None) -> str:
    return f"{level}|{series or ''}|{station or ''}|{bucket or ''}"


class DelayIndex:
    def __init__(self, model: DelayModel) -> None:
        self.model = model
        self._entries: dict[str, DelayEntry] = {}
        for e in model.entries:
            self._entries[_key(str(e.level), e.series, e.station, e.bucket)] = e
        self._cache: dict[int, list[tuple[float, float]]] = {}

    def _usable(self, key: str) -> DelayEntry | None:
        entry = self._entries.get(key)
        return entry if entry is not None and entry.n >= MIN_SAMPLES else None

    def select(self, key: DelayKey) -> DelayEntry | None:
        """The most specific entry with enough samples, else the global entry, else None."""
        series, station, bucket = key.series, key.station, key.bucket
        if series is not None and station is not None:
            found = self._usable(_key("series_station_bucket", series, station, bucket))
            if found is not None:
                return found
        if station is not None:
            found = self._usable(_key("station_bucket", None, station, bucket)) or self._usable(
                _key("station", None, station, None)
            )
            if found is not None:
                return found
        glob = self._entries.get(_key("global", None, None, None))
        return glob if glob is not None and glob.n > 0 else None

    def platform_change(self, key: DelayKey) -> float | None:
        """Share of arrivals at this station (and bucket) on another platform than planned."""
        if key.station is None:
            return None
        for entry in (
            self._usable(_key("station_bucket", None, key.station, key.bucket)),
            self._usable(_key("station", None, key.station, None)),
        ):
            if entry is not None and entry.p_platform_change is not None:
                return entry.p_platform_change
        return None

    def values(self, entry: DelayEntry) -> list[tuple[float, float]]:
        """The histogram as whole-minute values: (delay in seconds, probability), each bin's
        share spread evenly over the whole minutes it covers. Cached per entry."""
        cached = self._cache.get(id(entry))
        if cached is None:
            edges = self.model.bin_edges_s
            out: list[tuple[float, float]] = []
            for b, count in enumerate(entry.arrival_delay_counts):
                lo = edges[b]
                hi = edges[b + 1]
                minutes: list[float] = []
                v = lo
                while v < hi:
                    minutes.append(v)
                    v += MINUTE_S
                if count > 0:
                    for m in minutes:
                        out.append((m, count / entry.n / len(minutes)))
            cached = out
            self._cache[id(entry)] = cached
        return cached

    def p_make(self, entry: DelayEntry, slack_s: float, sigma_s: float) -> float:
        """P(D + E ≤ slack), clamped to [0, 1]: D the inbound delay in whole minutes;
        E ~ N(0, sigma_s²)."""
        p = 0.0
        for delay, weight in self.values(entry):
            p += weight * normal_cdf((slack_s - delay) / sigma_s)
        return min(1, max(0, p))

    def delay_variance(self, entry: DelayEntry) -> float:
        """Variance of D, to tell whether delay or model error dominates."""
        mean = 0.0
        second = 0.0
        for delay, weight in self.values(entry):
            mean += weight * delay
            second += weight * delay * delay
        return second - mean * mean
