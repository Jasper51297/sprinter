"""Constants of the transfer model, exactly as listed in docs/transfer-model.md.

Changing one is a model change: update that document in the same commit, and never change one
to make a golden case pass (CLAUDE.md rule 5).
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType

from ..types import Assumption

ESCALATOR_BELT_MPS = 0.5
"""Belt speed of a typical Dutch escalator, m/s."""
ESCALATOR_ENTRY_S = 3
"""Stepping on and off an escalator, including a short queue, s."""
LIFT_COST_S = 90
"""One lift ride including the wait; deliberately pessimistic, s."""
HEURISTIC_ON_PLATFORM_M = 20
"""Door-to-access-point walking on the platforms when there is no station artefact, m."""
GATE_S = 10
"""A change between two different modes of ``GATED_MODES``: check out and check in at the ticket
gates, a card reader pole or the bus's card reader, s (decisions M7, M16 and M19)."""
GATED_MODES: frozenset[str] = frozenset({"rail", "metro", "tram", "bus"})
"""Modes whose changes with each other include ``GATE_S``: rail ↔ metro (decision M7), tram ↔
rail or metro (decision M16), bus ↔ rail, metro or tram (decision M19). A change within one mode,
or to or from any other mode, has none."""
STREET_MODES: frozenset[str] = frozenset({"tram", "bus"})
"""Modes whose stops are at street level: two stops of these modes use ``HEURISTIC_STREET``
(decisions M16 and M19)."""
DOOR_FRACTIONS = (0.25, 0.75)
"""Where a coach's doors are, as fractions of its length from its front end (decision D30)."""
STOP_BOARD_SIGMA_M = 10
"""Uncertainty (1 sd) of a train position from the stop-board rule, m. Each side of a change
whose position comes from the stop boards adds it, at the profile's flat pace, to σ."""
STOP_BOARD_SPREAD_M = 10
"""Stop boards for the same coach count and direction farther apart than this leave the
position unknown, m."""
ALIGN_TOLERANCE_M = 5
"""An NS platform item agrees with an access point of its kind within this distance, m."""
ALIGN_MIN_ITEMS = 2
"""NS's published position is used when at least this many items agree."""
TRUSTED_ALIGN_ITEMS = 4
"""An NS position gives a known risk only when at least this many items agree; with fewer it
places the train, but the change's risk is unknown (``position-unvalidated``)."""
STOP_BOARD_RISK_KNOWN = False
"""Whether a stop-board position gives a known risk. While it is False, a change whose estimate
uses one places the train by it, but its risk is unknown (``position-unvalidated``)."""
MIN_AXIS_TRAVEL_M = 50
"""A train's direction along a platform needs its neighbouring stops at least this far apart
along the platform's axis, m."""

SIGMA_BY_GEOMETRY_S: MappingProxyType[str, float] = MappingProxyType(
    {"osm": 10, "osm+manual": 8, "heuristic": 30}
)
"""Uncertainty (1 sd) of t_needed by geometry source, before shrinking with logged outcomes."""
CALIBRATION_SHRINK_N = 5
"""σ shrinks as σ / sqrt(1 + n / CALIBRATION_SHRINK_N) with n logged outcomes for the pair."""


@dataclass(frozen=True, slots=True)
class HeuristicRule:
    min_m: float
    factor: float
    down_m: float
    up_m: float


HEURISTIC_SAME_PLATFORM = HeuristicRule(min_m=10, factor=1, down_m=0, up_m=0)
HEURISTIC_RAIL_RAIL = HeuristicRule(min_m=150, factor=1.5, down_m=6, up_m=6)
HEURISTIC_OTHER = HeuristicRule(min_m=200, factor=1.5, down_m=8, up_m=8)
HEURISTIC_STREET = HeuristicRule(min_m=30, factor=1.5, down_m=0, up_m=0)
"""Between two stops of ``STREET_MODES`` (tram ↔ tram, tram ↔ bus, bus ↔ bus): both at street
level (decisions M16 and M19)."""
HEURISTIC_MAX_STRAIGHT_M = 1000
"""The heuristic counts at most this straight-line distance between two platforms of one complex,
m. A platform without a usable position (GTFS-NL gives some foreign platforms 0, 0) counts as 0 m
away; the rule's minimum then applies."""

_NONE: MappingProxyType[str, int] = MappingProxyType({})

BEST_DOOR_ASSUMPTION = Assumption(
    "best-door",
    _NONE,
    "assumes you are at the best door (the train's position along the platform is unknown)",
)
HEURISTIC_ASSUMPTION = Assumption(
    "heuristic-geometry", _NONE, "estimated geometry: no station map for this platform pair"
)
LIFT_ASSUMPTION = Assumption("lift", _NONE, "uses a lift: no path with stairs or escalators exists")
GATES_ASSUMPTION = Assumption(
    "gates",
    MappingProxyType({"seconds": GATE_S}),
    f"includes {GATE_S} s to check out and in at the ticket gates or card readers (a change "
    "between train, metro, tram or bus)",
)
