"""Fixture DSL: describe a small network in a few lines and get a TimetableSnapshot (and station
artefacts) without Arrow or real data.

    net = (
        network()
        .station("ut", "Utrecht Centraal", ["5a", "11a"])
        .station("asd", "Amsterdam Centraal", ["4"])
        .trip("IC 3567", [("ut", "5a", "14:31", "14:33"), ("asd", "4", "15:00")])
        .walk("ut", "5a", "11a", horizontal_m=120, stairs_down_rise_m=6, stairs_up_rise_m=6)
        .build()
    )

Times are GTFS-style 'HH:MM[:SS]' on the service date and may exceed 24:00. The DSL uses a fixed
UTC offset (default +1, Dutch winter time) and has no DST. Station keys become complex ids
'stoparea:<key>'; platforms become '<key>-<code>' for rail, '<key>-m' for metro stops without a
code, and '<key>-<mode>-<code>' or '<key>-<mode>' for the other stops.

A platform is named by its code, or by ``(code, mode)`` for a stop that is not rail with a code
or metro without one (``("A", "tram")``, ``(None, "bus")``). A station's stops without a mode
are metro without a code and rail with one, unless the station names its mode. In a trip, a
stop is first looked for among the stops of the trip's mode.

Every stop of a trip is a timing point (GTFS ``timepoint`` 1) unless the trip names its station
in ``approximate``: there the published times are an estimate (``timepoint`` 0).

The snapshot uses ``TEST_MODE_CONFIG`` unless ``network(modes=...)`` gives another mode
configuration (one with tram, for instance).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

import numpy as np

from sprinter_contracts.modes import ModeConfig
from sprinter_contracts.station import (
    Coverage,
    PathFeatures,
    PlatformPair,
    StationArtefact,
    StationPlatform,
)

from ..time_ams import days_from_civil
from ..types import (
    ChangeRule,
    Complex,
    Epoch,
    Mode,
    Platform,
    Route,
    StopEvents,
    TimetableSnapshot,
    Trip,
    TripTable,
)

TEST_MODE_CONFIG = ModeConfig.model_validate(
    {
        "format_version": 1,
        "cross_mode_change_s": 300,
        "modes": [
            {
                "mode": "rail",
                "enabled": True,
                "gtfs_route_types": [2],
                "conservative_change_s": 180,
                "door_close_lead_s": 20,
                "door_close_lead_verified": True,
                "source_note": "test copy of config/modes.yaml",
            },
            {
                "mode": "metro",
                "enabled": True,
                "gtfs_route_types": [1],
                "conservative_change_s": 120,
                "door_close_lead_s": 20,
                "door_close_lead_verified": False,
                "source_note": "test copy of config/modes.yaml",
            },
            {
                "mode": "tram",
                "enabled": True,
                "gtfs_route_types": [0],
                "conservative_change_s": 120,
                "door_close_lead_s": 10,
                "door_close_lead_verified": False,
                "source_note": "test copy of config/modes.yaml",
            },
            {
                "mode": "bus",
                "enabled": True,
                "gtfs_route_types": [3],
                "conservative_change_s": 180,
                "door_close_lead_s": 10,
                "door_close_lead_verified": False,
                "source_note": "test copy of config/modes.yaml",
            },
        ],
    }
)
"""The rail, metro, tram and bus entries of config/modes.yaml; the modes that file disables are
left out."""

_TIME = re.compile(r"(\d{1,2}):([0-5]\d)(?::([0-5]\d))?")
_DATE = re.compile(r"(\d{4})(\d{2})(\d{2})")
_TRAILING_NUMBER = re.compile(r"(\d+)\s*$")

PlatformRef = str | None | tuple[str | None, Mode]
"""A platform of a station: its code, or ``(code, mode)`` (see the module docstring)."""
Stop = tuple[str, PlatformRef, str] | tuple[str, PlatformRef, str, str]


def gtfs_seconds(value: str) -> int:
    """Seconds of a GTFS-style time 'HH:MM' or 'HH:MM:SS' (hours may exceed 23)."""
    match = _TIME.fullmatch(value)
    if match is None:
        raise ValueError(f"not a GTFS time: '{value}'")
    return int(match[1]) * 3600 + int(match[2]) * 60 + int(match[3] or 0)


def service_day_origin(service_date: str, utc_offset_h: int) -> Epoch:
    """Epoch of local midnight (= noon − 12 h on non-DST days) for a fixed UTC offset."""
    match = _DATE.fullmatch(service_date)
    if match is None:
        raise ValueError(f"service date must be YYYYMMDD, got '{service_date}'")
    days = days_from_civil(int(match[1]), int(match[2]), int(match[3]))
    return days * 86400 - utc_offset_h * 3600


def _platform_id(station: str, ref: PlatformRef) -> str:
    code, mode = ref if isinstance(ref, tuple) else (ref, None)
    if code is None:
        return f"{station}-{'m' if mode is None or mode == 'metro' else mode}"
    return f"{station}-{code}" if mode is None or mode == "rail" else f"{station}-{mode}-{code}"


@dataclass(frozen=True, slots=True)
class _PendingTrip:
    label: str
    stops: tuple[Stop, ...]
    mode: Mode | None
    service_date: str | None
    headsign: str | None
    approximate: frozenset[str] = frozenset()
    realtime_trip_id: str | None = None


@dataclass(frozen=True, slots=True)
class _PendingWalk:
    station: str
    from_: PlatformRef
    to: PlatformRef
    features: dict[str, Any]


@dataclass(frozen=True, slots=True)
class _PendingRule:
    station: str
    from_: PlatformRef
    to: PlatformRef
    type: Literal[0, 1, 2, 3]
    min_s: int | None
    from_trip: str | None
    to_trip: str | None


@dataclass(frozen=True, slots=True, eq=False)
class BuiltNetwork:
    snapshot: TimetableSnapshot
    stations: dict[str, StationArtefact]
    _platform_ids: dict[str, int] = field(repr=False)
    _trip_labels: dict[str, int] = field(repr=False)
    _service_date: str = field(repr=False)
    _utc_offset_h: int = field(repr=False)

    def platform_idx(self, station: str, code: PlatformRef) -> int:
        idx = self._platform_ids.get(_platform_id(station, code))
        if idx is None:
            raise KeyError(f"unknown platform '{_platform_id(station, code)}'")
        return idx

    def trip_idx(self, label: str) -> int:
        idx = self._trip_labels.get(label)
        if idx is None:
            raise KeyError(f"unknown trip '{label}'")
        return idx

    def time(self, hhmm: str, service_date: str | None = None) -> Epoch:
        return service_day_origin(service_date or self._service_date, self._utc_offset_h) + (
            gtfs_seconds(hhmm)
        )


class NetworkBuilder:
    def __init__(
        self,
        service_date: str = "20261211",
        utc_offset_h: int = 1,
        modes: ModeConfig | None = None,
    ) -> None:
        self._service_date = service_date
        self._utc_offset_h = utc_offset_h
        self._modes = TEST_MODE_CONFIG if modes is None else modes
        self._station_keys: list[str] = []
        self._complexes: list[Complex] = []
        self._platforms: list[Platform] = []
        self._trips: list[_PendingTrip] = []
        self._walks: list[_PendingWalk] = []
        self._rules: list[_PendingRule] = []

    def station(
        self,
        key: str,
        name: str,
        platform_codes: Sequence[PlatformRef],
        *,
        mode: Mode | None = None,
        iff_code: str | None = None,
        standard_change_s: int | None = None,
        lat: float | None = None,
        lon: float | None = None,
    ) -> NetworkBuilder:
        if key in self._station_keys:
            raise ValueError(f"station '{key}' defined twice")
        complex_idx = len(self._complexes)
        self._station_keys.append(key)
        self._complexes.append(
            Complex(
                id=f"stoparea:{key}",
                name=name,
                lat=lat if lat is not None else 52 + complex_idx * 0.01,
                lon=lon if lon is not None else 5,
                iff_code=iff_code if iff_code is not None else key,
                standard_change_s=standard_change_s,
            )
        )
        for ref in platform_codes:
            code, own = ref if isinstance(ref, tuple) else (ref, None)
            platform_mode = (
                own
                if own is not None
                else mode
                if mode is not None
                else ("metro" if code is None else "rail")
            )
            self._platforms.append(
                Platform(
                    id=_platform_id(key, (code, platform_mode)),
                    complex_idx=complex_idx,
                    code=code,
                    mode=platform_mode,
                    lat=lat if lat is not None else 52 + complex_idx * 0.01,
                    lon=lon if lon is not None else 5,
                )
            )
        return self

    def trip(
        self,
        label: str,
        stops: Sequence[Stop],
        *,
        mode: Mode | None = None,
        service_date: str | None = None,
        headsign: str | None = None,
        approximate: Sequence[str] = (),
        realtime_trip_id: str | None = None,
    ) -> NetworkBuilder:
        """A trip. For a rail trip the label's last number becomes the train number
        ('IC 3567' → '3567'); other trips have none. The first stop does not let passengers off
        and the last does not let them board. ``approximate`` names the stations (keys) where
        the trip's times are an estimate, not a timing point; ``realtime_trip_id`` is GTFS-NL's
        (``GVB:6:35032``), none by default."""
        if len(stops) < 2:
            raise ValueError(f"trip '{label}' needs at least 2 stops")
        if any(t.label == label for t in self._trips):
            raise ValueError(f"trip '{label}' defined twice")
        unknown = set(approximate) - {stop[0] for stop in stops}
        if unknown:
            raise ValueError(f"trip '{label}' does not stop at {sorted(unknown)}")
        self._trips.append(
            _PendingTrip(
                label,
                tuple(stops),
                mode,
                service_date,
                headsign,
                frozenset(approximate),
                realtime_trip_id,
            )
        )
        return self

    def walk(
        self, station: str, from_: PlatformRef, to: PlatformRef, **features: Any
    ) -> NetworkBuilder:
        """A walking path between two platforms of one station (one direction)."""
        self._walks.append(_PendingWalk(station, from_, to, features))
        return self

    def rule(
        self,
        station: str,
        from_: PlatformRef,
        to: PlatformRef,
        type_: Literal[0, 1, 2, 3],
        *,
        min_s: int | None = None,
        from_trip: str | None = None,
        to_trip: str | None = None,
    ) -> NetworkBuilder:
        """An official change rule (as in GTFS transfers.txt)."""
        self._rules.append(_PendingRule(station, from_, to, type_, min_s, from_trip, to_trip))
        return self

    def build(self) -> BuiltNetwork:
        platform_ids = {p.id: i for i, p in reversed(list(enumerate(self._platforms)))}

        def p_idx(station: str, code: PlatformRef, trip_mode: Mode | None = None) -> int:
            if not isinstance(code, tuple) and trip_mode is not None:
                own = platform_ids.get(_platform_id(station, (code, trip_mode)))
                if own is not None:
                    return own
            idx = platform_ids.get(_platform_id(station, code))
            if idx is None:
                raise KeyError(f"unknown platform '{_platform_id(station, code)}'")
            return idx

        def time(hhmm: str, date: str) -> int:
            return service_day_origin(date, self._utc_offset_h) + gtfs_seconds(hhmm)

        routes: list[Route] = []
        trips: list[Trip] = []
        cols: dict[str, list[int]] = {
            k: []
            for k in (
                "trip",
                "seq",
                "platform",
                "arrival",
                "departure",
                "pickup",
                "drop",
                "timepoint",
            )
        }
        for t_idx, pending in enumerate(self._trips):
            date = pending.service_date or self._service_date
            first_platform = p_idx(pending.stops[0][0], pending.stops[0][1], pending.mode)
            mode = pending.mode or self._platforms[first_platform].mode or "rail"
            product = pending.label.split()[0] if pending.label.split() else pending.label
            route_idx = next(
                (i for i, r in enumerate(routes) if r.short_name == product and r.mode == mode), -1
            )
            if route_idx == -1:
                route_idx = len(routes)
                routes.append(Route(f"R_{product}_{mode}", None, product, None, mode))
            number = _TRAILING_NUMBER.search(pending.label)
            trips.append(
                Trip(
                    id=f"{pending.label}@{date}",
                    gtfs_trip_id=pending.label,
                    route_idx=route_idx,
                    service_date=date,
                    train_number=(number[1] if number else None) if mode == "rail" else None,
                    realtime_trip_id=pending.realtime_trip_id,
                    headsign=pending.headsign,
                    product=product,
                    first_event=len(cols["trip"]),
                    event_count=len(pending.stops),
                )
            )
            previous = -(10**18)
            for i, stop in enumerate(pending.stops):
                arrival = time(stop[2], date)
                departure = time(stop[3], date) if len(stop) == 4 else arrival
                if departure < arrival or arrival < previous:
                    raise ValueError(f"trip '{pending.label}': times go backwards at stop {i + 1}")
                previous = departure
                cols["trip"].append(t_idx)
                cols["seq"].append(i + 1)
                cols["platform"].append(p_idx(stop[0], stop[1], pending.mode))
                cols["arrival"].append(arrival)
                cols["departure"].append(departure)
                cols["pickup"].append(1 if i == len(pending.stops) - 1 else 0)
                cols["drop"].append(1 if i == 0 else 0)
                cols["timepoint"].append(0 if stop[0] in pending.approximate else 1)
        events = StopEvents(
            trip_idx=np.array(cols["trip"], dtype=np.int32),
            seq=np.array(cols["seq"], dtype=np.int32),
            platform_idx=np.array(cols["platform"], dtype=np.int32),
            arrival=np.array(cols["arrival"], dtype=np.int64),
            departure=np.array(cols["departure"], dtype=np.int64),
            pickup=np.array(cols["pickup"], dtype=np.uint8),
            drop_off=np.array(cols["drop"], dtype=np.uint8),
            timepoint=np.array(cols["timepoint"], dtype=np.uint8),
        )
        labels: dict[str, int] = {}
        for i, pending in enumerate(self._trips):
            labels.setdefault(pending.label, i)

        def trip_idx(label: str) -> int:
            if label not in labels:
                raise KeyError(f"unknown trip '{label}'")
            return labels[label]

        change_rules = tuple(
            ChangeRule(
                from_platform_idx=p_idx(r.station, r.from_),
                to_platform_idx=p_idx(r.station, r.to),
                from_trip_idx=None if r.from_trip is None else trip_idx(r.from_trip),
                to_trip_idx=None if r.to_trip is None else trip_idx(r.to_trip),
                transfer_type=r.type,
                min_transfer_time_s=r.min_s,
            )
            for r in self._rules
        )
        all_times = cols["arrival"] + cols["departure"]
        snapshot = TimetableSnapshot(
            id="dsl",
            service_dates=tuple(sorted({t.service_date for t in trips})),
            valid_from=min(all_times) if all_times else 0,
            valid_to=max(all_times) if all_times else 0,
            modes=self._modes,
            complexes=tuple(self._complexes),
            platforms=tuple(self._platforms),
            routes=tuple(routes),
            trips=TripTable.of(trips),
            events=events,
            change_rules=change_rules,
        )
        return BuiltNetwork(
            snapshot,
            self._build_stations(p_idx),
            platform_ids,
            labels,
            self._service_date,
            self._utc_offset_h,
        )

    def _build_stations(self, p_idx: Any) -> dict[str, StationArtefact]:
        result: dict[str, StationArtefact] = {}
        for complex_idx, key in enumerate(self._station_keys):
            complex_ = self._complexes[complex_idx]
            walks = [w for w in self._walks if w.station == key]
            if not walks:
                continue
            platforms = [p for p in self._platforms if p.complex_idx == complex_idx]
            pairs = []
            for w in walks:
                from_ = self._platforms[p_idx(key, w.from_)]
                to = self._platforms[p_idx(key, w.to)]
                f = w.features
                path = PathFeatures.model_validate(
                    {
                        "horizontal_m": f.get("horizontal_m", 0),
                        "stairs_up_rise_m": f.get("stairs_up_rise_m", 0),
                        "stairs_down_rise_m": f.get("stairs_down_rise_m", 0),
                        "escalators": f.get("escalators", []),
                        "lifts": f.get("lifts", 0),
                        "safety_flags": f.get("safety_flags", []),
                        "geometry": f.get("geometry", "heuristic"),
                        "segments": f.get("segments", []),
                    }
                )
                pairs.append(
                    PlatformPair.model_construct(
                        from_platform_id=from_.id, to_platform_id=to.id, paths=[path]
                    )
                )
            # Not validated as a whole: a pair walked twice is allowed (the last one wins).
            result[complex_.id] = StationArtefact.model_construct(
                format_version=1,
                complex_id=complex_.id,
                name=complex_.name,
                coverage=Coverage.HEURISTIC,
                osm_timestamp=None,
                source_sha256=None,
                builder_version="dsl",
                on_platform_default_m=20,
                platforms=[
                    StationPlatform.model_validate(
                        {
                            "platform_id": p.id,
                            "code": p.code,
                            "mode": p.mode,
                            "length_m": None,
                            "access_points": [],
                        }
                    )
                    for p in platforms
                ],
                pairs=pairs,
                unmapped_platforms=[],
                notes=[],
            )
        return result


def network(
    service_date: str = "20261211", utc_offset_h: int = 1, modes: ModeConfig | None = None
) -> NetworkBuilder:
    """Start describing a network. Defaults: service date 20261211, UTC+1, ``TEST_MODE_CONFIG``."""
    return NetworkBuilder(service_date, utc_offset_h, modes)
