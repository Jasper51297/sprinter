"""Timetable snapshot contract: a manifest plus one Arrow IPC file per table.

The snapshot is the timetable the routing engine searches. It is written by the Python builder
(``sprinter_data``) and read by ``sprinter_data.snapshot.arrow_io``, which loads it for the API's
engine, the feed worker and the verification harness. Every trip is expanded per service date
into a *trip instance* with absolute UTC times, so the engine needs no calendar or timezone
logic.

Column conventions (see docs/snapshot-format.md):
- ``*_idx`` columns are 0-based row indices into another table of the same snapshot.
- Integer columns are never null: ``-1`` means "none / unknown" where documented.
- Only ``utf8`` columns may be nullable.
- Times are ``uint32`` epoch seconds (UTC), valid until 2106.
"""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from .common import FORMAT_VERSION, Contract, Epoch, NonEmpty, ServiceDate, Sha256
from .modes import ModeConfig

ArrowType = Literal["utf8", "int32", "uint32", "uint8", "float64"]


class ArrowColumn(Contract):
    name: NonEmpty
    type: ArrowType
    nullable: bool = False
    description: NonEmpty

    @model_validator(mode="after")
    def _only_strings_nullable(self) -> Self:
        if self.nullable and self.type != "utf8":
            raise ValueError(f"{self.name}: only utf8 columns may be nullable (use -1 instead)")
        return self


class ArrowTableSpec(Contract):
    name: NonEmpty
    description: NonEmpty
    sort_key: list[str]
    columns: Annotated[list[ArrowColumn], Field(min_length=1)]

    @model_validator(mode="after")
    def _sort_key_is_columns(self) -> Self:
        names = [c.name for c in self.columns]
        if len(set(names)) != len(names):
            raise ValueError(f"{self.name}: duplicate column names")
        missing = [k for k in self.sort_key if k not in names]
        if missing:
            raise ValueError(f"{self.name}: sort_key columns {missing} not in table")
        return self


def _c(name: str, type_: ArrowType, description: str, nullable: bool = False) -> ArrowColumn:
    return ArrowColumn(name=name, type=type_, nullable=nullable, description=description)


SNAPSHOT_TABLES: tuple[ArrowTableSpec, ...] = (
    ArrowTableSpec(
        name="complexes",
        description="Station complexes: platforms you can walk between inside one station area.",
        sort_key=["complex_id"],
        columns=[
            _c("complex_id", "utf8", "Stable id, e.g. the GTFS stop area id."),
            _c("name", "utf8", "Display name."),
            _c("lat", "float64", "WGS84 latitude of the complex."),
            _c("lon", "float64", "WGS84 longitude of the complex."),
            _c("iff_code", "utf8", "NS/IFF station code (e.g. 'ut'), if any.", nullable=True),
            _c(
                "standard_change_s",
                "int32",
                "Official (IFF) standard change time in seconds; -1 = unknown.",
            ),
        ],
    ),
    ArrowTableSpec(
        name="complex_names",
        description="Other names of a complex: the names of the stop areas merged into it that "
        "differ from its own name. A snapshot written without this table has none.",
        sort_key=["complex_idx", "name"],
        columns=[
            _c("complex_idx", "int32", "Row index into complexes."),
            _c("name", "utf8", "Another name the complex is known by."),
        ],
    ),
    ArrowTableSpec(
        name="platforms",
        description="Boarding points: GTFS platform stops. '5', '5a', '5b' are separate rows.",
        sort_key=["platform_id"],
        columns=[
            _c("platform_id", "utf8", "GTFS stop_id of the platform stop."),
            _c("complex_idx", "int32", "Row index into complexes."),
            _c(
                "code",
                "utf8",
                "Platform code ('5a', tram 'A'); null for metro stops and most tram stops.",
                nullable=True,
            ),
            _c("mode", "utf8", "Mode of the services using this platform."),
            _c("lat", "float64", "WGS84 latitude."),
            _c("lon", "float64", "WGS84 longitude."),
        ],
    ),
    ArrowTableSpec(
        name="routes",
        description="GTFS routes of enabled modes.",
        sort_key=["route_id"],
        columns=[
            _c("route_id", "utf8", "GTFS route_id."),
            _c("agency_id", "utf8", "GTFS agency_id.", nullable=True),
            _c("short_name", "utf8", "Route short name ('IC', '52').", nullable=True),
            _c("long_name", "utf8", "Route long name.", nullable=True),
            _c("mode", "utf8", "Mode from ModeConfig."),
        ],
    ),
    ArrowTableSpec(
        name="trips",
        description="Trip instances: one row per (GTFS trip, service date).",
        sort_key=["trip_id"],
        columns=[
            _c("trip_id", "utf8", "Instance id: '<gtfs_trip_id>@<YYYYMMDD>'."),
            _c("gtfs_trip_id", "utf8", "GTFS trip_id."),
            _c("route_idx", "int32", "Row index into routes."),
            _c("service_date", "utf8", "Service date YYYYMMDD."),
            _c(
                "train_number",
                "utf8",
                "Train number (trip_short_name); null for non-rail trips.",
                nullable=True,
            ),
            _c("realtime_trip_id", "utf8", "GTFS-NL realtime_trip_id.", nullable=True),
            _c("headsign", "utf8", "Trip headsign.", nullable=True),
            _c(
                "product", "utf8", "Product name (trip_long_name, e.g. 'Intercity').", nullable=True
            ),
            _c("first_event", "int32", "Row index of this trip's first row in stop_events."),
            _c("event_count", "int32", "Number of consecutive stop_events rows for this trip."),
        ],
    ),
    ArrowTableSpec(
        name="stop_events",
        description="Stop times with absolute UTC times, grouped by trip, ordered by seq.",
        sort_key=["trip_idx", "seq"],
        columns=[
            _c("trip_idx", "int32", "Row index into trips."),
            _c("seq", "int32", "GTFS stop_sequence."),
            _c("platform_idx", "int32", "Row index into platforms."),
            _c("arrival", "uint32", "Arrival, epoch seconds UTC."),
            _c("departure", "uint32", "Departure, epoch seconds UTC."),
            _c("pickup", "uint8", "GTFS pickup_type (0 regular, 1 none, 2/3 arrange)."),
            _c("drop_off", "uint8", "GTFS drop_off_type (0 regular, 1 none, 2/3 arrange)."),
            _c(
                "timepoint",
                "uint8",
                "GTFS timepoint: 1 = the times are exact (also when the feed leaves it empty), "
                "0 = they are an estimate.",
            ),
        ],
    ),
    ArrowTableSpec(
        name="change_rules",
        description="Official change rules (GTFS transfers.txt, from NS IFF changes.dat).",
        sort_key=["from_platform_idx", "to_platform_idx", "from_trip_idx", "to_trip_idx"],
        columns=[
            _c("from_platform_idx", "int32", "Row index into platforms."),
            _c("to_platform_idx", "int32", "Row index into platforms."),
            _c("from_trip_idx", "int32", "Row index into trips; -1 = any trip."),
            _c("to_trip_idx", "int32", "Row index into trips; -1 = any trip."),
            _c(
                "transfer_type",
                "uint8",
                "GTFS transfer_type: 0 allowed, 1 timed, 2 min time, 3 no.",
            ),
            _c("min_transfer_time_s", "int32", "Minimum transfer time; -1 = none given."),
        ],
    ),
)


OPTIONAL_TABLES: frozenset[str] = frozenset({"complex_names"})
"""Tables a snapshot written before they existed lacks; the writer always writes them."""


class SnapshotFile(Contract):
    table: NonEmpty
    file: NonEmpty
    sha256: Sha256
    bytes: Annotated[int, Field(ge=0)]
    rows: Annotated[int, Field(ge=0)]


class SnapshotSource(Contract):
    name: NonEmpty
    sha256: Sha256
    feed_version: str | None = None


class SnapshotManifest(Contract):
    format_version: Literal[1] = FORMAT_VERSION
    snapshot_id: NonEmpty
    created_at: Epoch
    timezone: Literal["Europe/Amsterdam"] = "Europe/Amsterdam"
    service_dates: Annotated[list[ServiceDate], Field(min_length=1)]
    valid_from: Epoch
    valid_to: Epoch
    source: SnapshotSource
    modes: ModeConfig
    files: list[SnapshotFile]
    attribution: list[NonEmpty]

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.valid_to < self.valid_from:
            raise ValueError("valid_to is before valid_from")
        expected = {t.name for t in SNAPSHOT_TABLES}
        present = [f.table for f in self.files]
        if len(set(present)) != len(present) or not (
            expected - OPTIONAL_TABLES <= set(present) <= expected
        ):
            raise ValueError(
                f"files must cover exactly the tables {sorted(expected)} "
                f"({', '.join(sorted(OPTIONAL_TABLES))} may be absent)"
            )
        return self
