"""Outcome log contracts: how an attempted transfer went, as logged by the traveller.

- ``OutcomeRecord``: one logged transfer (what was predicted, what happened). ``transfer`` and
  ``predicted`` are those of the search the transfer came from; ``live`` (``LiveContext``) is set
  when the outcome was logged in live mode and says what live data showed then, and how old that
  data was.
- ``StoredOutcome``: a record plus the names the history list shows (``display``; null for
  imported records). The server stores these (``/api/outcomes``).
- ``OutcomeExport``: the export and import file format (``GET /api/outcomes/export``,
  ``POST /api/outcomes/import``, and the app's own export).

Limits:

- Record ids (``OUTCOME_ID``): 1–64 characters ``A–Z a–z 0–9 _ -`` (the app's
  ``crypto.randomUUID()`` ids fit), so every id can be used in a URL.
- Station, platform and trip ids (``REF_ID``): 1–64 characters ``A–Z a–z 0–9`` and
  ``: @ . _ ~ + / -``, starting with a letter or digit (the snapshot's ids look like
  ``stoparea:17894``, ``2860697``, ``399185453@20261214``).
- Display names: 1–60 characters, no control characters.
- Platform codes (``PLATFORM_CODE``): 1–16 characters ``A–Z a–z 0–9``, ``. _ / -`` and
  spaces, starting with a letter or digit and not ending with a space (``5a``, ``1-2``, the bus
  platforms ``B5 - B7``).
- Numbers are JSON numbers (never text), finite, and seconds lie within one day (``DAY_S``):
  available times and breakdown terms from -86,400 to 86,400; times needed and the parts of a
  personal estimate from 0 to 86,400. The breakdown holds only the
  eight terms of a ``TransferBreakdown`` (``BREAKDOWN_TERMS``). The age of live data is a whole
  number of seconds from 0 to 2^32 - 1.
- ``MAX_RECORDS`` (20,000) bounds an export file, an import file and the server's store alike,
  so everything the server stores can be exported, and every export can be imported again.
"""

from __future__ import annotations

from typing import Annotated, Final, Literal, get_args

from pydantic import ConfigDict, Field, StrictBool, StringConstraints
from pydantic.alias_generators import to_camel

from .common import FORMAT_VERSION, Contract, Epoch, Outcome, ProfileId, ServiceDate

MAX_RECORDS: Final = 20_000
SPARE_LIMIT_S: Final = 600
DAY_S: Final = 86_400
"""The physical bound on every number of seconds in a record."""
OUTCOME_ID: Final = r"^[A-Za-z0-9_-]{1,64}$"
PLATFORM_CODE: Final = r"^[A-Za-z0-9](?:[A-Za-z0-9._/ -]{0,14}[A-Za-z0-9._/-])?$"
REF_ID: Final = r"^[A-Za-z0-9][A-Za-z0-9:@._~+/-]{0,63}$"
OutcomeId = Annotated[str, StringConstraints(pattern=OUTCOME_ID)]
RefId = Annotated[str, StringConstraints(pattern=REF_ID)]
DisplayText = Annotated[
    str, StringConstraints(min_length=1, max_length=60, pattern=r"^[^\x00-\x1f\x7f]+$")
]
Finite = Annotated[float, Field(strict=True, ge=-DAY_S, le=DAY_S, allow_inf_nan=False)]
"""A JSON number of seconds (never text) within one day either way."""
NonNegative = Annotated[float, Field(strict=True, ge=0, le=DAY_S, allow_inf_nan=False)]
"""A JSON number of seconds from 0 to one day."""
PlatformCodeText = Annotated[str, StringConstraints(pattern=PLATFORM_CODE)]
SpareSeconds = Annotated[int, Field(strict=True, ge=-SPARE_LIMIT_S, le=SPARE_LIMIT_S)]
StrictEpoch = Annotated[Epoch, Field(strict=True)]
AgeSeconds = Annotated[int, Field(strict=True, ge=0, le=2**32 - 1)]
BreakdownTerm = Literal[
    "alight",
    "on_platform",
    "horizontal",
    "vertical",
    "gates",
    "door_lead",
    "reserve",
    "calibration",
]
BREAKDOWN_TERMS: Final = get_args(BreakdownTerm)


class TransferRef(Contract):
    complex_id: RefId
    from_platform_id: RefId
    to_platform_id: RefId
    inbound_trip_id: RefId
    onward_trip_id: RefId
    service_date: ServiceDate
    inbound_arrival: StrictEpoch | None = Field(
        default=None,
        description="When the inbound train arrived at the station as the search had it "
        "(planned, or realtime when the search used live data): where the walk starts. Null or "
        "absent: not recorded (the calibration fit then uses the record's `at`).",
    )


class PersonalPrediction(Contract):
    """The personal model's estimate with your profile as you had it set (uncalibrated parts)."""

    movement_s: NonNegative = Field(
        description="Along the platforms plus the path: on_platform + horizontal + vertical."
    )
    fixed_s: NonNegative = Field(description="Getting off plus the ticket gates: alight + gates.")


class PredictedTransfer(Contract):
    needed_s: NonNegative
    available_s: Finite
    breakdown: Annotated[
        dict[BreakdownTerm, Finite],
        Field(description="Seconds per term of the estimate (TransferBreakdown, snake_case)."),
    ]
    personal: PersonalPrediction | None = Field(
        default=None,
        description="Your personal estimate for this transfer, also when the prediction above is "
        "the official change time (the search's personalNeeded). Null or absent: no path for your "
        "profile, or not recorded; the calibration fit then leaves an official-time prediction "
        "out.",
    )


class LiveContext(Contract):
    """What live mode showed when the outcome was logged there."""

    platform_code: PlatformCodeText | None = Field(
        description="The onward platform the live data assigned (null: it named none)."
    )
    platform_changed: StrictBool = Field(
        description="True when that platform differs from the one the search planned."
    )
    available_s: Finite | None = Field(
        description="Onward departure minus inbound arrival from the live data, in seconds "
        "(null: no live data for either train)."
    )
    needed_s: NonNegative | None = Field(
        description="Your time needed to the changed platform as the server re-estimated it "
        "(null: no platform change, or no estimate)."
    )
    movement_s: NonNegative | None = Field(
        default=None,
        description="The movement in that re-estimate, with your profile: on_platform + "
        "horizontal + vertical (null or absent: no platform change, no estimate, or not "
        "recorded).",
    )
    age_s: AgeSeconds | None = Field(
        default=None,
        description="How old the live data was when the outcome was logged, in whole seconds: "
        "the logging time minus the fetch time of the oldest live train state used (null or "
        "absent: no live data, or not recorded).",
    )


class OutcomeRecord(Contract):
    id: OutcomeId
    at: StrictEpoch
    transfer: TransferRef
    profile_id: ProfileId
    predicted: PredictedTransfer
    outcome: Outcome
    spare_s: SpareSeconds | None = None
    live: LiveContext | None = Field(
        default=None, description="Set when the outcome was logged in live mode."
    )


class OutcomeDisplay(Contract):
    """Names shown in the history list, taken from the search the transfer came from."""

    model_config = ConfigDict(alias_generator=to_camel, serialize_by_alias=True)

    station: DisplayText
    from_platform: DisplayText
    to_platform: DisplayText
    inbound: DisplayText
    onward: DisplayText


class StoredOutcome(Contract):
    """``POST /api/outcomes`` stores one; ``GET /api/outcomes`` lists them, newest first."""

    record: OutcomeRecord
    display: OutcomeDisplay | None


class SpareUpdate(Contract):
    """``PATCH /api/outcomes/{id}``: the seconds you had to spare (null: not given)."""

    spare_s: SpareSeconds | None


class OutcomeExport(Contract):
    format_version: Literal[1] = FORMAT_VERSION
    exported_at: StrictEpoch
    app_version: Annotated[str, StringConstraints(pattern=r"^[ -~]{1,64}$")]
    records: Annotated[list[OutcomeRecord], Field(max_length=MAX_RECORDS)]


class ImportResult(Contract):
    """``POST /api/outcomes/import``: records whose id was new, and those already stored."""

    added: int
    skipped: int
