"""Coach advice contracts (decision D30): ``POST /api/coach`` asks, for one itinerary of a
search, which coach to ride in at each change, and answers the itinerary with its changes
estimated again from the trains' positions.

The request carries the itinerary as the search returned it, so the server needs no memory of
searches. The server reads from it only the rides (trip and planned platforms), each change's
fallback and the itinerary's reference for the bet, and checks every index against its own
timetable; everything else it computes again. The request is read in strict mode (no numbers as
text, no 0/1 as booleans) by the route (``sprinter_api/coach.py``).
"""

from __future__ import annotations

import math
from typing import Annotated, Literal, Self

from pydantic import Field, StringConstraints, model_validator

from .common import ApiContract, ProfileId
from .search import MAX_TRANSFERS, ChosenModes, Itinerary, RideLeg, StrictEpoch, TransferLeg

MAX_LEGS = 2 * (MAX_TRANSFERS + 1) - 1
"""Rides and changes of the longest itinerary a search returns."""
MAX_SECONDS = 7 * 86400
"""The saving and the fallbacks' costs a request may carry, either way."""


def _within_a_week(value: float) -> bool:
    return math.isfinite(value) and abs(value) <= MAX_SECONDS


CoachUnavailable = Literal[
    "cancelled",
    "no-train-number",
    "not-today",
    "no-composition",
    "no-station-map",
    "no-position",
    "no-path-position",
]
"""Why a change has no coach advice: the realtime data cancels the inbound or onward train or
skips its stop; a ride without an NS train number (metro, tram, bus); a train not
running today (NS gives compositions with a length for today's trains only); NS gave no usable
composition (or none in time); the station or platform has no map; neither NS nor the stop
boards place the arriving train; the walking path has no position along the platform
(estimated geometry or a change along one platform)."""


class CoachRequest(ApiContract):
    """``POST /api/coach``: which coach to ride in on ``itinerary`` (one itinerary of the
    search, as it was returned), with the signed-in account's stored profile ``profileId``.
    ``snapshotId`` is the search's: the server refuses (409) when its timetable has changed
    since."""

    snapshot_id: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    profile_id: ProfileId
    itinerary: Itinerary
    deadline: StrictEpoch | None = Field(
        description="Arriving by: the search's deadline (SearchView.deadline); null when leaving "
        "after."
    )
    asked_at: StrictEpoch = Field(
        description="The search's result.askedAt: realtime data is as old as at that moment, "
        "as in the search."
    )
    modes: ChosenModes | None = Field(
        default=None,
        description="The search's query.modes (decision D34): a fallback the server searches "
        "again boards only trips of these modes. Null or absent: every mode.",
    )

    @model_validator(mode="after")
    def _shape(self) -> Self:
        legs = self.itinerary.legs
        if not 1 <= len(legs) <= MAX_LEGS or len(legs) % 2 == 0:
            raise ValueError("an itinerary alternates rides and changes")
        for i, leg in enumerate(legs):
            if isinstance(leg, RideLeg) != (i % 2 == 0):
                raise ValueError("an itinerary alternates rides and changes")
            if isinstance(leg, TransferLeg) and leg.fallback is not None:
                for cost in (leg.fallback.cost_vs_baseline_s, leg.fallback.cost_vs_plan_s):
                    if cost is not None and not _within_a_week(cost):
                        raise ValueError("a fallback's cost must be finite, within 7 days")
        saving = self.itinerary.saving_s
        if saving is not None and not _within_a_week(saving):
            raise ValueError("the saving must be finite, within 7 days")
        return self


class CoachAdvice(ApiContract):
    """Where to ride for one change: the coach, counted from the front of the arriving train."""

    coach: int = Field(ge=1, description="The coach to ride in; 1 is the front coach.")
    coaches: int = Field(ge=1, description="Coaches of the train.")
    unit: int | None = Field(
        description="The unit (a part of the train you cannot walk through to the next) the "
        "coach belongs to, counted from the front; null when the order of the units is not "
        "known."
    )
    units: int = Field(ge=1)
    source: Literal["ns", "stop-board"] = Field(
        description="Where the train's position comes from: published by NS, or estimated "
        "from the stop boards in OpenStreetMap."
    )
    door_to_path_m: float = Field(
        ge=0,
        description="Metres along the platform from that coach's nearest door to where your "
        "path leaves the platform.",
    )


class CoachChange(ApiContract):
    """The advice for one change of the itinerary."""

    leg: int = Field(ge=0, description="The change's index in itinerary.legs.")
    advice: CoachAdvice | None
    unavailable: CoachUnavailable | None = Field(
        description="Why there is no advice; null when there is."
    )


class CoachView(ApiContract):
    """``POST /api/coach``: the itinerary with its changes estimated again from the trains'
    positions (a bet: time needed, slack, risk and the bet; an official option: only
    ``personalNeeded``), and per change the coach to ride in."""

    itinerary: Itinerary
    changes: list[CoachChange]
    updated: bool = Field(
        description="True when at least one estimate used a train's position: the chance and "
        "the bet were worked out again."
    )
