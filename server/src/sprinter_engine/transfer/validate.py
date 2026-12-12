"""Input checks for the transfer models.

A profile, mode configuration or calibration that could make a transfer look shorter than the
operator allows (negative reserve, zero or negative speeds, NaN, a negative door-close lead) is
refused with ``TransferInputError``, so no plan is built from it (CLAUDE.md rule 7).
"""

from __future__ import annotations

import math

from sprinter_contracts.modes import ModeConfig

from ..lru import Lru
from ..types import CalibrationState, MobilityProfile


class TransferInputError(ValueError):
    """A profile, mode configuration or calibration the engine refuses to plan with."""


def _is_non_negative(v: object) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v) and v >= 0


def _is_positive(v: object) -> bool:
    return _is_non_negative(v) and v > 0  # type: ignore[operator]


_CHECKED: Lru[MobilityProfile, bool] = Lru()


def validate_profile(profile: MobilityProfile) -> None:
    """Raise TransferInputError unless every speed is positive, every time non-negative, the
    escalator mode known, ``respect_door_close_lead`` a bool and ``confidence_floor`` None or
    between 0 and 1.

    Profiles are frozen, so a profile that passed is remembered by value (the most recently
    used ones).
    """
    if _CHECKED.get(profile):
        return
    problems = [
        None if _is_positive(profile.flat_pace_mps) else "flatPaceMps must be a positive number",
        None if _is_positive(profile.stair_up_mps) else "stairUpMps must be a positive number",
        None if _is_positive(profile.stair_down_mps) else "stairDownMps must be a positive number",
        None
        if _is_non_negative(profile.escalator.added_speed_mps)
        else "escalator.addedSpeedMps must be ≥ 0",
        None if profile.escalator.mode in ("stand", "walk", "run") else "escalator.mode is unknown",
        None if _is_non_negative(profile.alight_s) else "alightS must be ≥ 0",
        None if _is_non_negative(profile.personal_reserve_s) else "personalReserveS must be ≥ 0",
        None
        if profile.respect_door_close_lead in (True, False)
        and isinstance(profile.respect_door_close_lead, bool)
        else "respectDoorCloseLead must be true or false",
        None
        if profile.confidence_floor is None
        or (_is_non_negative(profile.confidence_floor) and profile.confidence_floor <= 1)
        else "confidenceFloor must be null or between 0 and 1",
    ]
    found = [p for p in problems if p is not None]
    if found:
        raise TransferInputError(f"invalid profile '{profile.id}': {'; '.join(found)}")
    _CHECKED.put(profile, True)


def validate_modes(modes: ModeConfig) -> None:
    """At least one enabled mode, and finite non-negative times everywhere."""
    listed = list(modes.modes)
    if not listed or not any(m.enabled for m in listed):
        raise TransferInputError("mode config has no enabled mode")
    bad = next(
        (
            m
            for m in listed
            if not _is_non_negative(m.door_close_lead_s)
            or not _is_non_negative(m.conservative_change_s)
        ),
        None,
    )
    if bad is not None or not _is_non_negative(modes.cross_mode_change_s):
        suffix = "" if bad is None else f" for {bad.mode}"
        raise TransferInputError(f"mode config has an invalid time{suffix}")


def validate_calibration(calibration: CalibrationState) -> None:
    """α must be positive and finite; β and n finite (n ≥ 0)."""
    for profile_id, p in calibration.personal.items():
        if not _is_positive(p.alpha) or not _is_non_negative(p.n):
            raise TransferInputError(f"calibration for profile '{profile_id}' is invalid")
    for key, pair in calibration.pairs.items():
        if not math.isfinite(pair.beta_s) or not _is_non_negative(pair.n):
            raise TransferInputError(f"calibration for pair '{key}' is invalid")
