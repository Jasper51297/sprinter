"""Shared building blocks for all boundary contracts."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Final

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

FORMAT_VERSION: Final = 1


class Contract(BaseModel):
    """Base for every boundary model: unknown fields are errors, instances are immutable."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        populate_by_name=True,
        # Python always writes defaulted fields, so readers may rely on them being present.
        json_schema_serialization_defaults_required=True,
    )


Epoch = Annotated[
    int,
    Field(
        ge=0,
        le=2**32 - 1,
        description="UTC seconds since 1970-01-01. Never a naive local time.",
    ),
]
ServiceDate = Annotated[
    str,
    StringConstraints(pattern=r"^\d{8}$"),
    Field(description="GTFS service date YYYYMMDD (Europe/Amsterdam)."),
]
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9._-]{1,80}$")]
NonEmpty = Annotated[str, StringConstraints(min_length=1)]
PlatformCode = Annotated[
    str,
    StringConstraints(min_length=1, max_length=16),
    Field(description="Platform code as a string ('5a', '1-2'). Never a number."),
]


class Mode(StrEnum):
    """Transport modes. v1 enables rail and metro; the others are configuration rows."""

    RAIL = "rail"
    METRO = "metro"
    TRAM = "tram"
    BUS = "bus"
    FERRY = "ferry"


class ProfileId(StrEnum):
    """The four mobility profiles. Their parameter values live with the engine and are editable."""

    RELAXED = "relaxed"
    BRISK = "brisk"
    RUNNING = "running"
    SPRINT = "sprint"


class Outcome(StrEnum):
    """How an attempted tight transfer went, as logged by the traveller."""

    ROOM = "room"
    JUST = "just"
    MISSED = "missed"
