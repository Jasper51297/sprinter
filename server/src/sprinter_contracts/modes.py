"""Mode configuration: which GTFS route types map to which mode, and per-mode defaults.

``config/modes.yaml`` lists every mode; the snapshot builder keeps the routes whose GTFS
route type belongs to an enabled mode. The values are copied into every snapshot manifest, so
the engine always uses the configuration the snapshot was built with.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from .common import FORMAT_VERSION, Contract, Mode, NonEmpty
from .yamlio import load_yaml_file

Seconds = Annotated[int, Field(ge=0, le=3600)]


class ModeSettings(Contract):
    mode: Mode
    enabled: bool
    gtfs_route_types: Annotated[list[int], Field(min_length=1)]
    conservative_change_s: Seconds = Field(
        description="Pass-1 change time within this mode when no official per-station time "
        "(IFF) is known."
    )
    door_close_lead_s: Seconds = Field(
        description="Seconds before the published departure from which boarding is not allowed "
        "(NS: the whistle). A profile cannot change the value; the profile's "
        "respectDoorCloseLead setting decides whether the personal transfer model counts it "
        "(decision M11)."
    )
    door_close_lead_verified: bool = Field(
        description="True only when the value comes from the operator's own documentation."
    )
    source_note: NonEmpty


class ModeConfig(Contract):
    format_version: Literal[1] = FORMAT_VERSION
    modes: Annotated[list[ModeSettings], Field(min_length=1)]
    cross_mode_change_s: Seconds = Field(
        description="Pass-1 change time between different modes (e.g. rail <-> metro)."
    )

    @model_validator(mode="after")
    def _unique(self) -> Self:
        modes = [m.mode for m in self.modes]
        if len(set(modes)) != len(modes):
            raise ValueError("each mode may appear only once")
        types = [t for m in self.modes if m.enabled for t in m.gtfs_route_types]
        if len(set(types)) != len(types):
            raise ValueError("a GTFS route_type may belong to only one enabled mode")
        return self

    def enabled_route_types(self) -> dict[int, Mode]:
        return {t: m.mode for m in self.modes if m.enabled for t in m.gtfs_route_types}


def load_mode_config(path: Path) -> ModeConfig:
    return ModeConfig.model_validate(load_yaml_file(path))
