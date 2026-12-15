"""Baseline comparison: does our pass 1 (official-style rules) give the same itineraries as NS's
own planner?

For each recording the engine searches the same station pair (matched on IFF code) with the
Running profile over the window from NS's first to its last departure, keeps the baseline
itineraries that use trains only and leave inside that window, and compares the two sets by
(departure, arrival, number of rides); train numbers are shown but not compared. A recording
agrees when at most ``tolerance`` itineraries differ. ``ns_faster``: at some departure time both
sides have, NS's earliest arrival is earlier than ours (we miss a connection NS makes).
``ours_faster``: the reverse (we accept a change NS refuses). Both are set for every recording,
also one that agrees within the tolerance."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from sprinter_contracts.baseline import BaselineRecording
from sprinter_engine.engine import SprinterEngine
from sprinter_engine.jsmath import num_str
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.types import Itinerary, Query, RideLeg, TimetableSnapshot


@dataclass(frozen=True)
class BaselineComparison:
    file: str
    agree: bool
    ns_faster: bool
    """NS has an itinerary arriving earlier than all of ours that leave at the same time."""
    ours_faster: bool
    tolerance: int
    """How many itineraries may be unmatched for the recording to agree."""
    missing: list[str] = field(default_factory=list)
    """Keys of NS itineraries whose departure, arrival and number of rides none of ours has."""
    extra: list[str] = field(default_factory=list)
    """Keys of our itineraries whose departure, arrival and number of rides none of NS's has."""
    detail: str | None = None
    """Why the recording could not be compared; None when it was."""


def itinerary_key(departure: float, arrival: float, trains: Sequence[str | None]) -> str:
    names = ">".join(t if t is not None else "?" for t in trains)
    return f"{num_str(departure)}|{num_str(arrival)}|{names}"


def _identity(key: str) -> str:
    """Identity used for agreement: departure, arrival and number of rides."""
    dep, arr, trains = key.split("|")
    return f"{dep}|{arr}|{len(trains.split('>'))}"


def _earliest_by_departure(keys: Sequence[str]) -> dict[str, float]:
    best: dict[str, float] = {}
    for key in keys:
        dep, arr, _ = key.split("|")
        a = float(arr)
        if a < best.get(dep, math.inf):
            best[dep] = a
    return best


def _our_key(it: Itinerary) -> str | None:
    rides = [leg for leg in it.legs if isinstance(leg, RideLeg)]
    if any(leg.mode != "rail" for leg in rides):
        return None  # NS answered train-only; itineraries using metro are not comparable
    return itinerary_key(it.departure, it.arrival, [leg.train_number for leg in rides])


def _arrives_earlier(a: dict[str, float], b: dict[str, float]) -> bool:
    return any(dep in b and arr < b[dep] for dep, arr in a.items())


def compare_recording(
    file: str,
    rec: BaselineRecording,
    snapshot: TimetableSnapshot,
    engine: SprinterEngine,
    tolerance: int = 1,
) -> BaselineComparison:
    def complex_of(code: str) -> str | None:
        return next(
            (
                c.id
                for c in snapshot.complexes
                if c.iff_code is not None and c.iff_code.lower() == code.lower()
            ),
            None,
        )

    frm = complex_of(rec.from_station)
    to = complex_of(rec.to_station)
    if frm is None or to is None:
        return BaselineComparison(
            file, False, False, False, tolerance, detail="station not in snapshot"
        )
    if not rec.itineraries:
        return BaselineComparison(
            file, False, False, False, tolerance, detail="NS returned no itineraries"
        )
    departures = [i.departure for i in rec.itineraries]
    first, last = min(departures), max(departures)
    max_transfers = max(4, *(i.transfers + 1 for i in rec.itineraries))
    result = engine.search(
        Query(frm, to, first, last - first, DEFAULT_PROFILES["running"], max_transfers)
    )
    ns = [itinerary_key(i.departure, i.arrival, i.train_numbers) for i in rec.itineraries]
    ours = [
        k
        for it in result.baseline
        if first <= it.departure <= last
        if (k := _our_key(it)) is not None
    ]
    ns_ids = {_identity(k) for k in ns}
    our_ids = {_identity(k) for k in ours}
    missing = [k for k in dict.fromkeys(ns) if _identity(k) not in our_ids]
    extra = [k for k in dict.fromkeys(ours) if _identity(k) not in ns_ids]
    ns_best = _earliest_by_departure(ns)
    our_best = _earliest_by_departure(ours)
    return BaselineComparison(
        file=file,
        agree=len(missing) + len(extra) <= tolerance,
        ns_faster=_arrives_earlier(ns_best, our_best),
        ours_faster=_arrives_earlier(our_best, ns_best),
        tolerance=tolerance,
        missing=missing,
        extra=extra,
    )


def describe_key(key: str, format_time: Callable[[float], str]) -> str:
    """An itinerary key as 'HH:MM→HH:MM 3567>2818'; ``format_time`` formats the epoch seconds
    (the command line passes Europe/Amsterdam local time)."""
    dep, arr, trains = key.split("|")
    return f"{format_time(float(dep))}→{format_time(float(arr))} {trains}"


def agreement(tolerances: Sequence[int]) -> str:
    """The comparison the recordings were judged by, e.g. 'at most 1 unmatched itinerary; matched
    by departure, arrival and number of rides'."""
    ts = sorted(set(tolerances))
    noun = "itinerary" if ts == [1] else "itineraries"
    return (
        f"at most {' or '.join(str(t) for t in ts)} unmatched {noun}; "
        "matched by departure, arrival and number of rides"
    )


def format_baseline(
    results: Sequence[BaselineComparison], format_time: Callable[[float], str], shown: int = 8
) -> str:
    """The report: agreement within tolerance, then the two classes counted over every recording
    (a recording within tolerance may still be one where NS is faster), then a ``DIFF`` line per
    recording outside the tolerance and a ``CLASS`` line per recording within it that has a class
    (at most ``shown`` of each)."""
    if not results:
        return "baseline skipped: no NS recordings (make verify-record)"
    agree = sum(1 for r in results if r.agree)
    differ = [r for r in results if not r.agree]
    classified = [r for r in results if r.agree and (r.ns_faster or r.ours_faster)]
    ns_faster = sum(1 for r in results if r.ns_faster)
    ours_faster = sum(1 for r in results if r.ours_faster)
    lines = [
        f"baseline {len(results)} NS recordings: {agree} agree within tolerance "
        f"({agreement([r.tolerance for r in results])}), {len(differ)} differ (target: all)",
        f"         over all {len(results)}: {ours_faster} where we accept a change NS refuses, "
        f"{ns_faster} where NS is faster (would be a missed connection)",
    ]

    def parts(r: BaselineComparison) -> list[str]:
        return [
            *([] if r.detail is None else [r.detail]),
            *(["NS FASTER"] if r.ns_faster else []),
            *(["OURS FASTER"] if r.ours_faster else []),
            *(f"NS only {describe_key(k, format_time)}" for k in r.missing),
            *(f"ours only {describe_key(k, format_time)}" for k in r.extra),
        ]

    lines += [f"  DIFF    {r.file}: {'; '.join(parts(r))}" for r in differ[:shown]]
    lines += [f"  CLASS   {r.file}: {'; '.join(parts(r))}" for r in classified[:shown]]
    return "\n".join(lines)
