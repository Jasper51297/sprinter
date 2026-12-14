"""Other names of stations (``config/station-aliases.yaml``): nicknames, short forms and former
names, which the station picker matches as well as a station's own name and code.

The file is hand-written YAML, read with ``sprinter_contracts.yamlio`` (CLAUDE.md rule 12).
Its keys are NS station codes in lower case, as the timetable has them (``StationOption.code``);
each holds the station's other names. The API adds them to the station options of the timetable
in service; a code that timetable does not have is ignored.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Final, Literal, Self

from pydantic import Field, StringConstraints, model_validator

from .common import FORMAT_VERSION, Contract, PlainText
from .yamlio import load_yaml_file

MAX_ALIASES: Final = 10
"""Other names per station."""

StationCodeKey = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]{1,12}$")]
AliasName = Annotated[PlainText, StringConstraints(min_length=1, max_length=60)]


class StationAliases(Contract):
    """``config/station-aliases.yaml``."""

    format_version: Literal[1] = FORMAT_VERSION
    aliases: dict[
        StationCodeKey, Annotated[list[AliasName], Field(min_length=1, max_length=MAX_ALIASES)]
    ] = Field(description="Other names per NS station code (lower case).")

    @model_validator(mode="after")
    def _distinct(self) -> Self:
        for code, names in self.aliases.items():
            folded = [n.casefold() for n in names]
            if len(set(folded)) != len(folded):
                raise ValueError(f"station {code}: a name appears twice")
        return self


def load_station_aliases(path: Path) -> StationAliases:
    return StationAliases.model_validate(load_yaml_file(path))
