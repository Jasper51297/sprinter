"""Shared helpers for the engine tests."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from sprinter_contracts.station import Coverage, PathFeatures, StationArtefact
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.testing import network
from sprinter_engine.testing.dsl import BuiltNetwork
from sprinter_engine.types import MobilityProfile, TimetableSnapshot, TransferContext

RUNNING = DEFAULT_PROFILES["running"]
RUNNING_WITH_WHISTLE = replace(RUNNING, respect_door_close_lead=True)


def rotterdam() -> tuple[BuiltNetwork, TimetableSnapshot]:
    """A Rotterdam-like complex with rail platforms 6 and 14 (74 m apart), 5a and 5b (one
    physical platform, same coordinates) and an uncoded metro platform (``rtd-m``), plus
    Schiedam Centrum (a different complex) and Metro Town (two uncoded metro platforms).

    Returns the network and a copy of its snapshot in which the Rotterdam platforms carry those
    coordinates; ``net.snapshot`` keeps the DSL default, which puts all platforms of a station
    at one point."""
    net = (
        network()
        .station("rtd", "Rotterdam Centraal", ["6", "14", "5a", "5b", None], iff_code="rtd")
        .station("sdm", "Schiedam Centrum", ["1"])
        .station("mt", "Metro Town", [None, None], mode="metro")
        .trip("SPR 5015", [("sdm", "1", "07:59"), ("rtd", "6", "08:03", "08:04")])
        .trip("SPR 28527", [("rtd", "14", "08:05"), ("sdm", "1", "08:30")])
        .trip("MET 1", [("rtd", None, "08:06"), ("mt", None, "08:20")])
        .build()
    )
    coords = {
        "rtd-6": (51.9248, 4.46864),
        "rtd-14": (51.92544, 4.46833),
        "rtd-5a": (51.9247, 4.4687),
        "rtd-5b": (51.9247, 4.4687),
        "rtd-m": (51.92395, 4.47),
    }
    snapshot = replace(
        net.snapshot,
        platforms=tuple(
            p if p.id not in coords else replace(p, lat=coords[p.id][0], lon=coords[p.id][1])
            for p in net.snapshot.platforms
        ),
    )
    return net, snapshot


def ctx_for(
    snapshot: TimetableSnapshot,
    from_: int,
    to: int,
    in_trip: int,
    out_trip: int,
    profile: MobilityProfile = RUNNING,
    at: int = 1797231780,
) -> TransferContext:
    return TransferContext(
        complex_idx=snapshot.platforms[from_].complex_idx,
        from_platform_idx=from_,
        to_platform_idx=to,
        profile=profile,
        at=at,
        inbound_trip_idx=in_trip,
        onward_trip_idx=out_trip,
    )


def path(**over: Any) -> PathFeatures:
    base: dict[str, Any] = {
        "horizontal_m": 100,
        "stairs_up_rise_m": 0,
        "stairs_down_rise_m": 0,
        "escalators": [],
        "lifts": 0,
        "safety_flags": [],
        "geometry": "osm",
        "segments": [],
    }
    base.update(over)
    return PathFeatures.model_validate(base)


def artefact(
    complex_id: str, pairs: list[dict[str, Any]], on_platform_m: float = 30
) -> StationArtefact:
    return StationArtefact.model_construct(
        format_version=1,
        complex_id=complex_id,
        name="x",
        coverage=Coverage.OSM_ROUTED,
        osm_timestamp=None,
        source_sha256=None,
        builder_version="test",
        on_platform_default_m=on_platform_m,
        platforms=[],
        pairs=[_pair(p) for p in pairs],
        unmapped_platforms=[],
        notes=[],
    )


def _pair(p: dict[str, Any]) -> Any:
    from sprinter_contracts.station import PlatformPair

    return PlatformPair.model_construct(**p)


def close(actual: float | None, expected: float, digits: int) -> bool:
    """Whether ``actual`` equals ``expected`` to ``digits`` decimal places:
    |actual − expected| < 10^−digits / 2. ``None`` is never close."""
    return actual is not None and abs(actual - expected) < 10.0**-digits / 2
