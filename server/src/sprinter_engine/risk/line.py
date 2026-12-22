"""Looking up and integrating the line delay model: arrival-delay histograms per metro, tram and
bus line (docs/risk-model.md, decision R5).

The model is held as columns (``LineDelayColumns``: one row per entry, keyed by
``level|mode|line|stop|bucket``), never as one Python object per entry: a national model holds
hundreds of thousands of entries. ``LineDelayIndex`` is built once per model and shared by every
risk model that uses it.

An entry's delays are seconds, so a bin's share is spread evenly over the whole bin (a uniform
density between its edges), and the chance is integrated exactly per bin.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from ..columns import SortedIndex, StringColumn, readonly
from ..time_ams import TimeBucket
from .normal import normal_cdf

LINE_LEVELS = ("line_stop_bucket", "line_stop", "line_bucket", "line")
"""The levels, most specific first."""
LINE_MODES = frozenset({"metro", "tram", "bus"})
"""Modes whose inbound trips look up the line delay model."""

_SQRT_2PI = math.sqrt(2 * math.pi)


def line_key(level: str, mode: str, line: str, stop: str | None, bucket: str | None) -> str:
    """An entry's key in ``LineDelayColumns.key``."""
    return f"{level}|{mode}|{line}|{stop or ''}|{bucket or ''}"


def line_of(realtime_trip_id: str | None) -> str | None:
    """The line of a GTFS-NL ``realtime_trip_id``: its operator and line, the first two
    ``:``-separated parts (``GVB:6:35032`` → ``GVB:6``). None for a missing id, one with fewer
    than three parts or an empty part, and rail's ``IFF:`` ids (rail has its own model)."""
    if realtime_trip_id is None:
        return None
    parts = realtime_trip_id.split(":")
    if len(parts) < 3 or not parts[0] or not parts[1] or parts[0] == "IFF":
        return None
    return f"{parts[0]}:{parts[1]}"


@dataclass(frozen=True, slots=True, eq=False)
class LineDelayColumns:
    """The line delay model's entries as columns, one row per entry."""

    built_at: int
    bin_edges_s: tuple[int, ...]
    key: StringColumn
    """``line_key`` of each row, distinct."""
    n: npt.NDArray[np.int64]
    counts: npt.NDArray[np.int32]
    """Shape (rows, bins): arrivals per bin."""

    def __post_init__(self) -> None:
        object.__setattr__(self, "n", readonly(self.n, np.int64))
        object.__setattr__(self, "counts", readonly(self.counts, np.int32))
        rows = len(self.key)
        bins = len(self.bin_edges_s) - 1
        if self.n.shape != (rows,) or self.counts.shape != (rows, bins):
            raise ValueError("line delay columns differ in length")

    def __len__(self) -> int:
        return len(self.key)


@dataclass(frozen=True, slots=True)
class LineEntry:
    """The entry a transfer uses: its row, level, sample count and time bucket."""

    row: int
    level: str
    n: int
    bucket: TimeBucket | None


class LineDelayIndex:
    """Lookups in a ``LineDelayColumns``; immutable, so one index serves every risk model."""

    __slots__ = ("_hi", "_index", "_lo", "columns", "min_samples")

    def __init__(self, columns: LineDelayColumns, *, min_samples: int) -> None:
        self.columns = columns
        self.min_samples = min_samples
        self._index = SortedIndex(columns.key)
        edges = np.asarray(columns.bin_edges_s, dtype=np.float64)
        self._lo = edges[:-1]
        self._hi = edges[1:]

    def _usable(
        self, level: str, mode: str, line: str, stop: str | None, bucket: str | None
    ) -> int:
        row = self._index.get(line_key(level, mode, line, stop, bucket))
        if row is None or int(self.columns.n[row]) < self.min_samples:
            return -1
        return row

    def select(
        self, mode: str, line: str | None, stop: str | None, bucket: TimeBucket
    ) -> LineEntry | None:
        """The most specific entry of this line with at least ``min_samples`` arrivals:
        line+stop+bucket → line+stop → line+bucket → line. None without one: there is no
        fallback to other lines or modes."""
        if line is None or mode not in LINE_MODES:
            return None
        tries: list[tuple[str, str | None, TimeBucket | None]] = []
        if stop is not None:
            tries += [("line_stop_bucket", stop, bucket), ("line_stop", stop, None)]
        tries += [("line_bucket", None, bucket), ("line", None, None)]
        for level, at_stop, in_bucket in tries:
            row = self._usable(level, mode, line, at_stop, in_bucket)
            if row >= 0:
                return LineEntry(row, level, int(self.columns.n[row]), in_bucket)
        return None

    def _weights(self, entry: LineEntry) -> npt.NDArray[np.float64]:
        counts: npt.NDArray[np.float64] = self.columns.counts[entry.row].astype(np.float64)
        weights: npt.NDArray[np.float64] = counts / float(entry.n)
        return weights

    def p_make(self, entry: LineEntry, slack_s: float, sigma_s: float) -> float:
        """P(D + E ≤ slack), clamped to [0, 1]: D the inbound delay, uniform within each bin;
        E ~ N(0, sigma_s²). Per bin [lo, hi): E[Φ((slack − D)/σ)] =
        σ/(hi − lo) · (G((slack − lo)/σ) − G((slack − hi)/σ)), G(z) = z·Φ(z) + φ(z)."""
        p = 0.0
        for w, lo, hi in zip(self._weights(entry), self._lo, self._hi, strict=True):
            if w == 0:
                continue
            a = (slack_s - lo) / sigma_s
            b = (slack_s - hi) / sigma_s
            p += float(w) * sigma_s / float(hi - lo) * (_g(a) - _g(b))
        return min(1.0, max(0.0, p))

    def delay_variance(self, entry: LineEntry) -> float:
        """Variance of D, to tell whether delay or model error dominates."""
        w = self._weights(entry)
        lo, hi = self._lo, self._hi
        mean = float(np.sum(w * (lo + hi) / 2))
        second = float(np.sum(w * (lo * lo + lo * hi + hi * hi) / 3))
        return second - mean * mean


def _g(z: float) -> float:
    """z·Φ(z) + φ(z): the integral of Φ from −∞ to z."""
    return float(z * normal_cdf(z) + math.exp(-0.5 * z * z) / _SQRT_2PI)
