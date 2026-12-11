"""Baseline recording contract: NS's own planner answers, stored for offline comparison."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from .common import FORMAT_VERSION, Contract, Epoch, NonEmpty


class BaselineItinerary(Contract):
    departure: Epoch
    arrival: Epoch
    train_numbers: list[NonEmpty]
    transfers: Annotated[int, Field(ge=0)]


class BaselineRecording(Contract):
    format_version: Literal[1] = FORMAT_VERSION
    source: Literal["ns-trips-v3"] = "ns-trips-v3"
    recorded_at: Epoch
    fixture: NonEmpty
    from_station: NonEmpty = Field(description="IFF station code.")
    to_station: NonEmpty = Field(description="IFF station code.")
    query_time: Epoch
    itineraries: list[BaselineItinerary]
