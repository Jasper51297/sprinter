"""In-memory OSM data for one station clip (a few thousand objects), read with pyosmium.

Works for any format libosmium reads: the clipped ``.osm.pbf`` files and the ``.osm`` XML that
tests write by hand.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import osmium

Tags = Mapping[str, str]


@dataclass(frozen=True)
class Node:
    id: int
    lat: float
    lon: float
    tags: Tags = field(default_factory=dict)


@dataclass(frozen=True)
class Way:
    id: int
    nodes: tuple[int, ...]
    tags: Tags = field(default_factory=dict)

    @property
    def closed(self) -> bool:
        return len(self.nodes) >= 4 and self.nodes[0] == self.nodes[-1]


@dataclass(frozen=True)
class Member:
    type: str  # 'n' | 'w' | 'r'
    ref: int
    role: str


@dataclass(frozen=True)
class Relation:
    id: int
    members: tuple[Member, ...]
    tags: Tags = field(default_factory=dict)


@dataclass
class OsmData:
    nodes: dict[int, Node] = field(default_factory=dict)
    ways: dict[int, Way] = field(default_factory=dict)
    relations: dict[int, Relation] = field(default_factory=dict)

    def way_complete(self, way: Way) -> bool:
        return all(n in self.nodes for n in way.nodes)


def element_key(kind: str, osm_id: int) -> str:
    """'way/123' style reference, as used in overrides and artefact ids."""
    return f"{kind}/{osm_id}"


def parse_element_key(key: str) -> tuple[str, int]:
    kind, _, num = key.partition("/")
    if kind not in {"node", "way", "relation"} or not num.lstrip("-").isdigit():
        raise ValueError(f"not an OSM element reference: {key!r} (want node/1, way/2, relation/3)")
    return kind, int(num)


def _tags(obj: osmium.osm.Node | osmium.osm.Way | osmium.osm.Relation) -> dict[str, str]:
    return {t.k: t.v for t in obj.tags}


def load_osm(path: Path) -> OsmData:
    """Read every node, way and relation of a (small) OSM file into memory."""
    data = OsmData()
    for obj in osmium.FileProcessor(str(path)):
        if isinstance(obj, osmium.osm.Node):
            loc = obj.location
            if loc.valid():
                data.nodes[obj.id] = Node(obj.id, loc.lat, loc.lon, _tags(obj))
        elif isinstance(obj, osmium.osm.Way):
            data.ways[obj.id] = Way(obj.id, tuple(n.ref for n in obj.nodes), _tags(obj))
        elif isinstance(obj, osmium.osm.Relation):
            members = tuple(Member(m.type, m.ref, m.role) for m in obj.members)
            data.relations[obj.id] = Relation(obj.id, members, _tags(obj))
    return data
