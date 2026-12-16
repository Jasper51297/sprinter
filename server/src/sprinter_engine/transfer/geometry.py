"""Heuristic platform-to-platform geometry, used when no station artefact covers a pair
(docs/transfer-model.md, "Heuristic fallback")."""

from __future__ import annotations

import math
import re

from sprinter_contracts.station import GeometrySource, PathFeatures

from ..types import Platform
from .constants import (
    HEURISTIC_OTHER,
    HEURISTIC_RAIL_RAIL,
    HEURISTIC_SAME_PLATFORM,
    HEURISTIC_STREET,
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


def heuristic_path(from_idx: int, to_idx: int, from_: Platform, to: Platform) -> PathFeatures:
    """The heuristic path between two platforms of one complex: one physical platform, rail ↔
    rail, tram ↔ tram (street level, decision M16), or any other pair."""
    straight = distance_m(from_.lat, from_.lon, to.lat, to.lon)
    if same_physical_platform(from_idx, to_idx, from_, to):
        rule = HEURISTIC_SAME_PLATFORM
    elif from_.mode == "rail" and to.mode == "rail":
        rule = HEURISTIC_RAIL_RAIL
    elif from_.mode == "tram" and to.mode == "tram":
        rule = HEURISTIC_STREET
    else:
        rule = HEURISTIC_OTHER
    # Not validated: a far-away platform gives a long heuristic walk rather than an error.
    return PathFeatures.model_construct(
        horizontal_m=max(rule.min_m, rule.factor * straight),
        stairs_up_rise_m=rule.up_m,
        stairs_down_rise_m=rule.down_m,
        escalators=[],
        lifts=0,
        safety_flags=[],
        geometry=GeometrySource.HEURISTIC,
        segments=[],
    )
