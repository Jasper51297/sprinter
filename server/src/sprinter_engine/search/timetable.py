"""The timetable as the search sees it: effective (realtime) stop events plus index structures.

RAPTOR scans *patterns*: trips with the same mode, the same sequence of platforms and the same
boarding/alighting availability at every stop (after realtime), sorted by time. Within one
pattern no trip may overtake another, so a group whose trips overtake is split into several
patterns. Cancelled trips are in no pattern. Patterns are numbered by their first departure, so
every platform's list of patterns is ordered by the patterns' first departures. Everything is in
flat numpy arrays (``TTArrays``, read by the numba search).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import NamedTuple

import numpy as np
from numba import njit

from sprinter_contracts.realtime import RealtimeOverlay

from ..realtime.overlay import EffectiveEvents, apply_overlay, planned_events
from ..snapshot import check_trip_layout
from ..types import F64, I32, U8, TimetableSnapshot

# Bits of ``event_rule_flags``: a change rule that names the trip arriving at this stop can make
# a change easier (FAV: types 0, 1 and 2) or harder (UNFAV: types 2 and 3) than the defaults.
RULE_FAV = 1
RULE_UNFAV = 2


class TTArrays(NamedTuple):
    """The arrays the numba search reads (one tuple, so it is a single argument)."""

    arrival: F64
    departure: F64
    platform_idx: I32
    pickup: U8
    drop_off: U8
    trip_first: I32
    platform_complex: I32
    complex_plat_start: I32
    complex_plats: I32
    pat_stop_start: I32
    pat_stops: I32
    pat_trip_start: I32
    pat_trips: I32
    plat_pat_start: I32
    plat_pat_pattern: I32
    plat_pat_pos: I32
    trip_mode_idx: U8
    event_rule_flags: U8
    fav_until: I32
    unfav_until: I32
    next_fav: I32
    trip_min_dep: F64
    trip_max_dep: F64
    pat_start: F64


@dataclass(frozen=True, slots=True, eq=False)
class Timetable:
    snapshot: TimetableSnapshot
    overlay: RealtimeOverlay | None
    ev: EffectiveEvents
    trip_mode: tuple[str, ...]
    pattern_count: int
    a: TTArrays
    cache: dict[str, object] = field(default_factory=dict, repr=False)
    """What searches derive from this timetable once and keep with it (``search/bounds``)."""

    # Shorthands for the arrays the engine reads most.
    @property
    def arrival(self) -> F64:
        return self.a.arrival

    @property
    def departure(self) -> F64:
        return self.a.departure

    @property
    def platform_idx(self) -> I32:
        return self.a.platform_idx

    @property
    def platform_complex(self) -> I32:
        return self.a.platform_complex

    @property
    def pickup(self) -> U8:
        return self.a.pickup

    @property
    def drop_off(self) -> U8:
        return self.a.drop_off


def _flatten_by(keys: I32, values: I32, n: int) -> tuple[I32, I32]:
    """Group ``values`` by ``keys`` (0..n-1), keeping their order within a group."""
    order = np.argsort(keys, kind="stable")
    counts = np.bincount(keys, minlength=n)
    start = np.zeros(n + 1, dtype=np.int32)
    np.cumsum(counts, out=start[1:])
    return start, values[order].astype(np.int32)


@njit(cache=False)
def _next_fav(
    pat_trip_start: I32,
    pat_trips: I32,
    pat_len: I32,
    trip_first: I32,
    fav_until: I32,
    n_events: int,
) -> I32:
    """Per stop event (trip t at position pos): the index in pat_trips of the first trip at or
    after t in its pattern that has a favourable-rule stop after pos; the pattern's end when
    there is none."""
    next_fav = np.zeros(n_events, dtype=np.int32)
    for p in range(len(pat_len)):
        start = pat_trip_start[p]
        end = pat_trip_start[p + 1]
        for pos in range(pat_len[p]):
            nxt = end
            for i in range(end - 1, start - 1, -1):
                t = pat_trips[i]
                if fav_until[t] > pos:
                    nxt = i
                next_fav[trip_first[t] + pos] = nxt
    return next_fav


def build_timetable(
    snapshot: TimetableSnapshot,
    trip_index: Mapping[str, int],
    overlay: RealtimeOverlay | None = None,
) -> Timetable:
    ev = (
        planned_events(snapshot)
        if overlay is None
        else apply_overlay(snapshot, overlay, trip_index)
    )
    trips = snapshot.trips
    n_trips = len(trips)
    n_events = snapshot.events.length
    check_trip_layout(trips, n_events)
    trip_first = np.fromiter((t.first_event for t in trips), dtype=np.int32, count=n_trips)
    trip_count = np.fromiter((t.event_count for t in trips), dtype=np.int32, count=n_trips)
    trip_mode = tuple(str(snapshot.routes[t.route_idx].mode) for t in trips)
    platform_complex = np.fromiter(
        (p.complex_idx for p in snapshot.platforms), dtype=np.int32, count=len(snapshot.platforms)
    )
    complex_plat_start, complex_plats = _flatten_by(
        platform_complex,
        np.arange(len(snapshot.platforms), dtype=np.int32),
        len(snapshot.complexes),
    )

    # Earliest and latest departure of each trip (check_trip_layout: consecutive runs in order).
    if n_trips:
        trip_min_dep = np.minimum.reduceat(ev.departure, trip_first).astype(np.float64)
        trip_max_dep = np.maximum.reduceat(ev.departure, trip_first).astype(np.float64)
    else:
        trip_min_dep = np.zeros(0, dtype=np.float64)
        trip_max_dep = np.zeros(0, dtype=np.float64)

    # Group trips by mode + platform sequence + availability (insertion order: deterministic).
    # Boarding and alighting types per stop (GTFS 0-3 each), one byte per stop.
    access = (ev.pickup.astype(np.int64) + 4 * ev.drop_off.astype(np.int64)).astype(np.uint8)
    groups: dict[tuple[str, bytes, bytes], list[int]] = {}
    for t in range(n_trips):
        if ev.trip_cancelled[t] == 1:
            continue
        f = int(trip_first[t])
        n = int(trip_count[t])
        key = (trip_mode[t], ev.platform_idx[f : f + n].tobytes(), access[f : f + n].tobytes())
        group = groups.get(key)
        if group is None:
            groups[key] = [t]
        else:
            group.append(t)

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
                # Trip t never runs ahead of the split's last trip at any stop.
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
    pat_start = np.array([starts[p] for p in order], dtype=np.float64)

    pat_trip_start = np.zeros(pattern_count + 1, dtype=np.int32)
    np.cumsum([len(s) for s in pattern_trips], out=pat_trip_start[1:])
    pat_trips = np.array([t for s in pattern_trips for t in s], dtype=np.int32)
    pat_stop_start = np.zeros(pattern_count + 1, dtype=np.int32)
    np.cumsum(pat_len, out=pat_stop_start[1:])
    if pattern_count:
        firsts = trip_first[[s[0] for s in pattern_trips]]
        idx = np.concatenate(
            [np.arange(f, f + n, dtype=np.int64) for f, n in zip(firsts, pat_len, strict=True)]
        )
        pat_stops = ev.platform_idx[idx].astype(np.int32)
        stop_pattern = np.repeat(np.arange(pattern_count, dtype=np.int32), pat_len)
        stop_pos = (
            np.arange(len(pat_stops), dtype=np.int32) - pat_stop_start[stop_pattern]
        ).astype(np.int32)
    else:
        pat_stops = np.zeros(0, dtype=np.int32)
        stop_pattern = np.zeros(0, dtype=np.int32)
        stop_pos = np.zeros(0, dtype=np.int32)
    plat_pat_start, plat_pat_pattern = _flatten_by(pat_stops, stop_pattern, len(snapshot.platforms))
    _, plat_pat_pos = _flatten_by(pat_stops, stop_pos, len(snapshot.platforms))

    # Trip-specific official rules, on the effective (realtime) platforms.
    flags: dict[tuple[int, int], int] = {}
    for r in snapshot.change_rules:
        if r.from_trip_idx is None:
            continue
        bits = (
            RULE_UNFAV
            if r.transfer_type == 3
            else RULE_FAV | RULE_UNFAV
            if r.transfer_type == 2
            else RULE_FAV
        )
        at = (r.from_platform_idx, r.from_trip_idx)
        flags[at] = flags.get(at, 0) | bits
    event_rule_flags = np.zeros(n_events, dtype=np.uint8)
    fav_until = np.full(n_trips, -1, dtype=np.int32)
    unfav_until = np.full(n_trips, -1, dtype=np.int32)
    named: dict[int, None] = {}
    for (platform, t), bits in flags.items():
        f = int(trip_first[t])
        for e in range(f, f + int(trip_count[t])):
            if int(ev.platform_idx[e]) == platform:
                event_rule_flags[e] = bits
        named[t] = None
    for t in named:
        f = int(trip_first[t])
        for pos in range(int(trip_count[t])):
            bits = int(event_rule_flags[f + pos])
            if bits & RULE_FAV:
                fav_until[t] = pos
            if bits & RULE_UNFAV:
                unfav_until[t] = pos
    next_fav = _next_fav(pat_trip_start, pat_trips, pat_len, trip_first, fav_until, n_events)

    mode_ids: dict[str, int] = {}
    trip_mode_idx = np.zeros(n_trips, dtype=np.uint8)
    for t, m in enumerate(trip_mode):
        if m not in mode_ids:
            mode_ids[m] = len(mode_ids)
        trip_mode_idx[t] = mode_ids[m]

    return Timetable(
        snapshot=snapshot,
        overlay=overlay,
        ev=ev,
        trip_mode=trip_mode,
        pattern_count=pattern_count,
        a=TTArrays(
            arrival=ev.arrival,
            departure=ev.departure,
            platform_idx=ev.platform_idx,
            pickup=ev.pickup,
            drop_off=ev.drop_off,
            trip_first=trip_first,
            platform_complex=platform_complex,
            complex_plat_start=complex_plat_start,
            complex_plats=complex_plats,
            pat_stop_start=pat_stop_start,
            pat_stops=pat_stops,
            pat_trip_start=pat_trip_start,
            pat_trips=pat_trips,
            plat_pat_start=plat_pat_start,
            plat_pat_pattern=plat_pat_pattern,
            plat_pat_pos=plat_pat_pos,
            trip_mode_idx=trip_mode_idx,
            event_rule_flags=event_rule_flags,
            fav_until=fav_until,
            unfav_until=unfav_until,
            next_fav=next_fav,
            trip_min_dep=trip_min_dep,
            trip_max_dep=trip_max_dep,
            pat_start=pat_start,
        ),
    )
