"""JSON views the API builds around engine results: names for a result's indices (with each
ride's line, decision D33), the station picker list with positions, other names, modes and the
nearest-station flag, and the modes of the timetable (decision D34). The shapes are the
contracts in ``sprinter_contracts.search`` (``SearchLookup``, ``StationOption``,
``TimetableStatus``)."""

from __future__ import annotations

import math
import unicodedata
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from sprinter_engine.types import (
    Complex,
    Itinerary,
    PlatformState,
    RideLeg,
    SearchResult,
    TimetableSnapshot,
)


def line_of(mode: str, short_name: str | None) -> str | None:
    """The line a ride shows (decision D33): a metro's, tram's or bus's route short name; a
    train's only when it holds a digit ('IC37', 'RB51'), since one without ('Sprinter',
    'Intercity', 'Eurostar') names the product, not a line. None for an empty name."""
    name = (short_name or "").strip()
    if not name or (mode == "rail" and not any(ch.isdigit() for ch in name)):
        return None
    return name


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
        mode = route.mode if route is not None else "rail"
        trips[idx] = {
            "id": t.id,
            "trainNumber": t.train_number,
            "product": t.product,
            "line": None if route is None else line_of(str(mode), route.short_name),
            "headsign": t.headsign,
            "mode": mode,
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


EVENT_CHUNK = 1 << 20
"""Stop events read at a time by ``complex_modes`` (keeps its temporary arrays small)."""


def timetable_modes(snapshot: TimetableSnapshot) -> list[str]:
    """The modes of the snapshot's trips, sorted by name (``TimetableStatus.modes``)."""
    used = np.unique(snapshot.trips.route_idx)
    return sorted({str(snapshot.routes[int(r)].mode) for r in used})


def complex_modes(snapshot: TimetableSnapshot) -> list[list[str]]:
    """Per complex, its modes sorted by name: the modes of the trips that let passengers board
    or alight at one of its platforms (board: pickup 0 at a stop before the trip's last;
    alight: drop-off 0 at a stop after its first), as the search does. A bus at a GTFS-NL stop
    served by tram and bus (a tram platform) counts as bus. Empty for a complex where no trip
    lets anyone board or alight (stops served only on demand, pickup and drop-off type 2 or
    3)."""
    platforms = snapshot.platforms
    trips = snapshot.trips
    route_mode = [str(r.mode) for r in snapshot.routes]
    names = timetable_modes(snapshot)
    ids = {m: i for i, m in enumerate(names)}
    per_route = np.fromiter(
        (ids.get(m, 0) for m in route_mode), dtype=np.uint8, count=len(route_mode)
    )
    per_trip = (
        per_route[trips.route_idx] if len(per_route) else np.zeros(len(trips), dtype=np.uint8)
    )
    served = np.zeros((len(platforms), len(names)), dtype=bool)
    events = snapshot.events
    first_event = trips.first_event
    last_event = first_event + trips.event_count - 1
    for lo in range(0, events.length, EVENT_CHUNK):
        hi = min(lo + EVENT_CHUNK, events.length)
        trip = events.trip_idx[lo:hi]
        at = np.arange(lo, hi)
        usable = ((events.pickup[lo:hi] == 0) & (at != last_event[trip])) | (
            (events.drop_off[lo:hi] == 0) & (at != first_event[trip])
        )
        served[events.platform_idx[lo:hi][usable], per_trip[trip[usable]]] = True
    held = np.zeros((len(snapshot.complexes), len(names)), dtype=bool)
    complex_of = np.fromiter(
        (p.complex_idx for p in platforms), dtype=np.intp, count=len(platforms)
    )
    np.logical_or.at(held, complex_of, served)
    return [[names[j] for j in np.flatnonzero(row)] for row in held]


def station_options(
    snapshot: TimetableSnapshot, aliases: Mapping[str, Sequence[str]] | None = None
) -> list[dict[str, Any]]:
    """Every station complex of the snapshot where some trip lets passengers board or alight,
    sorted by name (``StationOption``): its position, its other names (``aliases``: those
    configured for its lower-case NS code, then the names of the stop areas merged into it,
    each once and never its own name), its modes (``complex_modes``) and whether the app must
    never offer it as the nearest station (no position, or no real name). A complex served only
    on demand is left out, so the app neither offers it nor finds it nearest."""
    known = aliases or {}
    modes = complex_modes(snapshot)
    options = []
    for idx, c in enumerate(snapshot.complexes):
        if not modes[idx]:
            continue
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
                "modes": modes[idx],
            }
        )
    return sorted(options, key=lambda o: collation_key(str(o["name"])))
