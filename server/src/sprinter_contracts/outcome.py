"""Outcome export contract: the phone's transfer log, exported only when the user asks.

Outcome records and calibration stay on the device. This format exists so the user can back up
their own data or analyse it in Python; nothing uploads it automatically.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from .common import FORMAT_VERSION, Contract, Epoch, NonEmpty, Outcome, ProfileId, ServiceDate


class TransferRef(Contract):
    complex_id: NonEmpty
    from_platform_id: NonEmpty
    to_platform_id: NonEmpty
    inbound_trip_id: NonEmpty
    onward_trip_id: NonEmpty
    service_date: ServiceDate


class PredictedTransfer(Contract):
    needed_s: Annotated[float, Field(ge=0)]
    available_s: float
    breakdown: dict[str, float] = Field(
        description=(
            "alight, on_platform, horizontal, vertical, gates, door_lead, reserve, calibration."
        )
    )


class OutcomeRecord(Contract):
    id: NonEmpty
    at: Epoch
    transfer: TransferRef
    profile_id: ProfileId
    predicted: PredictedTransfer
    outcome: Outcome
    spare_s: Annotated[int, Field(ge=-600, le=600)] | None = None


class OutcomeExport(Contract):
    format_version: Literal[1] = FORMAT_VERSION
    exported_at: Epoch
    app_version: NonEmpty
    records: list[OutcomeRecord]
