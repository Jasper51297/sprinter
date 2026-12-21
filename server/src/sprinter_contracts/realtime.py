"""Realtime contracts: the overlay applied to a snapshot, and live state of single trains.

The overlay has two forms with the same content:

- **The file** the worker writes and the API reads, ``<runtime>/overlay.arrow``: one Arrow IPC
  file holding the table ``OVERLAY_TABLE`` (one row per stop update), with ``OverlayHeader`` as
  JSON in the schema's metadata under ``OVERLAY_METADATA_KEY``. Read as columns, it costs a few
  bytes per stop update and no Python object per row.
- **Objects**, ``RealtimeOverlay`` (header fields plus ``TripUpdate`` and ``StopUpdate``): what
  the worker assembles from the feeds, and what tests and tools write.

``sprinter_data.realtime.overlay_file`` converts the objects into the file and reads the file
back as the engine's columns (``sprinter_engine.realtime.overlay.OverlayColumns``).
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from .common import FORMAT_VERSION, Contract, Epoch, NonEmpty, ServiceDate
from .snapshot import ArrowColumn, ArrowTableSpec

MIN_DELAY_S = -3600
MAX_DELAY_S = 86400
DelaySeconds = Annotated[int, Field(ge=MIN_DELAY_S, le=MAX_DELAY_S)]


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
    """The overlay as objects. Its file form (``OVERLAY_TABLE``) holds each trip at most once
    and each ``seq`` at most once per trip."""

    format_version: Literal[1] = FORMAT_VERSION
    as_of: Epoch
    snapshot_id: NonEmpty
    sources: list[FeedSource]
    trips: list[TripUpdate]


class OverlayHeader(Contract):
    """What the overlay file holds besides its rows: JSON in the Arrow schema's metadata under
    ``OVERLAY_METADATA_KEY``."""

    format_version: Literal[1] = FORMAT_VERSION
    as_of: Epoch = Field(description="When the worker built the overlay (server clock).")
    snapshot_id: NonEmpty = Field(description="The snapshot whose trips the rows name.")
    sources: list[FeedSource]


OVERLAY_METADATA_KEY = "sprinter.overlay"
OVERLAY_FILE = "overlay.arrow"
"""The file's name in the runtime directory."""


def _c(
    name: str, type_: Literal["utf8", "int32", "uint8"], description: str, nullable: bool = False
) -> ArrowColumn:
    return ArrowColumn(name=name, type=type_, nullable=nullable, description=description)


OVERLAY_TABLE = ArrowTableSpec(
    name="overlay",
    description=(
        "One row per stop update. A trip update without stop updates (a cancelled trip) is one "
        "row with seq -1. The rows of one trip are consecutive; each trip appears once."
    ),
    sort_key=["trip_id", "seq"],
    columns=[
        _c("trip_id", "utf8", "Snapshot trip instance id ('<gtfs_trip_id>@<YYYYMMDD>')."),
        _c("cancelled", "uint8", "1 when the trip is cancelled (the same on all its rows)."),
        _c("seq", "int32", "GTFS stop_sequence of the updated stop; -1 = no stop update."),
        _c("arrival_delay_s", "int32", "Arrival delay, -3600 to 86400 s; 0 when not known."),
        _c("arrival_delay_known", "uint8", "1 when the row gives an arrival delay."),
        _c("departure_delay_s", "int32", "Departure delay, -3600 to 86400 s; 0 when not known."),
        _c("departure_delay_known", "uint8", "1 when the row gives a departure delay."),
        _c(
            "actual_platform_code",
            "utf8",
            "Currently assigned platform when it differs from planned; null otherwise.",
            nullable=True,
        ),
        _c("skipped", "uint8", "1 when the trip skips the stop."),
    ],
)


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
