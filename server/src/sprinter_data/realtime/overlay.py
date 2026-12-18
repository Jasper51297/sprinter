"""Map decoded realtime trips onto a timetable snapshot and build the ``RealtimeOverlay``.

Trip matching (per feed trip):

1. ``(realtime_trip_id, start_date)`` against the snapshot's ``realtime_trip_id`` +
   ``service_date``. Some train numbers have two GTFS trips on one date (e.g. a train that
   changes GTFS trip half-way); then the one with the same GTFS ``trip_id`` wins, otherwise the
   update is applied to each candidate and each keeps only the stops it owns.
2. Otherwise ``(trip_id, start_date)`` against the GTFS trip id (GVB metro has no OVapi id).

Stop matching walks the trip's stop events in order and takes, per update, the first event at or
after the cursor that matches: by ``stop_sequence`` when the update has one (no fallback), else
by the platform ``stop_id``, else by the IFF station code. Updates that match no scheduled stop
(passing points, added stops) are dropped.

``actual_platform_code`` is set only when the feed's ``actual_track`` differs from the planned
platform code, as the contract says.

``SnapshotIndex`` keeps what it needs of the snapshot in numpy arrays and string columns (no
Python object per trip or stop event): the worker holds it next to the nightly build.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import numpy as np

from sprinter_contracts.realtime import (
    MAX_DELAY_S,
    MIN_DELAY_S,
    FeedSource,
    RealtimeOverlay,
    StopUpdate,
    TripUpdate,
)
from sprinter_data.snapshot.arrow_io import SnapshotTables
from sprinter_engine.columns import SortedIndex, StringColumn

from .decode import DecodedFeed, RtStop, RtTrip

# `build_overlay` keeps only trips that run between HORIZON_PAST_S before `as_of` and
# HORIZON_FUTURE_S after it; `trip_updates` has already dropped trips on time everywhere.
HORIZON_PAST_S = 30 * 60
HORIZON_FUTURE_S = 3 * 3600


@dataclass(frozen=True)
class _Event:
    row: int
    seq: int
    platform_id: str
    platform_code: str | None
    station_code: str | None


def _clip(delay: int | None) -> int | None:
    if delay is None or not MIN_DELAY_S <= delay <= MAX_DELAY_S:
        return None
    return delay


class SnapshotIndex:
    """Lookups from realtime identifiers into one snapshot."""

    def __init__(self, snapshot_id: str, tables: SnapshotTables) -> None:
        self.snapshot_id = snapshot_id
        trips = tables["trips"]
        self.trip_ids = StringColumn.from_arrow(trips.column("trip_id"))
        self._by_id = SortedIndex(self.trip_ids)
        self._gtfs_ids = StringColumn.from_arrow(trips.column("gtfs_trip_id"))
        self._dates = StringColumn.from_arrow(trips.column("service_date"))
        first = np.array(trips.column("first_event").to_numpy(), dtype=np.int64)
        count = np.array(trips.column("event_count").to_numpy(), dtype=np.int64)
        self._first, self._count = first, count

        # (realtime or GTFS trip id, service date) → the trips with both, in row order.
        self._date_code = _codes(self._dates)
        self._rt = _PairIndex(StringColumn.from_arrow(trips.column("realtime_trip_id")), self)
        self._gtfs = _PairIndex(self._gtfs_ids, self)

        platforms = tables["platforms"]
        complexes = tables["complexes"]
        codes: list[str | None] = complexes.column("iff_code").to_pylist()
        self._platform_id: list[str] = platforms.column("platform_id").to_pylist()
        self._platform_code: list[str | None] = platforms.column("code").to_pylist()
        self._platform_station: list[str | None] = [
            (codes[c].lower() if codes[c] else None)
            for c in platforms.column("complex_idx").to_pylist()
        ]
        events = tables["stop_events"]
        self._ev_seq = np.array(events.column("seq").to_numpy(), dtype=np.int32)
        self._ev_platform = np.array(events.column("platform_idx").to_numpy(), dtype=np.int32)
        departure = events.column("departure").to_numpy()
        arrival = events.column("arrival").to_numpy()
        n = len(first)
        self._first_departure = np.array(departure[first], dtype=np.int64) if n else first
        self._last_arrival = np.array(arrival[first + count - 1], dtype=np.int64) if n else first

    def row_of(self, trip_id: str) -> int | None:
        """The trip's row in the snapshot, by its instance id."""
        return self._by_id.get(trip_id)

    def rows_of(self, trip_ids: Sequence[str]) -> list[int]:
        """``row_of`` for many ids at once (-1 for an id the snapshot does not hold)."""
        return [int(r) for r in self._by_id.find(trip_ids)]

    def resolve(self, trip: RtTrip) -> list[int]:
        if trip.start_date is None:
            return []
        if trip.realtime_trip_id:
            candidates = self._rt.rows(trip.realtime_trip_id, trip.start_date)
            exact = [c for c in candidates if self._gtfs_ids[c] == trip.trip_id]
            if exact:
                return exact
            if candidates:
                return candidates
        if trip.trip_id:
            found = self._gtfs.rows(trip.trip_id, trip.start_date)
            if found:
                return found[-1:]
        return []

    def runs_between(self, trip_idx: int, start: int, end: int) -> bool:
        """True if the trip is running (first departure .. last arrival) within [start, end]."""
        return bool(
            self._first_departure[trip_idx] <= end and self._last_arrival[trip_idx] >= start
        )

    def events(self, trip_idx: int) -> list[_Event]:
        first, count = int(self._first[trip_idx]), int(self._count[trip_idx])
        out: list[_Event] = []
        for row in range(first, first + count):
            p = int(self._ev_platform[row])
            out.append(
                _Event(
                    row=row,
                    seq=int(self._ev_seq[row]),
                    platform_id=self._platform_id[p],
                    platform_code=self._platform_code[p],
                    station_code=self._platform_station[p],
                )
            )
        return out


def _codes(column: StringColumn) -> dict[str, int]:
    """Distinct value → its code."""
    return {column.value(k): k for k in range(len(column.offsets) - 1)}


class _PairIndex:
    """Rows by (id, service date): the rows sorted by one number per pair, in row order."""

    def __init__(self, ids: StringColumn, index: SnapshotIndex) -> None:
        self._code = _codes(ids)
        self._dates = index._date_code
        self._n_dates = max(1, len(self._dates))
        pair = ids.codes.astype(np.int64) * self._n_dates + index._dates.codes
        rows = np.flatnonzero(ids.codes >= 0)
        order = np.argsort(pair[rows], kind="stable")
        self._rows = rows[order]
        self._pairs = pair[rows][order]

    def rows(self, value: str, day: str) -> list[int]:
        code, d = self._code.get(value), self._dates.get(day)
        if code is None or d is None:
            return []
        pair = code * self._n_dates + d
        lo, hi = np.searchsorted(self._pairs, [pair, pair + 1])
        return [int(r) for r in self._rows[lo:hi]]


def _find(events: Sequence[_Event], start: int, attr: str, value: object) -> int | None:
    return next((i for i in range(start, len(events)) if getattr(events[i], attr) == value), None)


def match_stops(events: Sequence[_Event], stops: Iterable[RtStop]) -> list[tuple[_Event, RtStop]]:
    matched: list[tuple[_Event, RtStop]] = []
    cursor = 0
    for stop in stops:
        hit: int | None = None
        if stop.seq is not None:
            hit = _find(events, cursor, "seq", stop.seq)
        else:
            if stop.stop_id:
                hit = _find(events, cursor, "platform_id", stop.stop_id)
            if hit is None and stop.station_code:
                hit = _find(events, cursor, "station_code", stop.station_code)
        if hit is None:
            continue
        matched.append((events[hit], stop))
        cursor = hit + 1
    return matched


def _stop_update(event: _Event, stop: RtStop) -> StopUpdate | None:
    if stop.no_data:
        return None
    platform: str | None = None
    if stop.actual_track and (
        event.platform_code is None
        or stop.actual_track.casefold() != event.platform_code.casefold()
    ):
        platform = stop.actual_track[:16]
    update = StopUpdate(
        seq=event.seq,
        arrival_delay_s=_clip(stop.arrival_delay_s),
        departure_delay_s=_clip(stop.departure_delay_s),
        actual_platform_code=platform,
        skipped=stop.skipped,
    )
    informative = (
        update.arrival_delay_s is not None
        or update.departure_delay_s is not None
        or update.actual_platform_code is not None
        or update.skipped
    )
    return update if informative else None


def _changed(update: StopUpdate) -> bool:
    return (
        bool(update.arrival_delay_s)
        or bool(update.departure_delay_s)
        or update.actual_platform_code is not None
        or update.skipped
    )


def trip_updates(index: SnapshotIndex, feed: DecodedFeed) -> dict[str, TripUpdate]:
    """Snapshot trip id -> update, for every feed trip that maps onto the snapshot."""
    out: dict[str, TripUpdate] = {}
    for trip in feed.trips:
        for trip_idx in index.resolve(trip):
            stops: dict[int, StopUpdate] = {}
            for event, stop in match_stops(index.events(trip_idx), trip.stops):
                update = _stop_update(event, stop)
                if update is not None:
                    stops[update.seq] = update
            if not trip.cancelled and not any(_changed(u) for u in stops.values()):
                continue  # on time everywhere: the schedule already says this
            trip_id = str(index.trip_ids[trip_idx])
            out[trip_id] = TripUpdate(
                trip_id=trip_id,
                cancelled=trip.cancelled,
                stops=[stops[s] for s in sorted(stops)],
            )
    return out


@dataclass(frozen=True)
class FeedSnapshot:
    """The latest decoded state of one feed, with when we fetched it."""

    name: str
    feed: DecodedFeed
    fetched_at: int


def build_overlay(
    index: SnapshotIndex,
    feeds: Sequence[FeedSnapshot],
    *,
    as_of: int,
    horizon_past_s: int = HORIZON_PAST_S,
    horizon_future_s: int = HORIZON_FUTURE_S,
) -> RealtimeOverlay:
    """Merge the latest state of every feed. Later feeds in ``feeds`` win per trip.

    Only trips with a change that run between ``as_of - horizon_past_s`` and
    ``as_of + horizon_future_s`` are kept; anything else is as scheduled for the engine.
    """
    merged: dict[str, TripUpdate] = {}
    sources: list[FeedSource] = []
    for snap in feeds:
        merged.update(trip_updates(index, snap.feed))
        sources.append(
            FeedSource(
                name=snap.name, feed_timestamp=snap.feed.timestamp, fetched_at=snap.fetched_at
            )
        )
    start, end = as_of - horizon_past_s, as_of + horizon_future_s
    ids = sorted(merged)
    keep = [
        k for k, r in zip(ids, index.rows_of(ids), strict=True) if index.runs_between(r, start, end)
    ]
    return RealtimeOverlay(
        as_of=as_of,
        snapshot_id=index.snapshot_id,
        sources=sources,
        trips=[merged[k] for k in keep],
    )
