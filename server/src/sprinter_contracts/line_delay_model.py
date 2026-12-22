"""Line delay model contract: arrival-delay histograms per metro, tram and bus line (decision R5).

Fitted in Python from this server's own realtime archive (OVapi GTFS-RT, every operator's trips;
``sprinter_data.delays.line_fit``) and evaluated by the risk model of the routing engine. The
model is per server and never published: it is derived from realtime data that reaches OVapi
from NDOV.

The file (``<data>/models/line-delay-model.arrow``) is one Arrow IPC file, uncompressed: the
table ``line_delay_table(k)`` with one row per entry (``k`` bins), sorted by the entry's key,
and ``LineDelayModel`` (the header) as JSON in the schema metadata under
``LINE_DELAY_METADATA_KEY``. A national model holds hundreds of thousands of entries, so the
API reads them as columns, never as one Python object per entry.

An entry's key is its level, mode, line, stop and time bucket:

- ``line_stop_bucket``: line, stop and bucket;
- ``line_stop``: line and stop (``bucket`` null);
- ``line_bucket``: line and bucket (``stop`` null);
- ``line``: the line alone (``stop`` and ``bucket`` null).

``line`` is the operator and line of the trip's GTFS-NL ``realtime_trip_id``, its first two
``:``-separated parts (``GVB:6:35032`` → ``GVB:6``, U-OV ``CXX:U020:1`` → ``CXX:U020``);
``stop`` is the GTFS ``stop_id`` of the stop the trip arrives at. Neither may contain ``|``.
Every entry has at least ``min_samples`` arrivals, its counts (one per bin) sum to ``n``, and
there is no entry across lines or modes: a line without its own entry has no delay history.
"""

from __future__ import annotations

from enum import StrEnum
from itertools import pairwise
from typing import Annotated, Final, Literal, Self

from pydantic import Field, model_validator

from .common import FORMAT_VERSION, Contract, Epoch, NonEmpty, ServiceDate
from .snapshot import ArrowColumn, ArrowTableSpec, ArrowType

LINE_DELAY_METADATA_KEY: Final = "sprinter.line_delay_model"
LINE_DELAY_FILE: Final = "line-delay-model.arrow"
"""The file's name in ``<data>/models``."""
MAX_BINS: Final = 64
LINE_BIN_EDGES_S: Final[tuple[int, ...]] = (
    -300, -180, -120, -90, -60, -30, 0, 30, 60, 90, 120, 150, 180, 240, 300, 420, 600, 900, 1800,
    7200,
)  # fmt: skip
"""The bins of every line delay model: 19 bins, 30 s wide from −120 to 180 s, wider before and
after. Delays outside are clipped into the first or last bin, so a delay of 30 minutes or more
counts as 30 minutes to 2 hours. The API reads only models with exactly these edges."""

LineMode = Literal["metro", "tram", "bus"]
LINE_MODES: Final[tuple[LineMode, ...]] = ("metro", "tram", "bus")
"""The modes the line delay model covers. Rail has the Rijden de Treinen model (decision R1)."""


class LineDelayLevel(StrEnum):
    LINE_STOP_BUCKET = "line_stop_bucket"
    LINE_STOP = "line_stop"
    LINE_BUCKET = "line_bucket"
    LINE = "line"


LEVEL_HAS_STOP: Final[dict[LineDelayLevel, bool]] = {
    LineDelayLevel.LINE_STOP_BUCKET: True,
    LineDelayLevel.LINE_STOP: True,
    LineDelayLevel.LINE_BUCKET: False,
    LineDelayLevel.LINE: False,
}
LEVEL_HAS_BUCKET: Final[dict[LineDelayLevel, bool]] = {
    LineDelayLevel.LINE_STOP_BUCKET: True,
    LineDelayLevel.LINE_STOP: False,
    LineDelayLevel.LINE_BUCKET: True,
    LineDelayLevel.LINE: False,
}


class LineDelayModel(Contract):
    """The header of the line delay model file: what the entries were fitted from and how."""

    format_version: Literal[1] = FORMAT_VERSION
    built_at: Epoch
    source: NonEmpty
    first_service_date: ServiceDate | None = Field(
        description="The first service date of the archive the fit read; null when it read none."
    )
    last_service_date: ServiceDate | None = Field(
        description="The last service date of the archive the fit read; null when it read none."
    )
    days: Annotated[int, Field(ge=0, description="Service days the fit read.")]
    min_days: Annotated[
        int,
        Field(
            ge=1,
            description="A line has entries only when its arrivals span at least this many "
            "service days (first to last, both counted).",
        ),
    ]
    min_samples: Annotated[
        int, Field(ge=1, description="Every entry holds at least this many arrivals.")
    ]
    bin_edges_s: Annotated[
        list[int],
        Field(
            min_length=2,
            max_length=MAX_BINS + 1,
            description="k+1 strictly increasing edges in seconds -> k bins. Delays outside are "
            "clipped into the first/last bin.",
        ),
    ]
    entries: Annotated[int, Field(ge=0, description="Rows in the table.")]

    @model_validator(mode="after")
    def _check(self) -> Self:
        if any(b <= a for a, b in pairwise(self.bin_edges_s)):
            raise ValueError("bin_edges_s must be strictly increasing")
        first, last = self.first_service_date, self.last_service_date
        if (first is None) != (last is None) or (first is None) != (self.days == 0):
            raise ValueError("first and last service date are set exactly when days > 0")
        if first is not None and last is not None and first > last:
            raise ValueError("first_service_date must not be after last_service_date")
        return self


def _c(name: str, type_: ArrowType, description: str, nullable: bool = False) -> ArrowColumn:
    return ArrowColumn(name=name, type=type_, nullable=nullable, description=description)


def bin_column(i: int) -> str:
    """The name of bin ``i``'s count column."""
    return f"b{i}"


def line_delay_table(bins: int) -> ArrowTableSpec:
    """The table of a model with ``bins`` bins (``len(bin_edges_s) - 1``)."""
    if not 1 <= bins <= MAX_BINS:
        raise ValueError(f"a line delay model has 1 to {MAX_BINS} bins")
    return ArrowTableSpec(
        name="line_delays",
        description="One row per entry, sorted by 'level|mode|line|stop|bucket' (null as empty), "
        "each key once.",
        sort_key=["level", "mode", "line", "stop", "bucket"],
        columns=[
            _c("level", "utf8", "line_stop_bucket, line_stop, line_bucket or line."),
            _c("mode", "utf8", "metro, tram or bus."),
            _c("line", "utf8", "Operator and line ('GVB:6'), from realtime_trip_id."),
            _c("stop", "utf8", "GTFS stop_id; null for line_bucket and line.", nullable=True),
            _c(
                "bucket",
                "utf8",
                "weekday-peak, weekday-offpeak or weekend; null for line_stop and line.",
                nullable=True,
            ),
            _c("n", "int32", "Arrivals in the entry: the sum of the bin counts."),
            *(_c(bin_column(i), "int32", f"Arrivals in bin {i}.") for i in range(bins)),
        ],
    )
