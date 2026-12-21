"""Shared building blocks for all boundary contracts."""

from __future__ import annotations

import unicodedata
from enum import StrEnum
from typing import Annotated, Final, Literal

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


TimeBucket = Literal["weekday-peak", "weekday-offpeak", "weekend"]
"""The engine's time-of-day bucket: weekday 06:30–09:00 and 16:00–18:30 (Europe/Amsterdam) are
peak, the rest of the weekday off-peak, Saturday and Sunday weekend."""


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


def at_most_one_per_mode(value: object) -> object:
    """Refuse a list of modes longer than the number of modes before its entries are read, so a
    long list gives one validation error (decision D34: each mode at most once)."""
    if isinstance(value, list) and len(value) > len(Mode):
        raise ValueError("each mode at most once")
    return value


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


_NOT_PLAIN = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})
"""Unicode categories refused in a short text: control and format characters (bidirectional
overrides and zero-width characters, the zero-width joiner among them), surrogates, private use,
unassigned code points (noncharacters among them), line and paragraph separators."""
_INVISIBLE = frozenset("\u115f\u1160\u2800\u3164\uffa0")
"""Letters and symbols that show nothing: the Hangul fillers and the blank Braille pattern."""
MAX_MARKS = 2
"""Combining marks after one base character (more stack into unreadable text)."""


def plain_text(value: str) -> str:
    """A one-line text as people type it: not blank, no surrounding spaces, no control, format,
    private-use or unassigned characters, no invisible fillers, and at most ``MAX_MARKS``
    combining marks in a row. Lengths count code points."""
    if value != value.strip() or not value:
        raise ValueError("no leading or trailing spaces, and not blank")
    marks = 0
    for ch in value:
        category = unicodedata.category(ch)
        if category in _NOT_PLAIN or ch in _INVISIBLE:
            raise ValueError("no control, format, private-use, unassigned or invisible characters")
        marks = marks + 1 if category.startswith("M") else 0
        if marks > MAX_MARKS:
            raise ValueError(f"at most {MAX_MARKS} combining marks on one character")
    return value


PlainText = Annotated[str, AfterValidator(plain_text)]
"""See ``plain_text``; give the length with ``StringConstraints`` next to it."""
