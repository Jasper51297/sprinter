"""Plausibility gates and quality marks of station paths (decision D29).

The gates are generic rules on geometry; they never look at station names. What a gate rejects
is left to the engine's heuristic and recorded as a ``gate`` note in the artefact, one note per
platform or ordered pair, in a format that ``parse_gate_note`` reads back for the tables:

- ``platform-far``: a rail platform matched by ref to an OSM platform more than
  ``GATE_PLATFORM_M`` from its GTFS stop (the match is dropped, so all its pairs);
- ``platform-ambiguous``: several stops matched by proximity to one OSM platform while an
  OSM platform of the same mode that no stop is matched to lies within ``GATE_AMBIGUOUS_M`` of
  being as near (the matches are dropped);
- ``sanity``: every candidate path of the pair is longer than ``MAX_PATH_M``, has more than
  ``MAX_LIFTS`` lift rides, or is shorter than the straight line between its end points;
- ``detour``: every remaining candidate is longer than ``GATE_DETOUR_FACTOR`` × the straight
  line between its end points + ``GATE_DETOUR_SLACK_M``;
- ``slow``: the running profile's best path takes longer than ``running_limit_s``, lift rides
  excluded: ``GATE_RUNNING_S``, or ``GATE_RUNNING_STREET_S`` when either platform is a tram or
  bus stop.

The thresholds are explained in docs/station-coverage.md, "Plausibility gates".

Which path is *best* for a profile, and how long walking takes, is computed with the engine's
own functions (``sprinter_engine.transfer.paths.path_times`` and its default profiles), with
the engine's lift policy: paths with a lift count only when no path without one exists.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from enum import StrEnum

from sprinter_contracts.common import Mode
from sprinter_contracts.station import PathFeatures
from sprinter_engine.profiles import DEFAULT_PROFILES, PROFILE_ORDER
from sprinter_engine.transfer.constants import LIFT_COST_S
from sprinter_engine.transfer.paths import path_times
from sprinter_engine.types import MobilityProfile

from .graph import DIRECTION_UNKNOWN, RISE_ESTIMATED

MAX_PATH_M = 800.0
MAX_LIFTS = 5  # PathFeatures.lifts upper bound
GATE_PLATFORM_M = 50.0
"""A rail platform matched by ref must lie within this distance of its GTFS stop."""
GATE_AMBIGUOUS_M = 15.0
"""An unmatched platform this much farther than the shared one still makes a match ambiguous."""
GATE_DETOUR_FACTOR = 3.0
GATE_DETOUR_SLACK_M = 150.0
"""A path may be at most factor × the straight line between its end points + slack long."""
GATE_RUNNING_S = 120.0
"""The running profile's best path between two train or metro platforms may take at most this
long, lift rides excluded."""
GATE_RUNNING_STREET_S = 240.0
"""The same limit when either platform is a tram or bus stop, at street level outside the
station building. Tram stops join a station up to 320 m from it (decision D31), bus stops up to
400 m (decision D32); on OSM of 2026-12-14 the running profile's best path to them takes up to
229 s (Rotterdam Noord to the tram stop Kootsekade, 308 m from the station) and, with a bus
stop, up to 163 s (Amsterdam Zuid)."""
STREET_MODES = frozenset({Mode.TRAM, Mode.BUS})
"""Modes whose stops are at street level, outside the station building."""

PROFILES: tuple[MobilityProfile, ...] = tuple(DEFAULT_PROFILES[p] for p in PROFILE_ORDER)
RUNNING = DEFAULT_PROFILES["running"]


class Gate(StrEnum):
    PLATFORM_FAR = "platform-far"
    PLATFORM_AMBIGUOUS = "platform-ambiguous"
    SANITY = "sanity"
    DETOUR = "detour"
    SLOW = "slow"


class Mark(StrEnum):
    """What a path's numbers rest on, besides its safety flags (``SafetyFlag``)."""

    LIFT_ONLY = "lift_only"
    RISE_ESTIMATED = "rise_estimated"
    DIRECTION_UNKNOWN = "direction_unknown"


_GATE_NOTE = re.compile(r"^gate (?P<rule>[a-z-]+): .* \[(?P<ids>[^\]]+)\]$")


def gate_note(rule: Gate, what: str, detail: str, ids: Sequence[str]) -> str:
    """One rejected platform (one id) or ordered pair (two ids) as an artefact note."""
    return f"gate {rule.value}: {what}: {detail} [{' -> '.join(ids)}]"


def parse_gate_note(note: str) -> tuple[Gate, tuple[str, ...]] | None:
    """(rule, platform ids) of a ``gate_note``; None for any other note."""
    m = _GATE_NOTE.match(note)
    if m is None:
        return None
    return Gate(m.group("rule")), tuple(m.group("ids").split(" -> "))


def detour_limit_m(straight_m: float) -> float:
    return GATE_DETOUR_FACTOR * straight_m + GATE_DETOUR_SLACK_M


# --- paths as the engine sees them -------------------------------------------------------------


def usable_paths(paths: Sequence[PathFeatures]) -> list[PathFeatures]:
    """The engine's lift policy (decision M4): paths with a lift only when nothing else exists."""
    without_lift = [p for p in paths if p.lifts == 0]
    return without_lift if without_lift else list(paths)


def best_path(paths: Sequence[PathFeatures], profile: MobilityProfile) -> PathFeatures:
    """The engine's choice for a profile: the first path with the least path time."""
    best: PathFeatures | None = None
    best_s = 0.0
    for p in usable_paths(paths):
        horizontal_s, vertical_s = path_times(p, profile)
        if best is None or horizontal_s + vertical_s < best_s:
            best, best_s = p, horizontal_s + vertical_s
    if best is None:
        raise ValueError("a platform pair needs at least one path")
    return best


def walking_s(path: PathFeatures, profile: MobilityProfile, on_platform_m: float) -> float:
    """``onPlatform + pathTime`` as the personal model computes it (docs/transfer-model.md):
    walking only, without getting off, ticket gates, reserve, door lead or calibration."""
    horizontal_s, vertical_s = path_times(path, profile)
    on_platform_s = 0.0 if on_platform_m == 0 else on_platform_m / profile.flat_pace_mps
    return on_platform_s + horizontal_s + vertical_s


def running_limit_s(a: Mode, b: Mode) -> float:
    """The ``slow`` gate's limit for a pair of platforms of modes ``a`` and ``b``."""
    return GATE_RUNNING_STREET_S if STREET_MODES & {a, b} else GATE_RUNNING_S


def routes_pair(a: Mode, b: Mode) -> bool:
    """Whether a station map routes an ordered pair of platforms of modes ``a`` and ``b``:
    every pair except two bus stops (decision D32), whose change the engine estimates with its
    street heuristic."""
    return not (a == Mode.BUS and b == Mode.BUS)


def routed_pair_count(modes: Sequence[Mode]) -> int:
    """How many ordered pairs of the platforms of ``modes`` a station map routes."""
    n, buses = len(modes), sum(1 for m in modes if m == Mode.BUS)
    return n * (n - 1) - buses * (buses - 1)


def group_paths_for(a: Mode, b: Mode) -> bool:
    """Whether a pair gets paths per access group (decision D30) after its own candidates:
    not when either platform is a bus stop."""
    return Mode.BUS not in (a, b)


def running_s_without_lifts(path: PathFeatures) -> float:
    """The running profile's path time with the lift rides left out (the ``slow`` gate)."""
    horizontal_s, vertical_s = path_times(path, RUNNING)
    return horizontal_s + vertical_s - path.lifts * LIFT_COST_S


def marks(path: PathFeatures) -> set[Mark]:
    """Quality marks of one path, read from its segment labels and lift count."""
    out: set[Mark] = set()
    if path.lifts:
        out.add(Mark.LIFT_ONLY)
    for s in path.segments:
        label = s.label or ""
        if RISE_ESTIMATED in label:
            out.add(Mark.RISE_ESTIMATED)
        if DIRECTION_UNKNOWN in label:
            out.add(Mark.DIRECTION_UNKNOWN)
    return out


def flags(path: PathFeatures) -> list[str]:
    """Safety flags and quality marks of a path, sorted, as the tables write them. A path with
    a lift is the best path only when the pair has no path without one (lift only)."""
    return sorted({str(f) for f in path.safety_flags} | {str(m) for m in marks(path)})
