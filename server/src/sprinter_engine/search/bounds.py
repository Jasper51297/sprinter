"""A lower bound on the travel time between two station complexes (arrive by, decision D24).

An arrive-by search needs to know the latest departure that could still arrive by the deadline:
no journey takes less than ``shortest_ride_s`` from its origin to its destination, so nothing
leaving later than ``deadline − shortest_ride_s`` can arrive in time.

The bound is a shortest path over the complexes. Each edge is the shortest ride between two
consecutive stops of any trip of one mode in the timetable (arrival at the next stop − departure
from this one, with realtime times when the timetable has them; never below 0), over every
service date of the snapshot. Dwell times at stops passed through, changes (0 s here) and
boarding or alighting restrictions are left out, so the bound never exceeds a real journey's
travel time. A query that leaves modes out (decision D34) uses only the edges of the other
modes, so its bound is never below the one over every mode and still never exceeds a journey
that boards only the modes it keeps.
The edges are computed once per timetable (``RideGraph``, kept with it, built under one lock so
two searches never build the same graph); each query then runs Dijkstra from its origin. A
compiled pass takes the shortest ride per stop position of each pattern (its trips share their
platforms and their mode) and the rides of cancelled trips one by one, so the graph needs memory
in proportion to the patterns' stops, not to the stop events.
"""

from __future__ import annotations

import heapq
import math
import threading
from dataclasses import dataclass

import numpy as np
from numba import njit

from ..types import F64, I32, U8
from .timetable import Timetable

_KEY = "ride-graph"
_BUILD = threading.Lock()
"""Serialises ride-graph builds (of any timetable); a built graph is read without it."""


@dataclass(frozen=True, slots=True)
class RideGraph:
    """The shortest ride between consecutive stops per pair of complexes and mode, grouped by
    the complex left (``start[c]:start[c + 1]`` index ``to``, ``mode`` and ``seconds``; ``mode``
    holds values of ``TTArrays.trip_mode_idx``)."""

    start: I32
    to: I32
    mode: U8
    seconds: F64


def ride_graph(tt: Timetable) -> RideGraph:
    """The timetable's ride graph, built on first use and kept with the timetable."""
    cached = tt.cache.get(_KEY)
    if isinstance(cached, RideGraph):
        return cached
    with _BUILD:
        cached = tt.cache.get(_KEY)
        if isinstance(cached, RideGraph):
            return cached
        graph = _build(tt)
        tt.cache[_KEY] = graph
        return graph


@njit(cache=False, nogil=True)
def _rides(
    pat_stop_start: I32,
    pat_stops: I32,
    pat_trip_start: I32,
    pat_trips: I32,
    trip_first: I32,
    trip_count: I32,
    trip_mode_idx: U8,
    cancelled: U8,
    platform_idx: I32,
    platform_complex: I32,
    arrival: F64,
    departure: F64,
) -> tuple[I32, I32, U8, F64]:
    """Every ride between consecutive stops in two different complexes, with its mode: per
    pattern and stop position the shortest over its trips, and each cancelled trip's own."""
    n = len(pat_stops)
    for t in range(len(trip_first)):
        if cancelled[t] != 0:
            n += trip_count[t]
    frm = np.empty(n, dtype=np.int32)
    to = np.empty(n, dtype=np.int32)
    mode = np.empty(n, dtype=np.uint8)
    ride = np.empty(n, dtype=np.float64)
    k = 0
    for p in range(len(pat_stop_start) - 1):
        s0 = pat_stop_start[p]
        m = trip_mode_idx[pat_trips[pat_trip_start[p]]]
        for pos in range(pat_stop_start[p + 1] - s0 - 1):
            a = platform_complex[pat_stops[s0 + pos]]
            b = platform_complex[pat_stops[s0 + pos + 1]]
            if a == b:
                continue
            best = np.inf
            for i in range(pat_trip_start[p], pat_trip_start[p + 1]):
                e = trip_first[pat_trips[i]] + pos
                best = min(best, max(0.0, arrival[e + 1] - departure[e]))
            frm[k], to[k], mode[k], ride[k] = a, b, m, best
            k += 1
    for t in range(len(trip_first)):
        if cancelled[t] == 0:
            continue
        for e in range(trip_first[t], trip_first[t] + trip_count[t] - 1):
            a = platform_complex[platform_idx[e]]
            b = platform_complex[platform_idx[e + 1]]
            if a != b:
                frm[k], to[k], mode[k] = a, b, trip_mode_idx[t]
                ride[k] = max(0.0, arrival[e + 1] - departure[e])
                k += 1
    return frm[:k], to[:k], mode[:k], ride[:k]


def _build(tt: Timetable) -> RideGraph:
    a = tt.a
    n_complexes = len(tt.snapshot.complexes)
    frm, to, mode, ride = _rides(
        a.pat_stop_start, a.pat_stops, a.pat_trip_start, a.pat_trips, a.trip_first,
        tt.snapshot.trips.event_count, a.trip_mode_idx, tt.ev.trip_cancelled, a.platform_idx,
        a.platform_complex, a.arrival, a.departure,
    )  # fmt: skip
    # One edge per (complex left, complex reached, mode): the shortest ride.
    key = (frm.astype(np.int64) * n_complexes + to) * 256 + mode
    order = np.lexsort((ride, key))
    key, ride = key[order], ride[order]
    first = np.ones(len(key), dtype=bool)
    first[1:] = key[1:] != key[:-1]
    key, ride = key[first], ride[first]
    pair = key // 256
    frm_unique = pair // n_complexes
    start = np.zeros(n_complexes + 1, dtype=np.int32)
    np.add.at(start, frm_unique + 1, 1)
    return RideGraph(
        start=np.cumsum(start).astype(np.int32),
        to=(pair % n_complexes).astype(np.int32),
        mode=(key % 256).astype(np.uint8),
        seconds=ride.astype(np.float64),
    )


def shortest_ride_s(
    tt: Timetable, origin: int, destination: int, left_out: tuple[int, ...] = ()
) -> float:
    """A lower bound on the travel time of any journey from ``origin`` to ``destination``
    (complex indices) that boards no trip of a mode ``left_out`` (values of
    ``TTArrays.trip_mode_idx``); ``math.inf`` when no sequence of such rides connects them, 0
    for one complex."""
    if origin == destination:
        return 0.0
    graph = ride_graph(tt)
    best = {origin: 0.0}
    heap = [(0.0, origin)]
    while heap:
        dist, c = heapq.heappop(heap)
        if c == destination:
            return dist
        if dist > best.get(c, math.inf):
            continue
        for i in range(int(graph.start[c]), int(graph.start[c + 1])):
            if left_out and int(graph.mode[i]) in left_out:
                continue
            nxt = int(graph.to[i])
            d = dist + float(graph.seconds[i])
            if d < best.get(nxt, math.inf):
                best[nxt] = d
                heapq.heappush(heap, (d, nxt))
    return math.inf
