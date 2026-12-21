"""Reference implementations the compiled code is checked against: applying a realtime overlay
and grouping trips into patterns, written as plain Python loops over the snapshot (one trip
update, one stop event, one trip at a time). ``test_overlay_reference.py`` compares them with
``sprinter_engine.realtime.overlay.apply_overlay`` and ``search.timetable.build_timetable`` on
random networks and overlays."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

import numpy as np

from sprinter_contracts.realtime import RealtimeOverlay
from sprinter_engine.realtime.overlay import EffectiveEvents
from sprinter_engine.types import TimetableSnapshot


def reference_apply_overlay(
    snapshot: TimetableSnapshot, overlay: RealtimeOverlay, trip_index: Mapping[str, int]
) -> EffectiveEvents:
    e = snapshot.events
    n = e.length
    out = EffectiveEvents(
        arrival=e.arrival.astype(np.float64),
        departure=e.departure.astype(np.float64),
        platform_idx=e.platform_idx.astype(np.int32),
        pickup=e.pickup.astype(np.uint8),
        drop_off=e.drop_off.astype(np.uint8),
        trip_cancelled=np.zeros(len(snapshot.trips), dtype=np.uint8),
        trip_realtime=np.zeros(len(snapshot.trips), dtype=np.uint8),
        platform_unresolved=np.zeros(n, dtype=np.uint8),
        arrival_known=np.zeros(n, dtype=np.uint8),
    )
    # complex|mode|code → platforms with that code (more than one = ambiguous).
    by_code: dict[tuple[int, str, str], list[int]] = {}
    for i, p in enumerate(snapshot.platforms):
        if p.code is not None:
            by_code.setdefault((p.complex_idx, str(p.mode), p.code), []).append(i)

    def resolve(planned_idx: int, code: str) -> int | None:
        planned = snapshot.platforms[planned_idx]
        if planned.code == code:
            return planned_idx
        candidates = by_code.get((planned.complex_idx, str(planned.mode), code), [])
        return candidates[0] if len(candidates) == 1 else None

    seq = snapshot.events.seq
    planned_arrival = snapshot.events.arrival
    planned_departure = snapshot.events.departure
    planned_platform = snapshot.events.platform_idx
    for update in overlay.trips:
        trip_idx = trip_index.get(update.trip_id)
        if trip_idx is None:
            continue
        trip = snapshot.trips[trip_idx]
        out.trip_realtime[trip_idx] = 1
        last = trip.first_event + trip.event_count
        if update.cancelled:
            out.trip_cancelled[trip_idx] = 1
            out.pickup[trip.first_event : last] = 1
            out.drop_off[trip.first_event : last] = 1
            continue
        by_seq = {s.seq: s for s in update.stops}
        delay: float = 0
        known = False
        previous_departure = -math.inf
        for ev in range(trip.first_event, last):
            stop = by_seq.get(int(seq[ev]))
            arrival_delay: float = (
                stop.arrival_delay_s
                if stop is not None and stop.arrival_delay_s is not None
                else delay
            )
            departure_delay: float = (
                stop.departure_delay_s
                if stop is not None and stop.departure_delay_s is not None
                else arrival_delay
            )
            known = known or (stop is not None and stop.arrival_delay_s is not None)
            out.arrival_known[ev] = 1 if known else 0
            known = known or (stop is not None and stop.departure_delay_s is not None)
            delay = departure_delay
            arrival = max(previous_departure, float(planned_arrival[ev]) + arrival_delay)
            departure = max(arrival, float(planned_departure[ev]) + departure_delay)
            out.arrival[ev] = arrival
            out.departure[ev] = departure
            previous_departure = departure
            if stop is not None and stop.skipped:
                out.pickup[ev] = 1
                out.drop_off[ev] = 1
            if stop is not None and stop.actual_platform_code is not None:
                actual = resolve(int(planned_platform[ev]), stop.actual_platform_code)
                if actual is None:
                    out.platform_unresolved[ev] = 1
                else:
                    out.platform_idx[ev] = actual
    return out


def reference_patterns(snapshot: TimetableSnapshot, ev: EffectiveEvents) -> dict[str, Any]:
    """Patterns as a dict grouping trips in trip order builds them: the pattern arrays of
    ``TTArrays`` (``pat_*``, ``plat_pat_*``)."""
    trips = snapshot.trips
    n_trips = len(trips)
    trip_first = np.fromiter((t.first_event for t in trips), dtype=np.int32, count=n_trips)
    trip_count = np.fromiter((t.event_count for t in trips), dtype=np.int32, count=n_trips)
    trip_mode = tuple(str(snapshot.routes[t.route_idx].mode) for t in trips)
    if n_trips:
        trip_min_dep = np.minimum.reduceat(ev.departure, trip_first).astype(np.float64)
    else:
        trip_min_dep = np.zeros(0, dtype=np.float64)
    access = (ev.pickup.astype(np.int64) + 4 * ev.drop_off.astype(np.int64)).astype(np.uint8)
    groups: dict[tuple[str, bytes, bytes], list[int]] = {}
    for t in range(n_trips):
        if ev.trip_cancelled[t] == 1:
            continue
        f = int(trip_first[t])
        n = int(trip_count[t])
        key = (trip_mode[t], ev.platform_idx[f : f + n].tobytes(), access[f : f + n].tobytes())
        groups.setdefault(key, []).append(t)
    raw_trips: list[list[int]] = []
    raw_length: list[int] = []
    dep, arr = ev.departure, ev.arrival
    for group_trips in groups.values():
        first = group_trips[0]
        length = int(trip_count[first])
        by_time = sorted(
            group_trips,
            key=lambda t: (dep[trip_first[t]], arr[trip_first[t] + length - 1], t),
        )
        splits: list[list[int]] = []
        for t in by_time:
            b = int(trip_first[t])
            fits = None
            for s in splits:
                a = int(trip_first[s[-1]])
                if np.all(dep[b : b + length] >= dep[a : a + length]) and np.all(
                    arr[b : b + length] >= arr[a : a + length]
                ):
                    fits = s
                    break
            if fits is None:
                splits.append([t])
            else:
                fits.append(t)
        for s in splits:
            raw_trips.append(s)
            raw_length.append(length)
    starts = [min(float(trip_min_dep[t]) for t in s) for s in raw_trips]
    order = sorted(range(len(raw_trips)), key=lambda p: (starts[p], p))
    pattern_trips = [raw_trips[p] for p in order]
    pat_len = np.array([raw_length[p] for p in order], dtype=np.int32)
    pattern_count = len(order)
    pat_trip_start = np.zeros(pattern_count + 1, dtype=np.int32)
    np.cumsum([len(s) for s in pattern_trips], out=pat_trip_start[1:])
    pat_stop_start = np.zeros(pattern_count + 1, dtype=np.int32)
    np.cumsum(pat_len, out=pat_stop_start[1:])
    pat_stops = [
        int(ev.platform_idx[int(trip_first[s[0]]) + i])
        for s, n in zip(pattern_trips, pat_len, strict=True)
        for i in range(int(n))
    ]
    stop_pattern = [p for p, n in enumerate(pat_len) for _ in range(int(n))]
    stop_pos = [i for n in pat_len for i in range(int(n))]
    plat_pat: list[list[tuple[int, int]]] = [[] for _ in snapshot.platforms]
    for platform, pattern, pos in zip(pat_stops, stop_pattern, stop_pos, strict=True):
        plat_pat[platform].append((pattern, pos))
    plat_pat_start = np.zeros(len(snapshot.platforms) + 1, dtype=np.int32)
    np.cumsum([len(x) for x in plat_pat], out=plat_pat_start[1:])
    return {
        "pattern_count": pattern_count,
        "pat_trips": [t for s in pattern_trips for t in s],
        "pat_trip_start": pat_trip_start.tolist(),
        "pat_stop_start": pat_stop_start.tolist(),
        "pat_stops": pat_stops,
        "pat_start": [starts[p] for p in order],
        "plat_pat_start": plat_pat_start.tolist(),
        "plat_pat_pattern": [p for x in plat_pat for p, _ in x],
        "plat_pat_pos": [q for x in plat_pat for _, q in x],
    }


def reference_ride_graph(tt: Any) -> tuple[list[int], list[int], list[int], list[float]]:
    """The ride graph from every pair of consecutive stop events of one trip: per complex left,
    complex reached and mode, the shortest ride."""
    a = tt.a
    n_complexes = len(tt.snapshot.complexes)
    trip_of = tt.snapshot.events.trip_idx
    same = trip_of[1:] == trip_of[:-1]
    frm = a.platform_complex[a.platform_idx[:-1]][same].astype(np.int64)
    to = a.platform_complex[a.platform_idx[1:]][same].astype(np.int64)
    mode = a.trip_mode_idx[trip_of[:-1]][same].astype(np.int64)
    ride = np.maximum(0.0, a.arrival[1:] - a.departure[:-1])[same]
    moves = frm != to
    frm, to, mode, ride = frm[moves], to[moves], mode[moves], ride[moves]
    key = (frm * n_complexes + to) * 256 + mode
    order = np.lexsort((ride, key))
    key, ride = key[order], ride[order]
    first = np.ones(len(key), dtype=bool)
    first[1:] = key[1:] != key[:-1]
    key, ride = key[first], ride[first]
    pair = key // 256
    start = np.zeros(n_complexes + 1, dtype=np.int32)
    np.add.at(start, pair // n_complexes + 1, 1)
    return (
        np.cumsum(start).tolist(),
        (pair % n_complexes).tolist(),
        (key % 256).tolist(),
        ride.tolist(),
    )
