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
"""Rail ↔ metro: check out and check in at the ticket gates, s (decision M7)."""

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
    f"includes {GATE_S} s to check out and in at the ticket gates (train ↔ metro)",
)
