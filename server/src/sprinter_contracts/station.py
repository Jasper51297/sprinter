"""Station artefact contract: per-complex walking paths between platforms.

Built offline from OpenStreetMap (or a documented heuristic) by ``sprinter_data``. Paths are
stored as *profile-independent features* (metres, rises, escalators, lifts). The engine turns
them into seconds for a given mobility profile, so editing a profile never needs a rebuild.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from .common import FORMAT_VERSION, Contract, Mode, NonEmpty, Sha256

Metres = Annotated[float, Field(ge=0, le=5000)]


class SafetyFlag(StrEnum):
    """Places where running is unsafe or discouraged. Shown prominently; pace is not changed."""

    CROWDED = "crowded"
    NARROW_PLATFORM = "narrow_platform"
    LEVEL_CROSSING = "level_crossing"


class GeometrySource(StrEnum):
    OSM = "osm"
    OSM_MANUAL = "osm+manual"
    HEURISTIC = "heuristic"


class SegmentKind(StrEnum):
    PLATFORM = "platform"
    WALK = "walk"
    STAIRS = "stairs"
    ESCALATOR = "escalator"
    LIFT = "lift"
    CROSSING = "crossing"


class PathSegment(Contract):
    kind: SegmentKind
    length_m: Metres
    rise_m: Annotated[float, Field(ge=-100, le=100, description="Signed: + is up.")]
    label: str | None = None
    safety_flags: list[SafetyFlag] = Field(default_factory=list)


class Escalator(Contract):
    length_m: Annotated[float, Field(gt=0, le=200)]
    rise_m: Annotated[float, Field(gt=0, le=60)]
    direction: Literal["up", "down"]


class PathFeatures(Contract):
    """One candidate path from an access point of platform A to one of platform B."""

    horizontal_m: Metres
    stairs_up_rise_m: Annotated[float, Field(ge=0, le=100)]
    stairs_down_rise_m: Annotated[float, Field(ge=0, le=100)]
    escalators: list[Escalator] = Field(default_factory=list)
    lifts: Annotated[int, Field(ge=0, le=5)] = 0
    safety_flags: list[SafetyFlag] = Field(default_factory=list)
    geometry: GeometrySource
    segments: list[PathSegment] = Field(default_factory=list)


class AccessPoint(Contract):
    id: NonEmpty
    position_m: Annotated[float, Field(ge=0, description="Distance along the platform.")]
    lat: float
    lon: float
    level: str | None = None


class StationPlatform(Contract):
    platform_id: NonEmpty
    code: str | None
    mode: Mode
    length_m: Annotated[float, Field(gt=0)] | None = None
    access_points: list[AccessPoint] = Field(default_factory=list)


class PlatformPair(Contract):
    from_platform_id: NonEmpty
    to_platform_id: NonEmpty
    paths: Annotated[list[PathFeatures], Field(min_length=1)]


class Coverage(StrEnum):
    OSM_ROUTED = "osm-routed"
    OSM_PARTIAL = "osm-partial"
    HEURISTIC = "heuristic"


class StationArtefact(Contract):
    format_version: Literal[1] = FORMAT_VERSION
    complex_id: NonEmpty
    name: NonEmpty
    coverage: Coverage
    osm_timestamp: str | None = None
    source_sha256: Sha256 | None = None
    builder_version: NonEmpty
    on_platform_default_m: Metres = Field(
        description="v1 'best door' assumption: walking distance on the platform between the "
        "train door and the nearest access point."
    )
    platforms: list[StationPlatform]
    pairs: list[PlatformPair]
    unmapped_platforms: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _pairs_reference_platforms(self) -> Self:
        known = {p.platform_id for p in self.platforms}
        seen: set[tuple[str, str]] = set()
        for pair in self.pairs:
            key = (pair.from_platform_id, pair.to_platform_id)
            if key in seen:
                raise ValueError(f"duplicate pair {key}")
            seen.add(key)
            unknown = {pair.from_platform_id, pair.to_platform_id} - known
            if unknown:
                raise ValueError(f"pair {key} references unknown platforms {sorted(unknown)}")
        return self
