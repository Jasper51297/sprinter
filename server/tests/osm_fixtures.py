"""Synthetic OSM data for station-builder tests, written as .osm XML in tmp_path.

Coordinates are given in local metres around an origin, so tests read like a floor plan.
"""

from __future__ import annotations

import math
from pathlib import Path
from xml.sax.saxutils import quoteattr

import osmium

from sprinter_contracts.common import Mode
from sprinter_data.osm.targets import GtfsPlatform, TargetComplex

ORIGIN = (51.9244, 4.4690)
LAT_M = 110_540.0
LON_M = 111_320.0 * math.cos(math.radians(ORIGIN[0]))


def latlon(x: float, y: float) -> tuple[float, float]:
    return ORIGIN[0] + y / LAT_M, ORIGIN[1] + x / LON_M


class OsmXml:
    def __init__(self) -> None:
        self.nodes: list[tuple[int, float, float, dict[str, str]]] = []
        self.ways: list[tuple[int, list[int], dict[str, str]]] = []
        self.relations: list[tuple[int, list[tuple[str, int, str]], dict[str, str]]] = []
        self._next = 1

    def _id(self) -> int:
        self._next += 1
        return self._next - 1

    def node(self, x: float, y: float, tags: dict[str, str] | None = None) -> int:
        nid = self._id()
        lat, lon = latlon(x, y)
        self.nodes.append((nid, lat, lon, tags or {}))
        return nid

    def way(self, nodes: list[int], tags: dict[str, str] | None = None) -> int:
        wid = self._id()
        self.ways.append((wid, nodes, tags or {}))
        return wid

    def line(
        self, points: list[tuple[float, float]], tags: dict[str, str]
    ) -> tuple[int, list[int]]:
        ids = [self.node(x, y) for x, y in points]
        return self.way(ids, tags), ids

    def rect(
        self, x0: float, y0: float, x1: float, y1: float, tags: dict[str, str]
    ) -> tuple[int, list[int]]:
        ids = [self.node(x0, y0), self.node(x1, y0), self.node(x1, y1), self.node(x0, y1)]
        return self.way([*ids, ids[0]], tags), ids

    def relation(self, members: list[tuple[str, int, str]], tags: dict[str, str]) -> int:
        rid = self._id()
        self.relations.append((rid, members, tags))
        return rid

    def write(self, path: Path) -> Path:
        out = ["<?xml version='1.0' encoding='UTF-8'?>", "<osm version='0.6' generator='test'>"]

        def tag_xml(tags: dict[str, str]) -> str:
            return "".join(f"<tag k={quoteattr(k)} v={quoteattr(v)}/>" for k, v in tags.items())

        for nid, lat, lon, tags in self.nodes:
            attrs = f"id='{nid}' version='1' lat='{lat:.8f}' lon='{lon:.8f}'"
            out.append(f"<node {attrs}>{tag_xml(tags)}</node>")
        for wid, nodes, tags in self.ways:
            nds = "".join(f"<nd ref='{n}'/>" for n in nodes)
            out.append(f"<way id='{wid}' version='1'>{nds}{tag_xml(tags)}</way>")
        for rid, members, tags in self.relations:
            mem = "".join(
                f"<member type='{t}' ref='{r}' role={quoteattr(role)}/>" for t, r, role in members
            )
            out.append(f"<relation id='{rid}' version='1'>{mem}{tag_xml(tags)}</relation>")
        out.append("</osm>")
        path.write_text("\n".join(out) + "\n", encoding="utf-8")
        return path


def to_pbf(xml: Path, pbf: Path) -> Path:
    """Re-encode an .osm XML file as .osm.pbf (libosmium picks the format from the name)."""
    with osmium.SimpleWriter(str(pbf), overwrite=True) as writer:
        for obj in osmium.FileProcessor(str(xml)):
            writer.add(obj)
    return pbf


def platform(
    pid: str, code: str | None, x: float, y: float, mode: Mode = Mode.RAIL
) -> GtfsPlatform:
    lat, lon = latlon(x, y)
    return GtfsPlatform(pid, code, mode, lat, lon)


def target(*platforms: GtfsPlatform, complex_id: str = "stoparea:test") -> TargetComplex:
    return TargetComplex(complex_id, "Teststad Centraal", "tst", ORIGIN[0], ORIGIN[1], platforms)
