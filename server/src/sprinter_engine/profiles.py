"""Default mobility profiles (decisions M1, M2 and M11 in docs/decisions.md).

These are starting values: the app lets the user edit them, and every request carries the
profile to plan with. Calibration does not change these values; it scales a profile's movement
time (``alpha``, see transfer/calibration.py). The operator's door-close lead (NS: 20 s, the
whistle) comes from config/modes.yaml, not from a profile; ``respect_door_close_lead`` (off by
default, M11) decides whether personal plans count it.
"""

from __future__ import annotations

from types import MappingProxyType

from .types import EscalatorUse, MobilityProfile, ProfileId

DEFAULT_PROFILES: MappingProxyType[ProfileId, MobilityProfile] = MappingProxyType(
    {
        "relaxed": MobilityProfile(
            id="relaxed",
            label="Relaxed",
            flat_pace_mps=1.3,
            stair_up_mps=0.25,
            stair_down_mps=0.3,
            escalator=EscalatorUse(mode="stand", added_speed_mps=0),
            alight_s=20,
            personal_reserve_s=10,
            respect_door_close_lead=False,
        ),
        "brisk": MobilityProfile(
            id="brisk",
            label="Brisk",
            flat_pace_mps=1.8,
            stair_up_mps=0.35,
            stair_down_mps=0.45,
            escalator=EscalatorUse(mode="walk", added_speed_mps=0.7),
            alight_s=12,
            personal_reserve_s=5,
            respect_door_close_lead=False,
        ),
        "running": MobilityProfile(
            id="running",
            label="Running",
            flat_pace_mps=3.2,
            stair_up_mps=0.55,
            stair_down_mps=0.6,
            escalator=EscalatorUse(mode="walk", added_speed_mps=1.0),
            alight_s=8,
            personal_reserve_s=3,
            respect_door_close_lead=False,
        ),
        "sprint": MobilityProfile(
            id="sprint",
            label="Sprint",
            flat_pace_mps=4.5,
            stair_up_mps=0.75,
            stair_down_mps=0.7,
            escalator=EscalatorUse(mode="run", added_speed_mps=1.3),
            alight_s=5,
            personal_reserve_s=0,
            respect_door_close_lead=False,
        ),
    }
)

PROFILE_ORDER: tuple[ProfileId, ...] = ("relaxed", "brisk", "running", "sprint")
