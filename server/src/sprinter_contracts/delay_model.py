"""Delay model contract: empirical arrival-delay histograms for the risk model.

Fitted monthly in Python from the Rijden de Treinen archive (CC BY 4.0); evaluated by the risk
model of the routing engine on the server (and of the TypeScript engine in the parity check).
Entries are pooled hierarchically: series+station+bucket -> station+bucket -> station -> global.
"""

from __future__ import annotations

from enum import StrEnum
from itertools import pairwise
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from .common import FORMAT_VERSION, Contract, Epoch, NonEmpty


class DelayLevel(StrEnum):
    SERIES_STATION_BUCKET = "series_station_bucket"
    STATION_BUCKET = "station_bucket"
    STATION = "station"
    GLOBAL = "global"


_REQUIRED_KEYS: dict[DelayLevel, tuple[str, ...]] = {
    DelayLevel.SERIES_STATION_BUCKET: ("series", "station", "bucket"),
    DelayLevel.STATION_BUCKET: ("station", "bucket"),
    DelayLevel.STATION: ("station",),
    DelayLevel.GLOBAL: (),
}


class DelayEntry(Contract):
    level: DelayLevel
    series: str | None = None
    station: str | None = Field(default=None, description="IFF station code.")
    bucket: str | None = Field(default=None, description="Time bucket, e.g. 'weekday-peak'.")
    n: Annotated[int, Field(ge=0)]
    arrival_delay_counts: list[Annotated[int, Field(ge=0)]]
    p_platform_change: Annotated[float, Field(ge=0, le=1)] | None = None

    @model_validator(mode="after")
    def _keys_match_level(self) -> Self:
        required = _REQUIRED_KEYS[self.level]
        for key in ("series", "station", "bucket"):
            present = getattr(self, key) is not None
            if present != (key in required):
                raise ValueError(f"level {self.level} requires exactly keys {required}")
        if sum(self.arrival_delay_counts) != self.n:
            raise ValueError("arrival_delay_counts must sum to n")
        return self


class DelayModel(Contract):
    format_version: Literal[1] = FORMAT_VERSION
    built_at: Epoch
    source: NonEmpty
    months: list[Annotated[str, Field(pattern=r"^\d{4}-\d{2}$")]]
    bin_edges_s: Annotated[
        list[int],
        Field(
            min_length=2,
            description="k+1 strictly increasing edges -> k bins. Values outside are clipped "
            "into the first/last bin.",
        ),
    ]
    entries: list[DelayEntry]

    @model_validator(mode="after")
    def _bins(self) -> Self:
        edges = self.bin_edges_s
        if any(b <= a for a, b in pairwise(edges)):
            raise ValueError("bin_edges_s must be strictly increasing")
        k = len(edges) - 1
        for e in self.entries:
            if len(e.arrival_delay_counts) != k:
                raise ValueError(f"every entry needs {k} counts (one per bin)")
        return self
