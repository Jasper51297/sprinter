"""Shared building blocks for all boundary contracts."""

from __future__ import annotations

import unicodedata
from enum import StrEnum
from typing import Annotated, Final

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints
from pydantic.alias_generators import to_camel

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


class ApiContract(Contract):
    """A contract whose JSON keys are camelCase (the engine's and the app's naming)."""

    model_config = ConfigDict(alias_generator=to_camel, serialize_by_alias=True)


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
    """Transport modes. config/modes.yaml decides which of them are enabled."""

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


_NOT_PLAIN = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})
"""Unicode categories refused in a short text: control and format characters (bidirectional
overrides and zero-width characters among them), surrogates, line and paragraph separators."""


def plain_text(value: str) -> str:
    """A one-line text as people type it: not blank, no surrounding spaces, and no control or
    format characters."""
    if value != value.strip() or not value:
        raise ValueError("no leading or trailing spaces, and not blank")
    if any(unicodedata.category(ch) in _NOT_PLAIN for ch in value):
        raise ValueError("no control or format characters")
    return value


PlainText = Annotated[str, AfterValidator(plain_text)]
"""See ``plain_text``; give the length with ``StringConstraints`` next to it."""
