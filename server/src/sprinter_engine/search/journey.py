"""Journeys: the rides of a search label chain, and Pareto filtering of journeys."""

from __future__ import annotations

import functools
import math
from dataclasses import dataclass

from .raptor import Label, State
from .timetable import Timetable


@dataclass(frozen=True, slots=True)
class Ride:
    trip: int
    board_event: int
    alight_event: int


@dataclass(frozen=True, slots=True)
class Journey:
    rides: tuple[Ride, ...]
    dep: float
    """Departure of the first ride and arrival of the last (effective times)."""
    arr: float
    transfers: int
    band: int
    """Worst slack band as the search saw it (0 when the pass ignores bands)."""


def journey_of(label: Label, state: State, tt: Timetable) -> Journey:
    rides: list[Ride] = []
    i = label.idx
    while i >= 0 and state.lab_board[i] >= 0:
        rides.append(
            Ride(int(state.lab_trip[i]), int(state.lab_board[i]), int(state.lab_alight[i]))
        )
        i = int(state.lab_parent[i])
    rides.reverse()
    return Journey(
        rides=tuple(rides),
        dep=float(tt.departure[rides[0].board_event]),
        arr=label.arr,
        transfers=len(rides) - 1,
        band=label.band,
    )


def dominates(a: Journey, b: Journey, use_band: bool, window_end: float = math.inf) -> bool:
    """a is at least as good as b: leaves no earlier, arrives no later, no more transfers (and
    band). A journey leaving after the query window never beats one leaving inside it."""
    return (
        a.dep >= b.dep
        and a.arr <= b.arr
        and a.transfers <= b.transfers
        and (not use_band or a.band <= b.band)
        and (a.dep <= window_end or b.dep > window_end)
    )


def _order(a: Journey, b: Journey) -> int:
    x = (b.dep - a.dep) or (a.arr - b.arr) or (a.transfers - b.transfers) or (a.band - b.band)
    return (x > 0) - (x < 0)


def pareto(journeys: list[Journey], use_band: bool, window_end: float = math.inf) -> list[Journey]:
    """The non-dominated journeys; of equal ones the first (after sorting) is kept."""
    ordered = sorted(journeys, key=functools.cmp_to_key(_order))
    kept: list[Journey] = []
    for j in ordered:
        if not any(dominates(k, j, use_band, window_end) for k in kept):
            kept.append(j)
    return kept


def deadline_front(journeys: list[Journey], use_band: bool) -> list[Journey]:
    """Arrive by (decision D24), for journeys that all arrive in time: a journey is kept unless
    another leaves no earlier with no more transfers (and, with ``use_band``, no worse band); of
    journeys equal on those, the one arriving first (then the first given) is kept. So for each
    number of transfers it keeps the latest departure, when no journey with fewer transfers
    leaves as late. Latest departure first."""
    ordered = sorted(
        journeys, key=lambda j: (-j.dep, j.transfers, j.band if use_band else 0, j.arr)
    )
    kept: list[Journey] = []
    for j in ordered:
        if not any(
            k.dep >= j.dep and k.transfers <= j.transfers and (not use_band or k.band <= j.band)
            for k in kept
        ):
            kept.append(j)
    return kept
