"""Hand-written corrections to OSM for one complex: ``data/stations/overrides/<file>.yaml``.

The file name is the complex id with ':' replaced by '_' (as the artefact). It is loaded with
``sprinter_contracts.yamlio`` (no YAML 1.1 surprises) and validated strictly: an unknown key is
an error, not a silent no-op. Format, with every section optional::

    complex_id: "stoparea:17894"         # must match the file
    on_platform_default_m: 20            # measured door -> access point walk, if you have one
    notes: ["why these overrides exist"]
    platforms:                           # fix the GTFS <-> OSM platform mapping
      - gtfs: "14"                       # platform code, or GTFS platform_id (metro, tram)
        osm: [way/123, relation/45]      # replaces the automatic match
      - gtfs: "4271684"
        unmapped: true                   # no usable OSM platform; the engine uses its heuristic
    exclude: [way/1, node/2]             # wrongly tagged elements to ignore
    ways:                                # corrections to one OSM way
      - osm: way/123
        rise_m: 4.8                      # measured rise of stairs / escalator (magnitude)
        incline: up                      # up | down, relative to the way's node order
        conveying: forward               # forward | backward | reversible | no (escalators)
        length_m: 22                     # measured walking length (replaces the geometry)
        safety_flags: [crowded]          # crowded | narrow_platform | level_crossing | tram_tracks
    links:                               # connections OSM is missing
      - from: node/1
        to: node/2
        kind: walk                       # walk | platform | stairs | escalator | lift | crossing
        length_m: 12                     # default: straight-line distance
        rise_m: 4.5                      # signed, + is up going from -> to
        one_way: false                   # true for an escalator running from -> to
        label: "stairs to the metro hall"
        safety_flags: []

A path that uses an override way or link gets ``geometry: osm+manual``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from sprinter_contracts.station import SafetyFlag, SegmentKind
from sprinter_contracts.yamlio import load_yaml_file

from .model import parse_element_key

ElementRef = Annotated[str, Field(pattern=r"^(node|way|relation)/-?[0-9]+$")]
NodeRef = Annotated[str, Field(pattern=r"^node/-?[0-9]+$")]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)


class PlatformOverride(_Strict):
    gtfs: Annotated[str, Field(min_length=1)]
    osm: list[ElementRef] = Field(default_factory=list)
    unmapped: bool = False

    @model_validator(mode="after")
    def _one_of(self) -> Self:
        if bool(self.osm) == self.unmapped:
            raise ValueError(f"platform {self.gtfs!r}: give either `osm` or `unmapped: true`")
        return self


class WayOverride(_Strict):
    osm: Annotated[str, Field(pattern=r"^way/-?[0-9]+$")]
    rise_m: Annotated[float, Field(ge=0, le=60)] | None = None
    incline: Literal["up", "down"] | None = None
    conveying: Literal["forward", "backward", "reversible", "no"] | None = None
    length_m: Annotated[float, Field(gt=0, le=1000)] | None = None
    safety_flags: list[SafetyFlag] = Field(default_factory=list)

    @property
    def way_id(self) -> int:
        return parse_element_key(self.osm)[1]


class LinkOverride(_Strict):
    from_: NodeRef = Field(alias="from")
    to: NodeRef
    kind: SegmentKind = SegmentKind.WALK
    length_m: Annotated[float, Field(ge=0, le=1000)] | None = None
    rise_m: Annotated[float, Field(ge=-60, le=60)] = 0.0
    one_way: bool = False
    label: str | None = None
    safety_flags: list[SafetyFlag] = Field(default_factory=list)

    @model_validator(mode="after")
    def _vertical(self) -> Self:
        if self.kind in (SegmentKind.STAIRS, SegmentKind.ESCALATOR) and self.rise_m == 0:
            raise ValueError(f"link {self.from_} -> {self.to}: {self.kind} needs a rise_m")
        return self

    @property
    def from_id(self) -> int:
        return parse_element_key(self.from_)[1]

    @property
    def to_id(self) -> int:
        return parse_element_key(self.to)[1]


class StationOverrides(_Strict):
    complex_id: Annotated[str, Field(min_length=1)]
    on_platform_default_m: Annotated[float, Field(ge=0, le=200)] | None = None
    notes: list[str] = Field(default_factory=list)
    platforms: list[PlatformOverride] = Field(default_factory=list)
    exclude: list[ElementRef] = Field(default_factory=list)
    ways: list[WayOverride] = Field(default_factory=list)
    links: list[LinkOverride] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique(self) -> Self:
        gtfs = [p.gtfs for p in self.platforms]
        ways = [w.osm for w in self.ways]
        for name, values in (("platforms.gtfs", gtfs), ("ways.osm", ways)):
            dupes = sorted({v for v in values if values.count(v) > 1})
            if dupes:
                raise ValueError(f"duplicate {name}: {dupes}")
        return self

    def way(self, way_id: int) -> WayOverride | None:
        for w in self.ways:
            if w.way_id == way_id:
                return w
        return None

    def excluded(self) -> set[tuple[str, int]]:
        return {parse_element_key(e) for e in self.exclude}


def empty_overrides(complex_id: str) -> StationOverrides:
    return StationOverrides(complex_id=complex_id)


def load_overrides(path: Path, complex_id: str) -> StationOverrides:
    """Overrides for ``complex_id`` from ``path``; empty when the file does not exist."""
    if not path.exists():
        return empty_overrides(complex_id)
    raw = load_yaml_file(path)
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: expected a mapping at the top level")
    ov = StationOverrides.model_validate(raw)
    if ov.complex_id != complex_id:
        raise ValueError(f"{path}: complex_id {ov.complex_id!r} does not match {complex_id!r}")
    return ov
