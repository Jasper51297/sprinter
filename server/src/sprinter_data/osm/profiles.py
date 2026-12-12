"""The four default mobility profiles and ``pathTime``, used here for *path ranking only*.

The values must equal the engine's defaults, ``sprinter_engine.profiles`` (decisions M1/M2), and
``pathTime`` follows ``docs/transfer-model.md``. The engine turns PathFeatures into seconds; the
station builder only uses these numbers to pick the fastest path per profile, so a profile edit
in the app never needs a rebuild. ``tests/test_osm_refs_profiles.py`` checks the values against
``sprinter_engine.profiles`` and the constants against docs/transfer-model.md.
"""

from __future__ import annotations

from dataclasses import dataclass

from sprinter_contracts.common import ProfileId
from sprinter_contracts.station import PathFeatures

ESCALATOR_BELT_MPS = 0.5
ESCALATOR_ENTRY_S = 3.0
LIFT_COST_S = 90.0


@dataclass(frozen=True)
class Profile:
    id: ProfileId
    flat_pace_mps: float
    stair_up_mps: float
    stair_down_mps: float
    escalator_mode: str  # 'stand' | 'walk' | 'run'
    escalator_added_mps: float
    alight_s: float
    personal_reserve_s: float

    @property
    def escalator_speed_mps(self) -> float:
        """Own speed on top of the belt: 0 when standing (docs/transfer-model.md)."""
        return 0.0 if self.escalator_mode == "stand" else self.escalator_added_mps

    def walk_s(self, length_m: float) -> float:
        return length_m / self.flat_pace_mps

    def stairs_s(self, rise_m: float) -> float:
        """Signed rise: + is up."""
        return rise_m / self.stair_up_mps if rise_m >= 0 else -rise_m / self.stair_down_mps

    def escalator_s(self, length_m: float) -> float:
        return ESCALATOR_ENTRY_S + length_m / (ESCALATOR_BELT_MPS + self.escalator_speed_mps)

    def path_time_s(self, p: PathFeatures) -> float:
        """``pathTime(P)`` from docs/transfer-model.md."""
        return (
            p.horizontal_m / self.flat_pace_mps
            + p.stairs_up_rise_m / self.stair_up_mps
            + p.stairs_down_rise_m / self.stair_down_mps
            + sum(self.escalator_s(e.length_m) for e in p.escalators)
            + p.lifts * LIFT_COST_S
        )


DEFAULT_PROFILES: tuple[Profile, ...] = (
    Profile(ProfileId.RELAXED, 1.3, 0.25, 0.30, "stand", 0.0, 20, 10),
    Profile(ProfileId.BRISK, 1.8, 0.35, 0.45, "walk", 0.7, 12, 5),
    Profile(ProfileId.RUNNING, 3.2, 0.55, 0.60, "walk", 1.0, 8, 3),
    Profile(ProfileId.SPRINT, 4.5, 0.75, 0.70, "run", 1.3, 5, 0),
)
PROFILES_BY_ID: dict[ProfileId, Profile] = {p.id: p for p in DEFAULT_PROFILES}
