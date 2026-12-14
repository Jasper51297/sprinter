"""Calibration contracts: the learning loop's setting and what the server learned from your
outcomes (decisions M13–M15, D16).

- ``CalibrationSettings``: the server-side setting (``GET``/``PUT /api/calibration/settings``):
  whether searches use what was learned, and from when outcomes count. "Reset learning" sets
  ``learn_from``; it deletes nothing.
- ``CalibrationView``: ``GET /api/calibration``: the speed factors, and per station and platform
  pair your outcomes, how your time compared with the model's, and the learned corrections.

The summaries inside ``StatusView`` and ``SearchView`` are ``CalibrationStatus`` and
``SearchCalibration`` in ``search.py``.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, StrictBool

from .common import ApiContract, Epoch, Mode, ProfileId
from .search import StrictEpoch

TimeBucket = Literal["weekday-peak", "weekday-offpeak", "weekend"]
"""The engine's time-of-day bucket: weekday 06:30–09:00 and 16:00–18:30 (Europe/Amsterdam) are
peak, the rest of the weekday off-peak, Saturday and Sunday weekend."""
LeftOutReason = Literal[
    "before-reset",
    "no-profile-estimate",
    "no-estimate-for-new-platform",
    "platform-unknown",
    "implausible",
]


class CalibrationSettings(ApiContract):
    """``GET``/``PUT /api/calibration/settings``."""

    enabled: StrictBool = Field(
        description="Plan with what was learned from your outcomes (off: the model as it is)."
    )
    learn_from: StrictEpoch | None = Field(
        description="Only outcomes logged at or after this time are learned from (null: all). "
        "Your history still shows every outcome."
    )


class SpeedFactor(ApiContract):
    profile_id: ProfileId | None = Field(
        description="The profile; null for the shared factor, which a profile without outcomes "
        "of its own uses."
    )
    factor: float = Field(
        description="Multiplies the model's movement time (1 = the model as it is; 0.7–1.4)."
    )
    outcomes: int = Field(
        description="Outcomes logged with this profile that the fit used (shared: all of them)."
    )
    effective_outcomes: float = Field(description="The same, weighted by age.")


class PairCorrection(ApiContract):
    bucket: TimeBucket
    correction_s: float = Field(
        description="Seconds added to the movement on this pair in this bucket (negative: "
        "removed; −30 to +180)."
    )
    outcomes: int
    effective_outcomes: float


class PlatformName(ApiContract):
    id: str
    code: str | None = Field(description="Platform code ('5a'); null for metro platforms.")
    mode: Mode | None = Field(description="null: the current timetable does not know it.")


class PairSummary(ApiContract):
    from_platform: PlatformName
    to_platform: PlatformName
    outcomes: int
    room: int
    just: int
    missed: int
    timed: int = Field(description="Outcomes with seconds noted (the comparison uses these).")
    median_vs_model_s: float | None = Field(
        description="Median of your time on your feet minus the model's (uncalibrated) for the "
        "same, over the timed outcomes; negative: you were faster. Null without timed outcomes."
    )
    last_at: Epoch
    corrections: list[PairCorrection] = Field(
        description="What the fit learned for this pair, per time bucket (empty: nothing)."
    )


class StationSummary(ApiContract):
    complex_id: str
    name: str | None = Field(description="null: the current timetable does not know it.")
    outcomes: int
    room: int
    just: int
    missed: int
    timed: int
    median_vs_model_s: float | None
    pairs: list[PairSummary]


class LeftOut(ApiContract):
    reason: LeftOutReason = Field(
        description="before-reset: logged before ``learnFrom``; no-profile-estimate: logged "
        "without your profile's estimate (an official-time prediction without "
        "``predicted.personal``); no-estimate-for-new-platform: live data moved the train to "
        "another platform and the record has no estimate for it; platform-unknown: that platform "
        "is not in the current timetable; implausible: the outcome implies a walk below 0 s or "
        "above 10 minutes."
    )
    outcomes: int


class CalibrationView(ApiContract):
    """``GET /api/calibration``: what the server learned from your outcomes."""

    settings: CalibrationSettings
    in_use: bool = Field(description="True when searches plan with what was learned now.")
    refused: bool = Field(
        description="True when what was fitted failed its checks (not finite, or outside the "
        "caps): searches plan without it, and the factors shown are 1."
    )
    updating: bool = Field(description="True while a change waits to be learned from.")
    fitted_at: Epoch = Field(description="Server time of the fit shown.")
    outcomes: int = Field(description="Outcomes on the server.")
    outcomes_used: int
    effective_outcomes: float = Field(description="The outcomes used, weighted by age.")
    left_out: list[LeftOut]
    overall: SpeedFactor
    profiles: list[SpeedFactor]
    stations: list[StationSummary] = Field(
        description="Every station with outcomes, most outcomes first."
    )
