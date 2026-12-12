"""JSON views the API builds around engine results: names for a result's indices, and the
station picker list. Ports of ``web/app/src/engine/lookup.ts``; the shapes are the contracts in
``sprinter_contracts.search`` (``SearchLookup``, ``StationOption``)."""

from __future__ import annotations

import unicodedata
from typing import Any

from sprinter_engine.types import (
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


def station_options(snapshot: TimetableSnapshot) -> list[dict[str, Any]]:
    """Every station complex of the snapshot, sorted by name."""
    options = [{"id": c.id, "name": c.name, "code": c.iff_code} for c in snapshot.complexes]
    return sorted(options, key=lambda o: collation_key(str(o["name"])))
