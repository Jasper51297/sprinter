"""Apply a realtime overlay to the snapshot's stop events: delays, cancellations, skipped stops
and platform changes. Pure: the snapshot is never modified; new columns are returned.

- A cancelled trip can be neither boarded nor left; nor can a skipped stop.
- Delays propagate the GTFS-realtime way: a stop without its own update inherits the last known
  delay of an earlier stop of the same trip; stops before the first update keep their planned
  times. Times stay consistent (no stop departs before it arrives, or arrives before the
  previous one departed).
- ``actual_platform_code`` moves the stop to the platform with that code in the same complex:
  the planned platform when its code matches, else the only platform of the same mode with that
  code. An unknown or ambiguous code keeps the planned platform, reported as unconfirmed.
- ``arrival_known`` marks stops whose arrival is covered by realtime.
Trip ids the snapshot does not contain are ignored. Updates apply in their order (the worker's
file holds each trip once): of two updates of one trip, the later one sets the times, while the
cancellations, skipped stops and unconfirmed platforms of both remain; of two stop updates with
the same ``seq`` in one trip update, the later one counts.

The overlay arrives as ``OverlayColumns`` (one array per field, as the API reads the worker's
file) or as a ``RealtimeOverlay`` (objects, converted first). The compiled ``_apply`` walks each
updated trip's stop events once. The effective columns share the snapshot's arrays wherever the
overlay changes nothing: the times when every updated trip is cancelled, the boarding flags when
no trip is cancelled and no stop skipped, the platforms when no stop moves. Every returned array
is read-only.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np
from numba import njit

from sprinter_contracts.realtime import RealtimeOverlay

from ..columns import StringColumn, readonly
from ..types import F64, I32, I64, U8, Epoch, TimetableSnapshot, TripIndex


@dataclass(frozen=True, slots=True, eq=False)
class EffectiveEvents:
    arrival: F64
    departure: F64
    platform_idx: I32
    pickup: U8
    """Non-zero = cannot board: the planned GTFS pickup_type, set to 1 for a skipped stop or a
    cancelled trip."""
    drop_off: U8
    """Non-zero = cannot alight; set the same way as ``pickup``."""
    trip_cancelled: U8
    trip_realtime: U8
    """1 when the overlay has an update for the trip (its platforms are confirmed)."""
    platform_unresolved: U8
    arrival_known: U8


@dataclass(frozen=True, slots=True, eq=False, weakref_slot=True)
class OverlayColumns:
    """A realtime overlay as columns: one row per trip update (``trip_id``, ``cancelled``), and
    one row per stop update, those of trip update ``i`` in rows
    ``stop_start[i]:stop_start[i + 1]``. A delay counts only where its ``*_known`` flag is 1; a
    null ``platform_code`` means no platform change. Arrays are read-only."""

    as_of: Epoch
    snapshot_id: str
    trip_id: StringColumn
    cancelled: U8
    stop_start: I64
    seq: I32
    arrival_delay_s: I32
    arrival_delay_known: U8
    departure_delay_s: I32
    departure_delay_known: U8
    skipped: U8
    platform_code: StringColumn

    def __post_init__(self) -> None:
        for name, dtype in (
            ("cancelled", np.uint8), ("stop_start", np.int64), ("seq", np.int32),
            ("arrival_delay_s", np.int32), ("arrival_delay_known", np.uint8),
            ("departure_delay_s", np.int32), ("departure_delay_known", np.uint8),
            ("skipped", np.uint8),
        ):  # fmt: skip
            object.__setattr__(self, name, readonly(getattr(self, name), dtype))
        n_trips, n_stops = len(self.trip_id), len(self.seq)
        if (
            len(self.cancelled) != n_trips
            or len(self.stop_start) != n_trips + 1
            or self.stop_start[0] != 0
            or self.stop_start[-1] != n_stops
            or np.any(np.diff(self.stop_start) < 0)
            or np.any(self.trip_id.codes < 0)
            or any(
                len(getattr(self, c)) != n_stops
                for c in (
                    "arrival_delay_s",
                    "arrival_delay_known",
                    "departure_delay_s",
                    "departure_delay_known",
                    "skipped",
                    "platform_code",
                )
            )
        ):
            raise ValueError("overlay columns do not fit together")

    @property
    def trip_count(self) -> int:
        return len(self.trip_id)

    @property
    def stop_count(self) -> int:
        return len(self.seq)

    @classmethod
    def of(cls, overlay: RealtimeOverlay) -> OverlayColumns:
        """The columns of an overlay given as objects."""
        stops = [s for u in overlay.trips for s in u.stops]
        sizes = [len(u.stops) for u in overlay.trips]
        stop_start = np.zeros(len(sizes) + 1, dtype=np.int64)
        np.cumsum(sizes, out=stop_start[1:])
        return cls(
            as_of=overlay.as_of,
            snapshot_id=overlay.snapshot_id,
            trip_id=StringColumn.of(u.trip_id for u in overlay.trips),
            cancelled=np.array([u.cancelled for u in overlay.trips], dtype=np.uint8),
            stop_start=stop_start,
            seq=np.array([s.seq for s in stops], dtype=np.int32),
            arrival_delay_s=np.array([s.arrival_delay_s or 0 for s in stops], dtype=np.int32),
            arrival_delay_known=np.array(
                [s.arrival_delay_s is not None for s in stops], dtype=np.uint8
            ),
            departure_delay_s=np.array([s.departure_delay_s or 0 for s in stops], dtype=np.int32),
            departure_delay_known=np.array(
                [s.departure_delay_s is not None for s in stops], dtype=np.uint8
            ),
            skipped=np.array([s.skipped for s in stops], dtype=np.uint8),
            platform_code=StringColumn.of(s.actual_platform_code for s in stops),
        )


Overlay = RealtimeOverlay | OverlayColumns
"""A realtime overlay as the engine takes it: as objects or as columns."""


def overlay_columns(overlay: Overlay) -> OverlayColumns:
    return overlay if isinstance(overlay, OverlayColumns) else OverlayColumns.of(overlay)


def _zeros(n: int) -> U8:
    zeros: U8 = readonly(np.zeros(n, dtype=np.uint8), np.uint8)
    return zeros


def planned_events(snapshot: TimetableSnapshot) -> EffectiveEvents:
    """The planned stop events: the snapshot's own arrays, no realtime flag set."""
    e = snapshot.events
    n_trips = len(snapshot.trips)
    return EffectiveEvents(
        arrival=e.arrival,
        departure=e.departure,
        platform_idx=e.platform_idx,
        pickup=e.pickup,
        drop_off=e.drop_off,
        trip_cancelled=_zeros(n_trips),
        trip_realtime=_zeros(n_trips),
        platform_unresolved=_zeros(e.length),
        arrival_known=_zeros(e.length),
    )


@njit(cache=False, nogil=True, boundscheck=True)
def _apply(
    update_trip: I32,
    cancelled: U8,
    stop_start: I64,
    stop_order: I64,
    stop_seq: I32,
    arrival_delay: I32,
    arrival_delay_known: U8,
    departure_delay: I32,
    departure_delay_known: U8,
    skipped: U8,
    has_code: U8,
    ev_seq: I32,
    planned_arrival: F64,
    planned_departure: F64,
    trip_first: I32,
    trip_count: I32,
    arrival: F64,
    departure: F64,
    pickup: U8,
    drop_off: U8,
    arrival_known: U8,
    trip_cancelled: U8,
    trip_realtime: U8,
    pair_event: I64,
    pair_stop: I64,
) -> int:
    """Applies every trip update in order (see the module docstring). ``stop_order`` lists each
    update's stops by seq, then row. Returns the number of (event, stop) pairs written to
    ``pair_*``: the stops with a platform code, in order of application."""
    n_pairs = 0
    for u in range(len(update_trip)):
        t = update_trip[u]
        if t < 0:
            continue
        trip_realtime[t] = 1
        first = trip_first[t]
        last = first + trip_count[t]
        if cancelled[u] != 0:
            trip_cancelled[t] = 1
            for e in range(first, last):
                pickup[e] = 1
                drop_off[e] = 1
            continue
        s0 = stop_start[u]
        s1 = stop_start[u + 1]
        delay = 0.0
        known = False
        previous_departure = -np.inf
        for e in range(first, last):
            q = ev_seq[e]
            lo = s0
            hi = s1
            while lo < hi:  # the first stop whose seq is above q
                mid = (lo + hi) // 2
                if stop_seq[stop_order[mid]] <= q:
                    lo = mid + 1
                else:
                    hi = mid
            st = -1
            if lo > s0 and stop_seq[stop_order[lo - 1]] == q:
                st = stop_order[lo - 1]
            a_delay = delay
            if st >= 0 and arrival_delay_known[st] != 0:
                a_delay = float(arrival_delay[st])
            d_delay = a_delay
            if st >= 0 and departure_delay_known[st] != 0:
                d_delay = float(departure_delay[st])
            known = known or (st >= 0 and arrival_delay_known[st] != 0)
            arrival_known[e] = 1 if known else 0
            known = known or (st >= 0 and departure_delay_known[st] != 0)
            delay = d_delay
            arr = max(previous_departure, planned_arrival[e] + a_delay)
            dep = max(arr, planned_departure[e] + d_delay)
            arrival[e] = arr
            departure[e] = dep
            previous_departure = dep
            if st >= 0 and skipped[st] != 0:
                pickup[e] = 1
                drop_off[e] = 1
            if st >= 0 and has_code[st] != 0:
                pair_event[n_pairs] = e
                pair_stop[n_pairs] = st
                n_pairs += 1
    return n_pairs


def _update_trips(
    snapshot: TimetableSnapshot, cols: OverlayColumns, trip_index: Mapping[str, int] | None
) -> I32:
    """Per trip update, the trip's row in the snapshot (-1 when the snapshot has no such
    trip)."""
    ids = cols.trip_id
    if trip_index is None or isinstance(trip_index, TripIndex):
        index = snapshot.trips.id_index if trip_index is None else trip_index
        found = index.find_encoded(ids.offsets, ids.data)
        return found[ids.codes].astype(np.int32)
    rows = [trip_index.get(ids.value(int(c))) for c in ids.codes]
    return np.array([-1 if r is None else r for r in rows], dtype=np.int32)


def _resolver(snapshot: TimetableSnapshot) -> dict[tuple[int, str, str], list[int]]:
    """complex|mode|code → platforms with that code (more than one = ambiguous)."""
    by_code: dict[tuple[int, str, str], list[int]] = {}
    for i, p in enumerate(snapshot.platforms):
        if p.code is not None:
            by_code.setdefault((p.complex_idx, str(p.mode), p.code), []).append(i)
    return by_code


def apply_overlay(
    snapshot: TimetableSnapshot,
    overlay: Overlay,
    trip_index: Mapping[str, int] | None = None,
) -> EffectiveEvents:
    """The stop events with ``overlay`` applied. ``trip_index`` (trip id → row in
    ``snapshot.trips``) defaults to the snapshot's own index."""
    cols = overlay_columns(overlay)
    events = snapshot.events
    trips = snapshot.trips
    n_trips, n_events = len(trips), events.length
    update_trip = _update_trips(snapshot, cols, trip_index)
    matched = update_trip >= 0
    sizes = np.diff(cols.stop_start)
    live = matched & (cols.cancelled == 0)
    stop_live = np.repeat(live, sizes)
    times_change = bool(np.any(live))
    access_change = bool(np.any(matched & (cols.cancelled != 0))) or bool(
        np.any(stop_live & (cols.skipped != 0))
    )
    has_code = (cols.platform_code.codes >= 0).astype(np.uint8)

    def writable(a: np.ndarray, change: bool) -> np.ndarray:
        return a.copy() if change else np.zeros(0, dtype=a.dtype)

    arrival = writable(events.arrival, times_change)
    departure = writable(events.departure, times_change)
    pickup = writable(events.pickup, access_change)
    drop_off = writable(events.drop_off, access_change)
    arrival_known = np.zeros(n_events if times_change else 0, dtype=np.uint8)
    trip_cancelled = np.zeros(n_trips, dtype=np.uint8)
    trip_realtime = np.zeros(n_trips, dtype=np.uint8)
    capacity = int(trips.event_count[update_trip[live]].sum()) if times_change else 0
    pair_event = np.zeros(capacity, dtype=np.int64)
    pair_stop = np.zeros(capacity, dtype=np.int64)
    stop_update = np.repeat(np.arange(len(sizes), dtype=np.int64), sizes)
    stop_order = np.lexsort(
        (np.arange(cols.stop_count, dtype=np.int64), cols.seq, stop_update)
    ).astype(np.int64)
    n_pairs = _apply(
        update_trip, cols.cancelled, cols.stop_start, stop_order, cols.seq,
        cols.arrival_delay_s, cols.arrival_delay_known, cols.departure_delay_s,
        cols.departure_delay_known, cols.skipped, has_code,
        events.seq, events.arrival, events.departure, trips.first_event, trips.event_count,
        arrival, departure, pickup, drop_off, arrival_known, trip_cancelled, trip_realtime,
        pair_event, pair_stop,
    )  # fmt: skip

    # Platform changes, in order of application (the last one of an event wins).
    moved: dict[int, int] = {}
    unresolved: list[int] = []
    if n_pairs:
        by_code = _resolver(snapshot)
        planned_platform = events.platform_idx
        platforms = snapshot.platforms
        for k in range(n_pairs):
            e = int(pair_event[k])
            code = cols.platform_code[int(pair_stop[k])]
            planned_idx = int(planned_platform[e])
            planned = platforms[planned_idx]
            if planned.code == code:
                moved[e] = planned_idx
                continue
            candidates = by_code.get((planned.complex_idx, str(planned.mode), str(code)), [])
            if len(candidates) == 1:
                moved[e] = candidates[0]
            else:
                unresolved.append(e)
    changed = {e: p for e, p in moved.items() if p != int(events.platform_idx[e])}
    platform_idx = events.platform_idx
    if changed:
        platform_idx = events.platform_idx.copy()
        platform_idx[list(changed)] = list(changed.values())
    platform_unresolved = np.zeros(n_events, dtype=np.uint8)
    if unresolved:
        platform_unresolved[unresolved] = 1
    return EffectiveEvents(
        arrival=readonly(arrival, np.float64) if times_change else events.arrival,
        departure=readonly(departure, np.float64) if times_change else events.departure,
        platform_idx=readonly(platform_idx, np.int32),
        pickup=readonly(pickup, np.uint8) if access_change else events.pickup,
        drop_off=readonly(drop_off, np.uint8) if access_change else events.drop_off,
        trip_cancelled=readonly(trip_cancelled, np.uint8),
        trip_realtime=readonly(trip_realtime, np.uint8),
        platform_unresolved=readonly(platform_unresolved, np.uint8),
        arrival_known=readonly(arrival_known, np.uint8) if times_change else _zeros(n_events),
    )
