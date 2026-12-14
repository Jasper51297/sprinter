"""A lower bound on the travel time between two station complexes (arrive by, decision D24).

An arrive-by search needs to know the latest departure that could still arrive by the deadline:
no journey takes less than ``shortest_ride_s`` from its origin to its destination, so nothing
leaving later than ``deadline − shortest_ride_s`` can arrive in time.

The bound is a shortest path over the complexes. Each edge is the shortest ride between two
consecutive stops of any trip in the timetable (arrival at the next stop − departure from this
one, with realtime times when the timetable has them; never below 0), over every service date
of the snapshot. Dwell times at stops passed through, changes (0 s here) and boarding or
alighting restrictions are left out, so the bound never exceeds a real journey's travel time.
The edges are computed once per timetable (``RideGraph``, kept with it, built under one lock so
two searches never build the same graph); each query then runs Dijkstra from its origin.
"""

from __future__ import annotations

import heapq
import math
import threading
from dataclasses import dataclass

import numpy as np

from ..types import F64, I32
from .timetable import Timetable

_KEY = "ride-graph"
_BUILD = threading.Lock()
"""Serialises ride-graph builds (of any timetable); a built graph is read without it."""


@dataclass(frozen=True, slots=True)
class RideGraph:
    """The shortest ride between consecutive stops per pair of complexes, grouped by the
    complex left (``start[c]:start[c + 1]`` index ``to`` and ``seconds``)."""

    start: I32
    to: I32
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


def _build(tt: Timetable) -> RideGraph:
    a = tt.a
    n_complexes = len(tt.snapshot.complexes)
    trip_of = tt.snapshot.events.trip_idx
    same = trip_of[1:] == trip_of[:-1]
    frm = a.platform_complex[a.platform_idx[:-1]][same].astype(np.int64)
    to = a.platform_complex[a.platform_idx[1:]][same].astype(np.int64)
    ride = np.maximum(0.0, a.arrival[1:] - a.departure[:-1])[same]
    moves = frm != to
    frm, to, ride = frm[moves], to[moves], ride[moves]
    key = frm * n_complexes + to
    order = np.lexsort((ride, key))
    key, ride = key[order], ride[order]
    first = np.ones(len(key), dtype=bool)
    first[1:] = key[1:] != key[:-1]
    key, ride = key[first], ride[first]
    frm_unique = key // n_complexes
    start = np.zeros(n_complexes + 1, dtype=np.int32)
    np.add.at(start, frm_unique + 1, 1)
    return RideGraph(
        start=np.cumsum(start).astype(np.int32),
        to=(key % n_complexes).astype(np.int32),
        seconds=ride.astype(np.float64),
    )


def shortest_ride_s(tt: Timetable, origin: int, destination: int) -> float:
    """A lower bound on any journey's travel time from ``origin`` to ``destination`` (complex
    indices); ``math.inf`` when no sequence of rides connects them, 0 for one complex."""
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
            nxt = int(graph.to[i])
            d = dist + float(graph.seconds[i])
            if d < best.get(nxt, math.inf):
                best[nxt] = d
                heapq.heappush(heap, (d, nxt))
    return math.inf
