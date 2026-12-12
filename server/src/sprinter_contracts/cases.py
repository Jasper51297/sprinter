"""Verification case contracts.

Authoring format (``GoldenCase`` / ``NegativeCase``): one YAML file per case, written by hand
under ``data/golden/`` and ``data/negative/``. See docs/golden-cases.md. The format is meant to
match how you remember a connection: station names, local clock times, train numbers if you
know them.

Resolved format (``ResolvedCaseSet``): produced by the Python resolver, which looks each case up
in its frozen fixture snapshot. Both verification harnesses (``sprinter_data.verify`` and
``web/verify``) read only resolved cases.
"""

from __future__ import annotations

import datetime as dt
from typing import Annotated, Literal, Self

from pydantic import ConfigDict, Field, StringConstraints, model_validator

from .common import (
    FORMAT_VERSION,
    Contract,
    Epoch,
    NonEmpty,
    Outcome,
    ProfileId,
    ServiceDate,
    Slug,
)

LocalTime = Annotated[
    str,
    StringConstraints(pattern=r"^([01]?\d|2\d|3[0-5]):[0-5]\d$"),
    Field(
        description="Local clock time HH:MM (Europe/Amsterdam) on the case's date. "
        "After midnight, keep counting: '24:15' is 00:15 the next morning (GTFS style).",
        examples=["14:31", "9:05", "24:15"],
    ),
]
TrainNumber = Annotated[str, StringConstraints(pattern=r"^\d{1,6}$")]
FixtureId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_]+$")]


class TrainRef(Contract):
    """Identify one train at the transfer station. Give the train number, the time, or both."""

    # Lets you write `train: 3567` and `platform: 5` without quotes.
    model_config = ConfigDict(coerce_numbers_to_str=True)

    train: TrainNumber | None = Field(default=None, description="Train number (ritnummer).")
    time: LocalTime | None = Field(
        default=None, description="Arrival (for 'arrive') or departure (for 'depart') time."
    )
    platform: str | None = Field(
        default=None,
        description="Platform as shown on the boards ('5a'). Checked against the timetable and "
        "used to choose between trains that otherwise match; '14' also matches a section such "
        "as '14a' when no matching train uses '14' itself.",
    )

    @model_validator(mode="after")
    def _identifiable(self) -> Self:
        if self.train is None and self.time is None:
            raise ValueError("give at least the train number or the time")
        return self


class TransferSpec(Contract):
    station: NonEmpty = Field(
        description="Station name ('Utrecht Centraal') or NS station code ('ut')."
    )
    arrive: TrainRef = Field(description="The train you arrive on.")
    depart: TrainRef = Field(description="The train you want to catch.")


class CaseQuery(Contract):
    from_: NonEmpty = Field(alias="from", description="Origin station name or code.")
    to: NonEmpty = Field(description="Destination station name or code.")
    depart_after: LocalTime
    profile: ProfileId = ProfileId.RUNNING


class Observation(Contract):
    """What happened when you actually did it (optional): a record only, no check uses it."""

    outcome: Outcome
    spare_s: Annotated[int, Field(ge=-600, le=600)] | None = Field(
        default=None, description="Seconds to spare when you boarded (negative = missed by)."
    )
    on: dt.date | None = Field(default=None, description="When you did it (YYYY-MM-DD).")


class GoldenCase(Contract):
    """A real tight connection you know exists. The engine must find it."""

    id: Slug
    description: NonEmpty
    fixture: FixtureId = Field(description="Frozen timetable, e.g. 'tt2027_20261214'.")
    date: dt.date = Field(description="Service date of the journey (YYYY-MM-DD).")
    query: CaseQuery
    transfer: TransferSpec
    observed: Observation | None = None
    notes: str | None = None


class NegativeCase(Contract):
    """A transfer that is genuinely impossible. The engine must never offer it."""

    id: Slug
    description: NonEmpty
    fixture: FixtureId
    date: dt.date
    transfer: TransferSpec
    reason: NonEmpty = Field(description="Why it is impossible (distance, stairs, time).")
    profiles: Annotated[list[ProfileId], Field(min_length=1)] = Field(
        default_factory=lambda: list(ProfileId)
    )


# ---- resolved form (Python resolver -> verification harnesses) -------------------------------


class ResolvedTrainRef(Contract):
    trip_id: NonEmpty
    train_number: str | None
    platform_id: NonEmpty
    time: Epoch


class ResolvedTransfer(Contract):
    complex_id: NonEmpty
    arrive: ResolvedTrainRef
    depart: ResolvedTrainRef


class ResolvedQuery(Contract):
    from_complex_id: NonEmpty
    to_complex_id: NonEmpty
    depart_after: Epoch
    profile: ProfileId


class ResolvedCase(Contract):
    id: Slug
    kind: Literal["golden", "negative"]
    source_file: NonEmpty
    fixture: FixtureId
    service_date: ServiceDate
    query: ResolvedQuery | None = Field(description="Present for golden cases.")
    transfer: ResolvedTransfer
    profiles: list[ProfileId]
    observed: Observation | None = None


class CaseError(Contract):
    source_file: NonEmpty
    message: NonEmpty


class ResolvedCaseSet(Contract):
    format_version: Literal[1] = FORMAT_VERSION
    cases: list[ResolvedCase]
    errors: list[CaseError] = Field(
        description="Cases that could not be validated or resolved. The verification harnesses "
        "report each one with status ERROR."
    )
