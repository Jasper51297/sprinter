"""Outcome log contracts: how an attempted transfer went, as logged by the traveller.

- ``OutcomeRecord``: one logged transfer (what was predicted, what happened).
- ``StoredOutcome``: a record plus the names the history list shows (``display``; null for
  imported records). The server stores these (``/api/outcomes``) and the app keeps the same
  shape.
- ``OutcomeExport``: the export and import file format (``GET /api/outcomes/export``,
  ``POST /api/outcomes/import``, and the app's own export).

The limits match the app's import checks: texts of at most 200 characters, finite numbers (JSON
numbers, never text), at most 20 breakdown terms and 20,000 records per file.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import ConfigDict, Field, StringConstraints
from pydantic.alias_generators import to_camel

from .common import FORMAT_VERSION, Contract, Epoch, Outcome, ProfileId, ServiceDate

MAX_TEXT = 200
MAX_IMPORT_RECORDS = 20_000
SPARE_LIMIT_S = 600

Text = Annotated[str, StringConstraints(min_length=1, max_length=MAX_TEXT)]
Finite = Annotated[float, Field(strict=True, allow_inf_nan=False)]
"""A finite JSON number (never text)."""
SpareSeconds = Annotated[int, Field(strict=True, ge=-SPARE_LIMIT_S, le=SPARE_LIMIT_S)]
StrictEpoch = Annotated[Epoch, Field(strict=True)]


class TransferRef(Contract):
    complex_id: Text
    from_platform_id: Text
    to_platform_id: Text
    inbound_trip_id: Text
    onward_trip_id: Text
    service_date: ServiceDate


class PredictedTransfer(Contract):
    needed_s: Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]
    available_s: Finite
    breakdown: Annotated[
        dict[Text, Finite],
        Field(
            max_length=20,
            description=(
                "alight, on_platform, horizontal, vertical, gates, door_lead, reserve, calibration."
            ),
        ),
    ]


class OutcomeRecord(Contract):
    id: Text
    at: StrictEpoch
    transfer: TransferRef
    profile_id: ProfileId
    predicted: PredictedTransfer
    outcome: Outcome
    spare_s: SpareSeconds | None = None


class OutcomeDisplay(Contract):
    """Names shown in the history list, taken from the search the transfer came from."""

    model_config = ConfigDict(alias_generator=to_camel, serialize_by_alias=True)

    station: Text
    from_platform: Text
    to_platform: Text
    inbound: Text
    onward: Text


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
    app_version: Text
    records: Annotated[list[OutcomeRecord], Field(max_length=MAX_IMPORT_RECORDS)]


class ImportResult(Contract):
    """``POST /api/outcomes/import``: records whose id was new, and those already stored."""

    added: int
    skipped: int
