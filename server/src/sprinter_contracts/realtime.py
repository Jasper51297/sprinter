"""Realtime contracts: the overlay applied to a snapshot, and live state of single trains."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from .common import FORMAT_VERSION, Contract, Epoch, NonEmpty, ServiceDate

DelaySeconds = Annotated[int, Field(ge=-3600, le=86400)]


class StopUpdate(Contract):
    seq: Annotated[int, Field(ge=0)]
    arrival_delay_s: DelaySeconds | None = None
    departure_delay_s: DelaySeconds | None = None
    actual_platform_code: str | None = Field(
        default=None, description="Currently assigned platform when it differs from planned."
    )
    skipped: bool = False


class TripUpdate(Contract):
    trip_id: NonEmpty = Field(description="Snapshot trip instance id ('<gtfs_trip_id>@<date>').")
    cancelled: bool = False
    stops: list[StopUpdate] = Field(default_factory=list)


class FeedSource(Contract):
    name: NonEmpty
    feed_timestamp: Epoch | None = None
    fetched_at: Epoch


class RealtimeOverlay(Contract):
    format_version: Literal[1] = FORMAT_VERSION
    as_of: Epoch
    snapshot_id: NonEmpty
    sources: list[FeedSource]
    trips: list[TripUpdate]


class LiveRequest(Contract):
    """POST body for /api/live (a POST so journeys never appear in proxy access logs)."""

    service_date: ServiceDate
    train_numbers: Annotated[
        list[Annotated[str, Field(pattern=r"^\d{1,6}$")]], Field(min_length=1, max_length=2)
    ]


class LiveStop(Contract):
    station_code: NonEmpty
    planned_arrival: Epoch | None = None
    actual_arrival: Epoch | None = None
    planned_departure: Epoch | None = None
    actual_departure: Epoch | None = None
    planned_platform: str | None = None
    actual_platform: str | None = None
    cancelled: bool = False


class LiveTrainState(Contract):
    train_number: NonEmpty
    service_date: ServiceDate
    fetched_at: Epoch
    source: Literal["ns", "ovapi"]
    stops: list[LiveStop]


class LiveResponse(Contract):
    trains: list[LiveTrainState]
