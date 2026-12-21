"""The timetable as the search sees it: effective (realtime) stop events plus index structures.

RAPTOR scans *patterns*: trips with the same mode, the same sequence of platforms and the same
boarding/alighting availability at every stop (after realtime), sorted by time. Within one
pattern no trip may overtake another, so a group whose trips overtake is split into several
patterns. Cancelled trips are in no pattern. Patterns are numbered by their first departure, so
every platform's list of patterns is ordered by the patterns' first departures. Everything is in
flat numpy arrays (``TTArrays``, read by the numba search).

Groups, splits and pattern numbers are computed by compiled functions, with the same result as
grouping trips in a dict in trip order: groups are ordered by their first trip, a group's trips
by first departure, then last arrival, then trip index, and each trip joins the first of the
group's patterns it does not overtake (else it starts a new one); patterns are numbered by
first departure, ties in that order.

A timetable with a realtime overlay shares every array the overlay leaves unchanged with the
planned timetable (``build_timetable(..., planned=)``): the snapshot's platforms and boarding
flags when no stop moves or closes, the rule flags with the platforms, and the arrays that
depend only on the snapshot (``TimetableBase``). The planned timetable's event arrays are the
snapshot's own.
"""

from __future__ import annotations

import weakref
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import NamedTuple

import numpy as np
from numba import njit

from ..realtime.overlay import EffectiveEvents, Overlay, apply_overlay, planned_events
from ..snapshot import check_trip_layout
from ..types import F64, I32, I64, U8, TimetableSnapshot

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


@dataclass(frozen=True, slots=True, eq=False, weakref_slot=True)
class Timetable:
    """The arrays the search reads, with the snapshot and overlay they come from. Instances can
    be weakly referenced."""

    snapshot: TimetableSnapshot
    overlay: Overlay | None
    ev: EffectiveEvents
    trip_mode: tuple[str, ...]
    mode_names: tuple[str, ...]
    """The mode of each value of ``a.trip_mode_idx`` (``mode_names[trip_mode_idx[t]]``)."""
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


@dataclass(frozen=True, slots=True, eq=False)
class TimetableBase:
    """What every timetable of one snapshot shares: per trip its mode, per platform its complex,
    the platforms of each complex, and the trip-specific change rules as arrays."""

    trip_mode: tuple[str, ...]
    trip_mode_idx: U8
    mode_names: tuple[str, ...]
    """The mode of each value of ``trip_mode_idx``, in order of first appearance among the
    trips."""
    platform_complex: I32
    complex_plat_start: I32
    complex_plats: I32
    rule_trip: I32
    """Per trip-specific change rule: the inbound trip, its platform and the rule's bits."""
    rule_platform: I32
    rule_bits: U8


_BASES: weakref.WeakKeyDictionary[TimetableSnapshot, TimetableBase] = weakref.WeakKeyDictionary()


def _frozen(a: np.ndarray) -> np.ndarray:
    a.flags.writeable = False
    return a


def timetable_base(snapshot: TimetableSnapshot) -> TimetableBase:
    """The snapshot's ``TimetableBase``, computed once per snapshot."""
    base = _BASES.get(snapshot)
    if base is not None:
        return base
    trips = snapshot.trips
    route_mode = [str(r.mode) for r in snapshot.routes]
    route_idx = trips.route_idx
    trip_mode = tuple(route_mode[r] for r in route_idx.tolist())
    # Mode ids in order of first appearance among the trips.
    routes, first_row = np.unique(route_idx, return_index=True)
    mode_ids: dict[str, int] = {}
    for r in routes[np.argsort(first_row, kind="stable")].tolist():
        mode_ids.setdefault(route_mode[r], len(mode_ids))
    route_mode_idx = np.array([mode_ids.get(m, 0) for m in route_mode], dtype=np.uint8)
    trip_mode_idx = (
        route_mode_idx[route_idx] if len(route_mode_idx) else np.zeros(len(trips), dtype=np.uint8)
    )
    platform_complex = np.fromiter(
        (p.complex_idx for p in snapshot.platforms), dtype=np.int32, count=len(snapshot.platforms)
    )
    complex_plat_start, complex_plats = _flatten_by(
        platform_complex,
        np.arange(len(snapshot.platforms), dtype=np.int32),
        len(snapshot.complexes),
    )
    named = [r for r in snapshot.change_rules if r.from_trip_idx is not None]
    rule_bits = [
        RULE_UNFAV if r.transfer_type == 3 else RULE_FAV | RULE_UNFAV if r.transfer_type == 2
        else RULE_FAV
        for r in named
    ]  # fmt: skip
    base = TimetableBase(
        trip_mode=trip_mode,
        trip_mode_idx=_frozen(np.ascontiguousarray(trip_mode_idx, dtype=np.uint8)),
        mode_names=tuple(mode_ids),
        platform_complex=_frozen(platform_complex),
        complex_plat_start=_frozen(complex_plat_start),
        complex_plats=_frozen(complex_plats),
        rule_trip=_frozen(np.array([r.from_trip_idx for r in named], dtype=np.int32)),
        rule_platform=_frozen(np.array([r.from_platform_idx for r in named], dtype=np.int32)),
        rule_bits=_frozen(np.array(rule_bits, dtype=np.uint8)),
    )
    _BASES[snapshot] = base
    return base


def _flatten_by(keys: I32, values: I32, n: int) -> tuple[I32, I32]:
    """Group ``values`` by ``keys`` (0..n-1), keeping their order within a group."""
    order = np.argsort(keys, kind="stable")
    counts = np.bincount(keys, minlength=n)
    start = np.zeros(n + 1, dtype=np.int32)
    np.cumsum(counts, out=start[1:])
    return start, values[order].astype(np.int32)


@njit(cache=False, nogil=True)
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


_HASH_MOD = 2147483647  # 2**31 - 1


@njit(cache=False, nogil=True)
def _trip_keys(
    trip_first: I32, trip_count: I32, mode_idx: U8, platform_idx: I32, access: U8
) -> I64:
    """A hash of each trip's grouping key (mode, platforms, boarding and alighting types)."""
    keys = np.zeros(len(trip_first), dtype=np.int64)
    for t in range(len(trip_first)):
        h1 = np.int64(mode_idx[t]) + 1
        h2 = np.int64(trip_count[t]) + 7
        f = trip_first[t]
        for e in range(f, f + trip_count[t]):
            p = np.int64(platform_idx[e]) + 1
            a = np.int64(access[e]) + 1
            h1 = (h1 * 1000003 + p) % _HASH_MOD
            h1 = (h1 * 1000003 + a) % _HASH_MOD
            h2 = (h2 * 999983 + p) % _HASH_MOD
            h2 = (h2 * 999983 + a) % _HASH_MOD
        keys[t] = h1 * 2147483648 + h2
    return keys


@njit(cache=False, nogil=True)
def _same_key(
    t: int, u: int, trip_first: I32, trip_count: I32, mode_idx: U8, platform_idx: I32, access: U8
) -> bool:
    if mode_idx[t] != mode_idx[u] or trip_count[t] != trip_count[u]:
        return False
    a, b = trip_first[t], trip_first[u]
    for i in range(trip_count[t]):
        if platform_idx[a + i] != platform_idx[b + i] or access[a + i] != access[b + i]:
            return False
    return True


@njit(cache=False, nogil=True)
def _groups(
    order: I32,
    keys: I64,
    trip_first: I32,
    trip_count: I32,
    mode_idx: U8,
    platform_idx: I32,
    access: U8,
    n_trips: int,
) -> I32:
    """Per trip, its group: the smallest trip index with the same key (-1 for trips not in
    ``order``). ``order`` lists the trips by key hash, then index."""
    group = np.full(n_trips, -1, dtype=np.int32)
    heads = np.zeros(len(order), dtype=np.int32)
    m = len(order)
    i = 0
    while i < m:
        j = i + 1
        while j < m and keys[order[j]] == keys[order[i]]:
            j += 1
        n_heads = 0
        for k in range(i, j):
            t = order[k]
            found = -1
            for h in range(n_heads):
                if _same_key(t, heads[h], trip_first, trip_count, mode_idx, platform_idx, access):
                    found = heads[h]
                    break
            if found < 0:
                heads[n_heads] = t
                n_heads += 1
                group[t] = t
            else:
                group[t] = found
        i = j
    return group


@njit(cache=False, nogil=True)
def _splits(
    trips: I32, group: I32, trip_first: I32, trip_count: I32, departure: F64, arrival: F64
) -> I32:
    """Per position in ``trips`` (grouped, each group by time), the pattern of its group it
    joins, numbered in order of creation: the first whose last trip it never runs ahead of at
    any stop, else a new one."""
    out = np.zeros(len(trips), dtype=np.int32)
    last = np.zeros(len(trips), dtype=np.int32)
    i = 0
    m = len(trips)
    while i < m:
        j = i + 1
        while j < m and group[trips[j]] == group[trips[i]]:
            j += 1
        n_splits = 0
        for k in range(i, j):
            t = trips[k]
            b = trip_first[t]
            n = trip_count[t]
            chosen = -1
            for s in range(n_splits):
                a = trip_first[last[s]]
                fits = True
                for x in range(n):
                    if departure[b + x] < departure[a + x] or arrival[b + x] < arrival[a + x]:
                        fits = False
                        break
                if fits:
                    chosen = s
                    break
            if chosen < 0:
                chosen = n_splits
                n_splits += 1
            last[chosen] = t
            out[k] = chosen
        i = j
    return out


@njit(cache=False, nogil=True)
def _rule_flags(
    rule_trip: I32,
    rule_platform: I32,
    rule_bits: U8,
    trip_first: I32,
    trip_count: I32,
    platform_idx: I32,
    n_events: int,
    n_trips: int,
) -> tuple[U8, I32, I32]:
    """Per stop event, the bits of the trip-specific rules for its trip at its (effective)
    platform; per trip, the last position with a favourable and with an unfavourable bit."""
    flags = np.zeros(n_events, dtype=np.uint8)
    fav_until = np.full(n_trips, -1, dtype=np.int32)
    unfav_until = np.full(n_trips, -1, dtype=np.int32)
    for i in range(len(rule_trip)):
        t = rule_trip[i]
        f = trip_first[t]
        for e in range(f, f + trip_count[t]):
            if platform_idx[e] == rule_platform[i]:
                flags[e] |= rule_bits[i]
    for i in range(len(rule_trip)):
        t = rule_trip[i]
        f = trip_first[t]
        for pos in range(trip_count[t]):
            bits = flags[f + pos]
            if bits & 1:
                fav_until[t] = pos
            if bits & 2:
                unfav_until[t] = pos
    return flags, fav_until, unfav_until


class _Patterns(NamedTuple):
    n_patterns: int
    pat_stop_start: I32
    pat_stops: I32
    pat_trip_start: I32
    pat_trips: I32
    pat_len: I32
    pat_start: F64
    plat_pat_start: I32
    plat_pat_pattern: I32
    plat_pat_pos: I32


def _patterns(
    ev: EffectiveEvents,
    trip_first: I32,
    trip_count: I32,
    mode_idx: U8,
    trip_min_dep: F64,
    n_platforms: int,
) -> _Patterns:
    n_trips = len(trip_first)
    access = (ev.pickup + np.uint8(4) * ev.drop_off).astype(np.uint8)
    live = np.flatnonzero(ev.trip_cancelled == 0).astype(np.int32)
    keys = _trip_keys(trip_first, trip_count, mode_idx, ev.platform_idx, access)
    by_key = live[np.lexsort((live, keys[live]))].astype(np.int32)
    group = _groups(
        by_key, keys, trip_first, trip_count, mode_idx, ev.platform_idx, access, n_trips
    )
    del keys, by_key
    last_arrival = ev.arrival[trip_first + trip_count - 1] if n_trips else np.zeros(0)
    first_departure = ev.departure[trip_first] if n_trips else np.zeros(0)
    by_time = live[
        np.lexsort((live, last_arrival[live], first_departure[live], group[live]))
    ].astype(np.int32)
    split = _splits(by_time, group, trip_first, trip_count, ev.departure, ev.arrival)
    # Raw pattern numbers: groups by first trip, then splits in order of creation.
    raw_key = group[by_time].astype(np.int64) * (n_trips + 1) + split
    in_raw = np.argsort(raw_key, kind="stable")
    raw_trips = by_time[in_raw]
    raw_key = raw_key[in_raw]
    is_new = np.ones(len(raw_key), dtype=bool)
    is_new[1:] = raw_key[1:] != raw_key[:-1]
    raw_first = np.flatnonzero(is_new)
    raw_of_trip = np.cumsum(is_new) - 1
    n_patterns = len(raw_first)
    raw_size = np.diff(np.append(raw_first, len(raw_trips))).astype(np.int32)
    raw_start = (
        np.minimum.reduceat(trip_min_dep[raw_trips], raw_first)
        if n_patterns
        else np.zeros(0, dtype=np.float64)
    )
    order = np.lexsort((np.arange(n_patterns), raw_start))
    rank = np.empty(n_patterns, dtype=np.int64)
    rank[order] = np.arange(n_patterns)
    pat_trips = raw_trips[np.argsort(rank[raw_of_trip], kind="stable")].astype(np.int32)
    pat_size = raw_size[order]
    pat_len = (
        trip_count[raw_trips[raw_first[order]]].astype(np.int32)
        if n_patterns
        else np.zeros(0, dtype=np.int32)
    )
    pat_start = raw_start[order].astype(np.float64)
    pat_trip_start = np.zeros(n_patterns + 1, dtype=np.int32)
    np.cumsum(pat_size, out=pat_trip_start[1:])
    pat_stop_start = np.zeros(n_patterns + 1, dtype=np.int32)
    np.cumsum(pat_len, out=pat_stop_start[1:])
    total = int(pat_stop_start[-1])
    stop_pattern = np.repeat(np.arange(n_patterns, dtype=np.int32), pat_len)
    stop_pos = (np.arange(total, dtype=np.int32) - pat_stop_start[stop_pattern]).astype(np.int32)
    if n_patterns:
        heads = pat_trips[pat_trip_start[:-1]]
        pat_stops = ev.platform_idx[trip_first[heads][stop_pattern] + stop_pos].astype(np.int32)
    else:
        pat_stops = np.zeros(0, dtype=np.int32)
    plat_pat_start, plat_pat_pattern = _flatten_by(pat_stops, stop_pattern, n_platforms)
    _, plat_pat_pos = _flatten_by(pat_stops, stop_pos, n_platforms)
    return _Patterns(
        n_patterns, pat_stop_start, pat_stops, pat_trip_start, pat_trips, pat_len, pat_start,
        plat_pat_start, plat_pat_pattern, plat_pat_pos,
    )  # fmt: skip


def build_timetable(
    snapshot: TimetableSnapshot,
    trip_index: Mapping[str, int] | None = None,
    overlay: Overlay | None = None,
    planned: Timetable | None = None,
) -> Timetable:
    """The timetable of ``snapshot``, planned or with ``overlay``. ``trip_index`` resolves a
    ``RealtimeOverlay``'s trip ids (default: the snapshot's own index). With ``planned`` (the
    planned timetable of the same snapshot), arrays the overlay leaves unchanged are shared
    with it."""
    if planned is not None and planned.snapshot is not snapshot:
        raise ValueError("the planned timetable belongs to another snapshot")
    trips = snapshot.trips
    n_trips = len(trips)
    n_events = snapshot.events.length
    check_trip_layout(trips, n_events)
    ev = (
        planned_events(snapshot)
        if overlay is None
        else apply_overlay(snapshot, overlay, trip_index)
    )
    base = timetable_base(snapshot)
    trip_first = trips.first_event
    trip_count = trips.event_count

    # Earliest and latest departure of each trip (check_trip_layout: consecutive runs in order).
    if planned is not None and ev.departure is planned.ev.departure:
        trip_min_dep, trip_max_dep = planned.a.trip_min_dep, planned.a.trip_max_dep
    elif n_trips:
        trip_min_dep = _frozen(np.minimum.reduceat(ev.departure, trip_first).astype(np.float64))
        trip_max_dep = _frozen(np.maximum.reduceat(ev.departure, trip_first).astype(np.float64))
    else:
        trip_min_dep = np.zeros(0, dtype=np.float64)
        trip_max_dep = np.zeros(0, dtype=np.float64)

    pats = _patterns(
        ev, trip_first, trip_count, base.trip_mode_idx, trip_min_dep, len(snapshot.platforms)
    )

    # Trip-specific official rules, on the effective (realtime) platforms.
    if planned is not None and ev.platform_idx is planned.ev.platform_idx:
        event_rule_flags = planned.a.event_rule_flags
        fav_until, unfav_until = planned.a.fav_until, planned.a.unfav_until
    else:
        event_rule_flags, fav_until, unfav_until = _rule_flags(
            base.rule_trip, base.rule_platform, base.rule_bits, trip_first, trip_count,
            ev.platform_idx, n_events, n_trips,
        )  # fmt: skip
    next_fav = _next_fav(
        pats.pat_trip_start, pats.pat_trips, pats.pat_len, trip_first, fav_until, n_events
    )

    arrays = TTArrays(
        arrival=ev.arrival,
        departure=ev.departure,
        platform_idx=ev.platform_idx,
        pickup=ev.pickup,
        drop_off=ev.drop_off,
        trip_first=trip_first,
        platform_complex=base.platform_complex,
        complex_plat_start=base.complex_plat_start,
        complex_plats=base.complex_plats,
        pat_stop_start=pats.pat_stop_start,
        pat_stops=pats.pat_stops,
        pat_trip_start=pats.pat_trip_start,
        pat_trips=pats.pat_trips,
        plat_pat_start=pats.plat_pat_start,
        plat_pat_pattern=pats.plat_pat_pattern,
        plat_pat_pos=pats.plat_pat_pos,
        trip_mode_idx=base.trip_mode_idx,
        event_rule_flags=event_rule_flags,
        fav_until=fav_until,
        unfav_until=unfav_until,
        next_fav=next_fav,
        trip_min_dep=trip_min_dep,
        trip_max_dep=trip_max_dep,
        pat_start=pats.pat_start,
    )
    for array in arrays:  # one array type for every timetable: the search compiles once
        if array.flags.writeable:
            array.flags.writeable = False
    return Timetable(
        snapshot=snapshot,
        overlay=overlay,
        ev=ev,
        trip_mode=base.trip_mode,
        mode_names=base.mode_names,
        pattern_count=pats.n_patterns,
        a=arrays,
    )
