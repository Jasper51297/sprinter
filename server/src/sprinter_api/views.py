"""JSON views the API builds around engine results: names for a result's indices, and the
station picker list with positions, other names and the nearest-station flag. The shapes are the
contracts in ``sprinter_contracts.search`` (``SearchLookup``, ``StationOption``)."""

from __future__ import annotations

import math
import unicodedata
from collections.abc import Mapping, Sequence
from typing import Any

from sprinter_engine.types import (
    Complex,
    Itinerary,
    PlatformState,
    RideLeg,
    SearchResult,
    TimetableSnapshot,
)


def build_lookup(snapshot: TimetableSnapshot, result: SearchResult) -> dict[str, Any]:
    """Names for the stations, platforms and trips the itineraries mention (and nothing else).
    Keys are snapshot row indices as text, in ascending order."""
    complexes: dict[int, dict[str, Any]] = {}
    platforms: dict[int, dict[str, Any]] = {}
    trips: dict[int, dict[str, Any]] = {}

    def add_complex(idx: int) -> None:
        if 0 <= idx < len(snapshot.complexes):
            c = snapshot.complexes[idx]
            complexes[idx] = {"id": c.id, "name": c.name, "iffCode": c.iff_code}

    def add_platform(idx: int | None) -> None:
        if idx is None or not 0 <= idx < len(snapshot.platforms):
            return
        p = snapshot.platforms[idx]
        platforms[idx] = {"id": p.id, "code": p.code, "mode": p.mode, "complexIdx": p.complex_idx}
        add_complex(p.complex_idx)

    def add_state(state: PlatformState) -> None:
        add_platform(state.planned_idx)
        add_platform(state.actual_idx)

    def add_trip(idx: int) -> None:
        if not 0 <= idx < len(snapshot.trips):
            return
        t = snapshot.trips[idx]
        route = snapshot.routes[t.route_idx] if 0 <= t.route_idx < len(snapshot.routes) else None
        trips[idx] = {
            "id": t.id,
            "trainNumber": t.train_number,
            "product": t.product,
            "headsign": t.headsign,
            "mode": route.mode if route is not None else "rail",
            "serviceDate": t.service_date,
        }

    def add_itinerary(it: Itinerary) -> None:
        for leg in it.legs:
            add_state(leg.from_)
            add_state(leg.to)
            if isinstance(leg, RideLeg):
                add_trip(leg.trip_idx)
            else:
                add_complex(leg.complex_idx)
                add_trip(leg.inbound_trip_idx)
                add_trip(leg.onward_trip_idx)

    for it in (*result.baseline, *result.aggressive):
        add_itinerary(it)
    return {
        "complexes": {str(k): complexes[k] for k in sorted(complexes)},
        "platforms": {str(k): platforms[k] for k in sorted(platforms)},
        "trips": {str(k): trips[k] for k in sorted(trips)},
    }


def collation_key(name: str) -> str:
    """Case- and accent-insensitive order, close to the app's ``Intl.Collator('nl')`` with
    ``sensitivity: 'base'`` (Python has no ICU collation; punctuation may order differently).
    Names that compare equal keep their snapshot order (the sort is stable)."""
    base = "".join(
        ch for ch in unicodedata.normalize("NFKD", name) if not unicodedata.combining(ch)
    )
    return base.casefold()


UNNAMED: frozenset[str] = frozenset({"onbekend"})
"""Stop-area names that name no place ('unknown': RET metro stop areas in GTFS-NL), compared
without case. The app does not offer such a station as the nearest one."""


def _position(c: Complex) -> tuple[float | None, float | None]:
    """The complex's position to 5 decimals (about 1 m); none for 0, 0, which GTFS-NL gives the
    stations abroad, or for a value that is not a finite number."""
    if not (math.isfinite(c.lat) and math.isfinite(c.lon)) or (c.lat == 0 and c.lon == 0):
        return None, None
    return round(c.lat, 5), round(c.lon, 5)


def station_options(
    snapshot: TimetableSnapshot, aliases: Mapping[str, Sequence[str]] | None = None
) -> list[dict[str, Any]]:
    """Every station complex of the snapshot, sorted by name (``StationOption``): its position,
    its other names (``aliases``: those configured for its lower-case NS code, then the names of
    the stop areas merged into it, each once and never its own name) and whether the app must
    never offer it as the nearest station (no position, or no real name)."""
    known = aliases or {}
    options = []
    for c in snapshot.complexes:
        lat, lon = _position(c)
        code = c.iff_code
        others: list[str] = []
        seen = {c.name.strip().casefold()}
        for other in (*([] if code is None else known.get(code.lower(), ())), *c.other_names):
            if other.strip().casefold() not in seen:
                seen.add(other.strip().casefold())
                others.append(other)
        options.append(
            {
                "id": c.id,
                "name": c.name,
                "code": code,
                "lat": lat,
                "lon": lon,
                "aliases": others,
                "nearestExcluded": lat is None or c.name.strip().casefold() in UNNAMED,
            }
        )
    return sorted(options, key=lambda o: collation_key(str(o["name"])))
