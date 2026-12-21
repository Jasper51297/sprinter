"""Heuristic platform-to-platform geometry, used when no station artefact covers a pair
(docs/transfer-model.md, "Heuristic fallback").

The rules read the platforms' own modes, not the modes of the vehicles that call there: they
describe the stops. A GTFS-NL stop served by both tram and bus is a tram platform in the
snapshot, so a bus at tram stop 5a and a tram at tram stop 5b use one physical platform. The
street rule takes tram and bus stops alike (``STREET_MODES``), so it is the same whichever of
those vehicles a change uses."""

from __future__ import annotations

import math
import re

from sprinter_contracts.station import GeometrySource, PathFeatures

from ..types import Platform
from .constants import (
    HEURISTIC_MAX_STRAIGHT_M,
    HEURISTIC_OTHER,
    HEURISTIC_RAIL_RAIL,
    HEURISTIC_SAME_PLATFORM,
    HEURISTIC_STREET,
    STREET_MODES,
)

EARTH_RADIUS_M = 6371008.8
RAD = math.pi / 180
_LEADING_NUMBER = re.compile(r"[0-9]+")


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle (haversine) distance in metres."""
    d_lat = (lat2 - lat1) * RAD
    d_lon = (lon2 - lon1) * RAD
    a = (
        math.sin(d_lat / 2) ** 2
        + math.cos(lat1 * RAD) * math.cos(lat2 * RAD) * math.sin(d_lon / 2) ** 2
    )
    return 2 * EARTH_RADIUS_M * math.asin(min(1, math.sqrt(a)))


def has_position(p: Platform) -> bool:
    """False for a platform without a usable position: not finite, outside WGS84, or 0, 0 (what
    GTFS-NL gives some foreign platforms)."""
    return (
        math.isfinite(p.lat)
        and math.isfinite(p.lon)
        and abs(p.lat) <= 90
        and abs(p.lon) <= 180
        and not (p.lat == 0 and p.lon == 0)
    )


def straight_m(from_: Platform, to: Platform) -> float:
    """The straight-line distance the heuristic uses: 0 when either platform has no usable
    position, at most ``HEURISTIC_MAX_STRAIGHT_M``."""
    if not (has_position(from_) and has_position(to)):
        return 0
    return min(HEURISTIC_MAX_STRAIGHT_M, distance_m(from_.lat, from_.lon, to.lat, to.lon))


def base_number(code: str | None) -> str | None:
    """The leading number of a platform code: '5a' → '5', '1-2' → '1'; None when there is none."""
    match = None if code is None else _LEADING_NUMBER.match(code)
    return None if match is None else match.group(0)


def same_physical_platform(from_idx: int, to_idx: int, from_: Platform, to: Platform) -> bool:
    """True when two platform stops count as one physical platform: the same stop, or stops of
    one mode whose codes have the same leading number ('5', '5a', '5b'). Stops without a code
    match only themselves, and so do stops of different modes (rail platform 1 and tram stop 1
    of one complex)."""
    base = base_number(from_.code)
    return from_idx == to_idx or (
        from_.mode == to.mode and base is not None and base == base_number(to.code)
    )


def heuristic_numbers(
    from_idx: int, to_idx: int, from_: Platform, to: Platform
) -> tuple[float, float, float]:
    """(horizontal metres, stairs up rise, stairs down rise) of the heuristic path between two
    platforms of one complex: one physical platform, rail ↔ rail, two street-level stops (tram
    or bus, decisions M16 and M19), or any other pair. The path has no escalator and no lift."""
    straight = straight_m(from_, to)
    if same_physical_platform(from_idx, to_idx, from_, to):
        rule = HEURISTIC_SAME_PLATFORM
    elif from_.mode == "rail" and to.mode == "rail":
        rule = HEURISTIC_RAIL_RAIL
    elif from_.mode in STREET_MODES and to.mode in STREET_MODES:
        rule = HEURISTIC_STREET
    else:
        rule = HEURISTIC_OTHER
    return max(rule.min_m, rule.factor * straight), rule.up_m, rule.down_m


def heuristic_path(from_idx: int, to_idx: int, from_: Platform, to: Platform) -> PathFeatures:
    """The heuristic path between two platforms of one complex (``heuristic_numbers``)."""
    horizontal_m, up_m, down_m = heuristic_numbers(from_idx, to_idx, from_, to)
    # Not validated: a far-away platform gives a long heuristic walk rather than an error.
    return PathFeatures.model_construct(
        horizontal_m=horizontal_m,
        stairs_up_rise_m=up_m,
        stairs_down_rise_m=down_m,
        escalators=[],
        lifts=0,
        safety_flags=[],
        geometry=GeometrySource.HEURISTIC,
        segments=[],
    )
