"""Logged outcomes as censored observations of the time a transfer actually took.

The fit compares what happened with your *uncalibrated* personal model, with your profile as you
had it set when you logged the outcome. For one outcome:

- **M**, the model's movement: walking along the platforms plus the path. It comes from the
  record's ``predicted.personal`` (your personal estimate, recorded also when the prediction
  shown was the official change time), or, for records without it, from a personal predicted
  breakdown (``on_platform + horizontal + vertical``). The breakdown keeps these terms
  uncalibrated and puts the whole calibration (any wait included) in its own ``calibration``
  term, so leaving that term out gives the uncalibrated model.
- **P**, the physical fixed part: getting off plus the ticket gates, from the same source. The
  door-close lead and the personal reserve are margins the model adds on top of the time you
  physically need; an outcome says whether you caught the train, so they are not part of what it
  observes (and calibration never learns them away).
- **A**, the available time: the live available time when the outcome was logged in live mode;
  otherwise the search's available time. Live data at most ``LIVE_FRESH_S`` old counts as live
  below; older live data still gives A.
- **W**, the movement you actually needed: ``T − P``, where T is the time from arrival to the
  doors of the onward train.

Each outcome bounds W (margins below):

| Outcome | Observation of W |
|---|---|
| any, with seconds noted (s) | W ≈ A − s − P (made) or A + s − P (missed), noise ``sigma_point`` |
| room, no seconds | W < A − P − ``ROOM_MARGIN_S`` |
| just, no seconds | A − P − ``JUST_MARGIN_S`` ≤ W ≤ A − P |
| missed, no seconds | W > A − P |

**Outliers.** The noise is a mixture of two normals: with probability 1 − ``OUTLIER_SHARE`` it
has the spread σ below, otherwise ``OUTLIER_SPREAD`` times that (a wrong platform, a train held
at the doors, a misremembered number). An outcome far from what the model and the other outcomes
expect is taken to be of the wide kind, whose pull is 1 / ``OUTLIER_SPREAD``² of an ordinary
one, so one outcome cannot drag the fit; many that agree still move it. Without live data, a
missed outcome (with or without seconds) only says W > A − P, and only with probability
``MISS_WITHOUT_LIVE_INFORMATIVE``: the rest of the time it is taken to be explained by a late
inbound train, which says nothing about your pace.

**Impossible outcomes** are left out (``implausible``): a walk below 0 s, or more than
``IMPLAUSIBLE_MARGIN_S`` beyond the longest walk calibration can produce for the transfer,
``ALPHA_MAX`` × M + ``BETA_MAX_S`` (a point outside that range; room or just with an upper bound
below 0; just or missed with a lower bound above it). The upper bound lies far enough beyond what
calibration can learn that leaving those outcomes out cannot bias a correction it can learn.

**Which pair.** The pair is the logged one, unless live data changed the onward platform: then
the walk went to the platform live data named, so the outcome is attributed to that pair, with M
from the server's re-estimate for it (``live.movement_s``) and P as above. When the current
timetable does not know that platform the outcome is left out (``platform-unknown``); without the
re-estimate's movement too (``no-estimate-for-new-platform``).

**Without your profile's estimate.** A record whose prediction was the official change time (a
breakdown holding only ``reserve``) and that has no ``predicted.personal`` is left out
(``no-profile-estimate``): the server does not know how you had your profile set.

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

from .caps import ALPHA_MAX, BETA_MAX_S

ROOM_MARGIN_S: Final = 10.0
"""'Room to spare' without seconds: at least this much to spare."""
JUST_MARGIN_S: Final = 10.0
"""'Just made it' without seconds: between 0 and this much to spare."""
SIGMA_WALK_S: Final = 15.0
"""Day-to-day spread of your own transfer time on one pair (door position, crowds)."""
SIGMA_SPARE_S: Final = 10.0
"""Spread of your own estimate of the seconds you had to spare or missed it by."""
SIGMA_PLANNED_AVAILABLE_S: Final = 30.0
"""Extra spread of the available time without live data (minute-rounded published times, small
delays)."""
MISS_WITHOUT_LIVE_INFORMATIVE: Final = 0.5
"""Without live data, the share of misses taken to say something about your pace."""
OUTLIER_SHARE: Final = 0.05
"""The share of outcomes whose noise is wide (an outlier)."""
OUTLIER_SPREAD: Final = 5.0
"""How much wider an outlier's noise is."""
IMPLAUSIBLE_MARGIN_S: Final = 300.0
"""How far beyond the longest calibrated walk an outcome may imply a walk (5 minutes)."""
LIVE_FRESH_S: Final = 60
"""Live data at most this old counts as live (decision M9: older is STALE)."""
HALF_LIFE_S: Final = 365 * 86400
"""An outcome's weight halves with each year of age (decision M15)."""

Kind = Literal["point", "below", "between", "above"]
Exclusion = Literal[
    "before-reset",
    "no-profile-estimate",
    "no-estimate-for-new-platform",
    "platform-unknown",
    "implausible",
]


class TransferInterpreter(Protocol):
    """What the fit needs from the timetable in service (the server provides it)."""

    def platform_id(self, complex_id: str, code: str) -> str | None:
        """The rail platform of ``complex_id`` with this code (case-insensitive; live data
        names rail platforms only), or None."""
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
    """True when live data at most ``LIVE_FRESH_S`` old measured the available time."""
    movement_s: float
    fixed_s: float
    available_s: float
    kind: Kind
    lower_s: float
    """Lower bound (or the point value) of W; -inf when none."""
    upper_s: float
    """Upper bound (or the point value) of W; +inf when none."""
    sigma_s: float
    """The spread of the ordinary noise (an outlier's is ``OUTLIER_SPREAD`` times wider)."""
    ordinary: float
    """The weight of the ordinary noise in the likelihood."""
    outlier: float
    """The weight of the wide noise."""
    explained: float
    """The likelihood part that does not depend on W: for a miss without live data, the chance
    that a late inbound train explains it (0 otherwise)."""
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


def _personal_parts(record: OutcomeRecord) -> tuple[float, float] | None:
    """(M, P) of your personal estimate with your profile as set, or None when not recorded."""
    personal = record.predicted.personal
    if personal is not None:
        return personal.movement_s, personal.fixed_s
    b = record.predicted.breakdown
    if _is_official_time(b, record.predicted.needed_s):
        return None
    movement = b.get("on_platform", 0) + b.get("horizontal", 0) + b.get("vertical", 0)
    return movement, b.get("alight", 0) + b.get("gates", 0)


def longest_walk_s(movement_s: float) -> float:
    """The longest walk an outcome may imply for a transfer whose model movement is M."""
    return ALPHA_MAX * movement_s + BETA_MAX_S + IMPLAUSIBLE_MARGIN_S


def _plausible(kind: Kind, lower: float, upper: float, movement_s: float) -> bool:
    longest = longest_walk_s(movement_s)
    if kind == "point":
        return 0 <= lower <= longest
    return upper >= 0 and lower <= longest


def observe(record: OutcomeRecord, now: int, model: TransferInterpreter) -> Observation | Excluded:
    """The observation one outcome makes (``now`` sets its age)."""
    t = record.transfer
    live = record.live
    walk_start = walk_start_of(record)
    parts = _personal_parts(record)
    if parts is None:
        return Excluded(record.id, "no-profile-estimate")
    movement, fixed = parts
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
        if changed:
            if live.movement_s is None:
                return Excluded(record.id, "no-estimate-for-new-platform")
            movement = live.movement_s
        to_platform_id = actual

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
    kind: Kind
    if outcome == Outcome.MISSED and not fresh:
        kind, lower, upper = "above", budget, math.inf
    elif spare is not None:
        # The outcome gives the sign: seconds to spare when made, missed by when missed.
        value = budget + abs(spare) if outcome == Outcome.MISSED else budget - abs(spare)
        kind, lower, upper = "point", value, value
    elif outcome == Outcome.ROOM:
        kind, lower, upper = "below", -math.inf, budget - ROOM_MARGIN_S
    elif outcome == Outcome.JUST:
        kind, lower, upper = "between", budget - JUST_MARGIN_S, budget
    else:
        kind, lower, upper = "above", budget, math.inf
    if not _plausible(kind, lower, upper, movement):
        return Excluded(record.id, "implausible")

    sigma = sigma_point(fresh) if kind == "point" else sigma_censored(fresh)
    informs = MISS_WITHOUT_LIVE_INFORMATIVE if outcome == Outcome.MISSED and not fresh else 1.0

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
        ordinary=informs * (1 - OUTLIER_SHARE),
        outlier=informs * OUTLIER_SHARE,
        explained=1 - informs,
        weight=decay_weight(now - walk_start),
    )
