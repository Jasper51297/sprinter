"""Logged outcomes as censored observations of the time a transfer actually took.

The fit compares what happened with the *uncalibrated* personal model. For one outcome:

- **M**, the model's movement: walking along the platforms plus the path
  (``on_platform + horizontal + vertical`` of the predicted breakdown). The breakdown keeps these
  terms uncalibrated and puts the whole calibration (any wait included) in its own
  ``calibration`` term, so leaving that term out gives the uncalibrated model.
- **P**, the physical fixed part: ``alight + gates``. The door-close lead and the personal
  reserve are margins the model adds on top of the time you physically need; an outcome says
  whether you caught the train, so they are not part of what it observes (and calibration never
  learns them away).
- **A**, the available time: from live data when the outcome was logged in live mode with
  data at most ``LIVE_FRESH_S`` old; otherwise the search's available time, which is noisier
  (the inbound train may have been late).
- **W**, the movement you actually needed: ``T − P``, where T is the time from arrival to the
  doors of the onward train.

Each outcome bounds W (margins below):

| Outcome | Observation of W |
|---|---|
| any, with seconds noted (s) | W ≈ A − s − P (made) or A + s − P (missed), noise ``sigma_point`` |
| room, no seconds | W < A − P − ``ROOM_MARGIN_S`` |
| just, no seconds | A − P − ``JUST_MARGIN_S`` ≤ W ≤ A − P |
| missed, no seconds | W > A − P |

Without fresh live data, a missed outcome (with or without seconds) only says W > A − P, and
only with probability ``MISS_WITHOUT_LIVE_INFORMATIVE``: the rest of the time the miss is taken
to be explained by a late inbound train, which says nothing about your pace.

**Which pair.** The pair is the logged one, unless live data changed the onward platform: then
the walk went to the platform live data named, so the outcome is attributed to that pair, and
its movement comes from the transfer model for that pair (``TransferInterpreter``). An outcome
whose new platform the current timetable does not know is left out (``platform-unknown``).

**Official-time predictions.** For a change the official rules allowed, the search may have
predicted the official change time, whose breakdown holds only ``reserve``. Its movement and
fixed part then come from the transfer model as well, with the default parameters of the logged
profile (the server does not know how you edited it). Without a model path it is left out
(``no-model``).

The time bucket is the engine's (``sprinter_engine.time_ams.time_bucket``), at the moment the
walk started: the record's ``inbound_arrival``, or ``at`` (when it was logged) for records
without it. The weight halves every ``HALF_LIFE_S`` of age (decision M15).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal, Protocol

from sprinter_contracts.common import Outcome
from sprinter_contracts.outcome import BreakdownTerm, OutcomeRecord
from sprinter_engine.time_ams import TimeBucket, time_bucket

ROOM_MARGIN_S: Final = 10.0
"""'Room to spare' without seconds: at least this much to spare."""
JUST_MARGIN_S: Final = 10.0
"""'Just made it' without seconds: between 0 and this much to spare."""
SIGMA_WALK_S: Final = 15.0
"""Day-to-day spread of your own transfer time on one pair (door position, crowds)."""
SIGMA_SPARE_S: Final = 10.0
"""Spread of your own estimate of the seconds you had to spare or missed it by."""
SIGMA_PLANNED_AVAILABLE_S: Final = 30.0
"""Extra spread of the available time when no fresh live data measured it (minute-rounded
published times, small delays)."""
MISS_WITHOUT_LIVE_INFORMATIVE: Final = 0.5
"""Without fresh live data, the share of misses taken to say something about your pace."""
LIVE_FRESH_S: Final = 60
"""Live data at most this old measures the available time (decision M9: older is STALE)."""
HALF_LIFE_S: Final = 365 * 86400
"""An outcome's weight halves with each year of age (decision M15)."""

Kind = Literal["point", "below", "between", "above"]
Exclusion = Literal["before-reset", "no-model", "platform-unknown"]


@dataclass(frozen=True, slots=True)
class ModelParts:
    """The uncalibrated personal model's view of one transfer."""

    movement_s: float
    """M: along the platforms plus the path."""
    fixed_s: float
    """P: getting off plus the ticket gates."""


class TransferInterpreter(Protocol):
    """What the fit needs from the timetable and the transfer model (the server provides it)."""

    def parts(
        self,
        *,
        complex_id: str,
        from_platform_id: str,
        to_platform_id: str,
        profile_id: str,
        inbound_trip_id: str,
        onward_trip_id: str,
        at: int,
    ) -> ModelParts | None:
        """The uncalibrated personal model for this pair with the profile's default
        parameters; None when the timetable does not know the pair or no path exists."""
        ...

    def platform_id(self, complex_id: str, code: str) -> str | None:
        """The platform of ``complex_id`` with this code (case-insensitive), or None."""
        ...


@dataclass(frozen=True, slots=True)
class Observation:
    record_id: str
    at: int
    """When the outcome was logged."""
    walk_start: int
    profile_id: str
    complex_id: str
    from_platform_id: str
    to_platform_id: str
    """The platform walked to (live data's, after a platform change)."""
    bucket: TimeBucket
    outcome: Outcome
    platform_changed: bool
    live: bool
    """True when fresh live data measured the available time."""
    movement_s: float
    fixed_s: float
    available_s: float
    kind: Kind
    lower_s: float
    """Lower bound (or the point value) of W; -inf when none."""
    upper_s: float
    """Upper bound (or the point value) of W; +inf when none."""
    sigma_s: float
    informative: float
    """Probability that the observation says anything about W (1 except for misses without
    fresh live data)."""
    weight: float
    """0.5 ** (age / HALF_LIFE_S)."""

    @property
    def pair_key(self) -> str:
        """``complexId|fromPlatformId|toPlatformId|timeBucket``, the engine's calibration key."""
        return f"{self.complex_id}|{self.from_platform_id}|{self.to_platform_id}|{self.bucket}"

    @property
    def observed_movement_s(self) -> float | None:
        """W when the outcome noted seconds (a point observation), else None."""
        return self.lower_s if self.kind == "point" else None


@dataclass(frozen=True, slots=True)
class Excluded:
    record_id: str
    reason: Exclusion


def sigma_point(live: bool) -> float:
    return math.sqrt(
        SIGMA_WALK_S**2 + SIGMA_SPARE_S**2 + (0 if live else SIGMA_PLANNED_AVAILABLE_S**2)
    )


def sigma_censored(live: bool) -> float:
    return math.sqrt(SIGMA_WALK_S**2 + (0 if live else SIGMA_PLANNED_AVAILABLE_S**2))


SIGMA_REFERENCE_S: Final = sigma_point(True)
"""The spread of the most precise observation (live data, seconds noted). The priors are worth
``PRIOR_OUTCOMES`` observations of this kind."""


def decay_weight(age_s: float) -> float:
    return float(0.5 ** (max(0.0, age_s) / HALF_LIFE_S))


def _is_official_time(breakdown: Mapping[BreakdownTerm, float], needed_s: float) -> bool:
    """The search predicted the official change time: everything is in ``reserve``."""
    personal: tuple[BreakdownTerm, ...] = (
        "alight",
        "on_platform",
        "horizontal",
        "vertical",
        "gates",
        "door_lead",
    )
    return (
        all(breakdown.get(k, 0) == 0 for k in personal) and breakdown.get("reserve", 0) == needed_s
    )


def walk_start_of(record: OutcomeRecord) -> int:
    arrival = record.transfer.inbound_arrival
    return record.at if arrival is None else arrival


def observe(record: OutcomeRecord, now: int, model: TransferInterpreter) -> Observation | Excluded:
    """The observation one outcome makes (``now`` sets its age)."""
    t = record.transfer
    b = record.predicted.breakdown
    live = record.live
    walk_start = walk_start_of(record)
    to_platform_id = t.to_platform_id
    changed = False
    if live is not None and live.platform_changed:
        actual = (
            None
            if live.platform_code is None
            else model.platform_id(t.complex_id, live.platform_code)
        )
        if actual is None:
            return Excluded(record.id, "platform-unknown")
        changed = actual != t.to_platform_id
        to_platform_id = actual

    official = _is_official_time(b, record.predicted.needed_s)
    if official or changed:
        parts = model.parts(
            complex_id=t.complex_id,
            from_platform_id=t.from_platform_id,
            to_platform_id=to_platform_id,
            profile_id=str(record.profile_id),
            inbound_trip_id=t.inbound_trip_id,
            onward_trip_id=t.onward_trip_id,
            at=walk_start,
        )
        if parts is None:
            return Excluded(record.id, "no-model")
        movement = parts.movement_s
        # A personal breakdown knows your own getting-off time; the gates do not depend on the
        # platform.
        fixed = parts.fixed_s if official else b.get("alight", 0) + b.get("gates", 0)
    else:
        movement = b.get("on_platform", 0) + b.get("horizontal", 0) + b.get("vertical", 0)
        fixed = b.get("alight", 0) + b.get("gates", 0)

    fresh = (
        live is not None
        and live.available_s is not None
        and (live.age_s is None or live.age_s <= LIVE_FRESH_S)
    )
    if live is not None and live.available_s is not None:
        available = live.available_s  # stale live data is still closer than the plan
    else:
        available = record.predicted.available_s
    budget = available - fixed  # W at which you arrive exactly at departure

    outcome = record.outcome
    spare = record.spare_s
    informative = 1.0
    kind: Kind
    if outcome == Outcome.MISSED and not fresh:
        kind, lower, upper = "above", budget, math.inf
        sigma = sigma_censored(fresh)
        informative = MISS_WITHOUT_LIVE_INFORMATIVE
    elif spare is not None:
        # The outcome gives the sign: seconds to spare when made, missed by when missed.
        value = budget + abs(spare) if outcome == Outcome.MISSED else budget - abs(spare)
        kind, lower, upper = "point", value, value
        sigma = sigma_point(fresh)
    elif outcome == Outcome.ROOM:
        kind, lower, upper = "below", -math.inf, budget - ROOM_MARGIN_S
        sigma = sigma_censored(fresh)
    elif outcome == Outcome.JUST:
        kind, lower, upper = "between", budget - JUST_MARGIN_S, budget
        sigma = sigma_censored(fresh)
    else:
        kind, lower, upper = "above", budget, math.inf
        sigma = sigma_censored(fresh)

    return Observation(
        record_id=record.id,
        at=record.at,
        walk_start=walk_start,
        profile_id=str(record.profile_id),
        complex_id=t.complex_id,
        from_platform_id=t.from_platform_id,
        to_platform_id=to_platform_id,
        bucket=time_bucket(walk_start),
        outcome=outcome,
        platform_changed=changed,
        live=fresh,
        movement_s=float(movement),
        fixed_s=float(fixed),
        available_s=float(available),
        kind=kind,
        lower_s=float(lower),
        upper_s=float(upper),
        sigma_s=sigma,
        informative=informative,
        weight=decay_weight(now - walk_start),
    )
