"""Test helper: an exhaustive reference for the search, by plain recursion over stop events (no
RAPTOR, no labels, no patterns). The property tests check that pass 1 finds exactly its Pareto
front and that pass 2 matches or beats every point of the front computed with the pass-2 change
times."""

from __future__ import annotations

import math
from collections.abc import Callable, Collection

from ..realtime.overlay import EffectiveEvents
from ..types import TimetableSnapshot

Front = list[tuple[float, float, int]]
"""(departure, arrival, rides) points."""

Needed = Callable[[int, int, int, int, float], float | None]


def reference_front(
    snap: TimetableSnapshot,
    ev: EffectiveEvents,
    needed: Needed,
    origin: int,
    destination: int,
    window_start: float,
    window_end: float,
    max_rides: int,
    board_until: float = math.inf,
    modes: Collection[str] | None = None,
) -> Front:
    """Every journey that boards at the origin inside the window, rides, changes only where
    ``needed`` allows (needed ≤ departure − arrival, boarding and alighting permitted, never to
    the same trip), boards no train leaving after ``board_until`` and no trip whose mode is not
    in ``modes`` (None: every mode), never gets off at the origin again, and ends at the
    destination. Returns the Pareto front over (leave later, arrive earlier, fewer rides)."""
    trip_of = snap.events.trip_idx
    platform_complex = [p.complex_idx for p in snap.platforms]
    route_mode = [str(r.mode) for r in snap.routes]
    trip_route = snap.trips.route_idx

    def complex_of(e: int) -> int:
        return platform_complex[int(ev.platform_idx[e])]

    def last_of(e: int) -> int:
        t = snap.trips[int(trip_of[e])]
        return t.first_event + t.event_count - 1

    def allowed(e: int) -> bool:
        return modes is None or route_mode[int(trip_route[int(trip_of[e])])] in modes

    boardable: list[list[int]] = [[] for _ in snap.complexes]
    for e in range(snap.events.length):
        if ev.pickup[e] == 0 and e < last_of(e) and allowed(e):
            boardable[complex_of(e)].append(e)
    memo: dict[tuple[int, int], float] = {}

    def ride(b: int, rides: int) -> float:
        """Earliest arrival riding from boarding event b, with ``rides`` rides (this one too)."""
        best = math.inf
        for a in range(b + 1, last_of(b) + 1):
            if ev.drop_off[a] != 0:
                continue
            c = complex_of(a)
            if c == destination:
                best = min(best, float(ev.arrival[a]))
            elif c != origin and rides > 1:
                best = min(best, change(a, rides - 1))
        return best

    def change(a: int, rides: int) -> float:
        """Earliest arrival after getting off at event a, with at most ``rides`` more rides."""
        key = (a, rides)
        if key in memo:
            return memo[key]
        best = math.inf
        for b in boardable[complex_of(a)]:
            if trip_of[b] == trip_of[a] or float(ev.departure[b]) > board_until:
                continue
            n = needed(
                int(ev.platform_idx[a]),
                int(ev.platform_idx[b]),
                int(trip_of[a]),
                int(trip_of[b]),
                float(ev.arrival[a]),
            )
            if n is None or not (float(ev.departure[b]) - float(ev.arrival[a]) >= n):
                continue
            best = min(best, ride(b, rides))
        memo[key] = best
        return best

    points: Front = []
    for b in boardable[origin]:
        dep = float(ev.departure[b])
        if dep < window_start or dep > window_end:
            continue
        for r in range(1, max_rides + 1):
            arr = ride(b, r)
            if arr < math.inf:
                points.append((dep, arr, r))
    return pareto_front(points)


def pareto_front(points: Front) -> Front:
    unique = list(dict.fromkeys(points))
    kept = [
        p
        for p in unique
        if not any(q != p and q[0] >= p[0] and q[1] <= p[1] and q[2] <= p[2] for q in unique)
    ]
    return sorted(kept)


def deadline_points(points: Front, deadline: float) -> Front:
    """Arrive by (decision D24): of the points arriving by ``deadline``, those that no other
    beats by leaving no earlier with no more rides (of equal ones, the earliest arrival). Given
    the Pareto front of ``reference_front``, this is per number of rides the latest departure
    arriving in time, when fewer rides do not leave as late."""
    in_time = list(dict.fromkeys(p for p in points if p[1] <= deadline))

    def beats(q: tuple[float, float, int], p: tuple[float, float, int]) -> bool:
        return q[0] >= p[0] and q[2] <= p[2] and (q[0] > p[0] or q[2] < p[2] or q[1] < p[1])

    return sorted(p for p in in_time if not any(beats(q, p) for q in in_time))
