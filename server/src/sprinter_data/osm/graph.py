"""Pedestrian graph of one station clip: only mapped, legal pedestrian ways (decision M5).

Nodes are OSM node ids. A lift (``highway=elevator`` node) is split into one *port* per level
it serves (synthetic negative ids); riding between ports is a ``lift`` edge. Edges are
directed: stairs carry a signed rise per direction, and an escalator only exists in its
running direction (both when unknown, docs/transfer-model.md).

What is walkable:
- ``highway`` footways, paths, corridors, pedestrian streets, steps, and ordinary streets
  unless ``foot``/``access`` forbid it;
- railway platforms (``railway=platform`` / ``public_transport=platform``), linear or areas;
- pedestrian areas (``highway=pedestrian|footway`` + ``area=yes``).
Areas are crossed in straight lines between the walkable nodes on or inside them, as long as
the line stays inside the area.

Tracks are never crossed except at a mapped level crossing (``railway=crossing`` for
pedestrians, ``railway=level_crossing`` where a walkable road crosses) or over tram tracks.
Every such edge is a ``crossing`` segment, flagged by what it crosses (decisions M5 and M21):
- ``level_crossing``: a node of a train track (``TRACK_RAILWAYS``: rail, light rail, subway,
  narrow gauge, monorail); a node of a tram track only that is mapped with barriers
  (``crossing:barrier`` in ``CROSSING_BARRIERS``); or a node tagged
  ``railway=crossing|level_crossing`` that lies on no tram track (with no mapped track, the tag
  alone counts as train tracks);
- ``tram_tracks``: any other node of a tram track only (``railway=tram``).
An edge with nodes of both kinds carries both flags. A walkway that meets a train track at any
other node is cut there and reported.

A flat edge (a linear way's, or a straight line across an area) that crosses a track segment
without sharing a node with it, both at grade on the same plane (``_at_grade_together``), gets
the same flag: ``level_crossing`` for a train track, ``tram_tracks`` for a tram track. Such an
edge keeps its kind, label and length.
"""

from __future__ import annotations

import itertools
import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from sprinter_contracts.common import Mode
from sprinter_contracts.station import SafetyFlag, SegmentKind

from .geo import (
    LocalProjection,
    Point,
    distance_to_polyline,
    distance_to_rings,
    extent_along,
    inside_or_on,
    point_in_polygon,
    principal_axis,
    segment_within,
    segments_cross,
)
from .model import OsmData, Way, element_key
from .overrides import StationOverrides, empty_overrides
from .refs import ref_tokens

WALKABLE_HIGHWAYS = frozenset(
    {
        "footway",
        "pedestrian",
        "path",
        "corridor",
        "steps",
        "living_street",
        "residential",
        "service",
        "unclassified",
        "tertiary",
        "tertiary_link",
        "secondary",
        "secondary_link",
        "primary",
        "primary_link",
        "track",
        "platform",
        "cycleway",  # only with explicit foot access, see _foot_allowed
    }
)
TRACK_RAILWAYS = frozenset({"rail", "light_rail", "subway", "narrow_gauge", "monorail"})
ON_STREET_TRACKS = frozenset({"tram"})
NO_FOOT = frozenset({"no", "private", "use_sidepath", "discouraged"})
YES_FOOT = frozenset({"yes", "designated", "permissive", "destination", "customers"})
LIFECYCLE = ("disused", "abandoned", "construction", "proposed", "razed", "demolished")

RISER_M = 0.17  # one step of a station stair (NL practice ~16-18 cm)
LEVEL_HEIGHT_M = 4.5  # one mapped level, when only levels are known
STAIR_RISE_PER_M = 0.5  # rise per metre of mapped stair length, when nothing else is known
MIN_RISE_M = 1.0
MAX_ESTIMATED_RISE_M = 8.0
AREA_LINKS_PER_NODE = 12
LEVEL_CROSSINGS = frozenset({"crossing", "level_crossing"})  # railway=* where tracks are crossed
CROSSING_BARRIERS = frozenset({"yes", "full", "half", "double_half"})  # crossing:barrier=*
TRACK_CELL_M = 20.0  # grid cell of the track segment index
# Words in segment labels that mark estimated numbers (read back by quality.marks).
RISE_ESTIMATED = "rise estimated from length"
DIRECTION_UNKNOWN = "direction unknown"


@dataclass(frozen=True)
class Edge:
    """A directed piece of walkable way. ``rise_m`` is signed (+ is up going u -> v)."""

    u: int
    v: int
    kind: SegmentKind
    length_m: float  # planar length; 0 for a lift
    rise_m: float
    label: str
    source: str  # 'way/1', 'node/2' (lift), 'area/way/3', 'link/0'
    flags: frozenset[SafetyFlag] = frozenset()
    manual: bool = False
    note: str | None = None

    @property
    def travel_length_m(self) -> float:
        """Along-the-slope length (escalators)."""
        return math.hypot(self.length_m, self.rise_m)


def platform_label(tags: Mapping[str, str], key: str) -> str:
    ref = tags.get("ref") or tags.get("local_ref")
    if ref:
        return f"platform {ref}"
    return tags.get("name") or f"platform ({key})"


@dataclass
class PlatformFeature:
    """An OSM platform (way or multipolygon) and the graph nodes standing on it."""

    key: str
    tags: Mapping[str, str]
    tokens: tuple[str, ...]
    mode: Mode | None
    area: bool
    points: list[Point]  # outline (area) or line, local metres
    rings: list[list[Point]]
    outline: set[int] = field(default_factory=set)  # OSM nodes of the way / member ways
    nodes: set[int] = field(default_factory=set)  # graph nodes standing on it
    modes: frozenset[Mode] = frozenset()
    """Every mode whose stops may lie at this platform (``platform_modes``); ``mode`` is the
    first of them."""

    @property
    def label(self) -> str:
        return platform_label(self.tags, self.key)

    def distance_m(self, p: Point) -> float:
        if self.area and self.rings:
            return distance_to_rings(p, self.rings)
        return distance_to_polyline(p, self.points)

    def axis(self) -> tuple[Point, Point]:
        return principal_axis(self.points)

    @property
    def length_m(self) -> float:
        origin, axis = self.axis()
        lo, hi = extent_along(self.points, origin, axis)
        return hi - lo


@dataclass
class PedestrianGraph:
    proj: LocalProjection
    adj: dict[int, list[Edge]] = field(default_factory=dict)
    xy: dict[int, Point] = field(default_factory=dict)
    latlon: dict[int, tuple[float, float]] = field(default_factory=dict)
    osm_node: dict[int, int] = field(default_factory=dict)  # graph node -> OSM node
    level: dict[int, str | None] = field(default_factory=dict)
    platforms: list[PlatformFeature] = field(default_factory=list)
    # platform key -> keys of the platform areas forming one physical platform with it
    islands: dict[str, frozenset[str]] = field(default_factory=dict)
    issues: list[str] = field(default_factory=list)
    stats: dict[str, int] = field(default_factory=dict)

    def add_edge(self, e: Edge) -> None:
        self.adj.setdefault(e.u, []).append(e)
        self.adj.setdefault(e.v, [])

    def edges(self) -> Iterable[Edge]:
        for es in self.adj.values():
            yield from es

    def count(self, key: str, n: int = 1) -> None:
        self.stats[key] = self.stats.get(key, 0) + n


# --- tag helpers ---------------------------------------------------------------------------


def _lifecycle(tags: Mapping[str, str]) -> bool:
    return any(tags.get(k) == "yes" for k in LIFECYCLE) or any(
        k.startswith(f"{p}:") for k in tags for p in LIFECYCLE
    )


def _foot_allowed(tags: Mapping[str, str]) -> bool:
    foot = tags.get("foot")
    if foot in NO_FOOT:
        return False
    if foot in YES_FOOT:
        return True
    if tags.get("access") in {"no", "private"}:
        return False
    return tags.get("highway") != "cycleway"


def is_platform(tags: Mapping[str, str]) -> bool:
    return (
        tags.get("railway") == "platform" or tags.get("public_transport") == "platform"
    ) and not _lifecycle(tags)


def platform_mode(tags: Mapping[str, str]) -> Mode | None:
    """Mode from tags; None when the tags don't say (``_modes_from_tracks`` then uses tracks)."""
    if tags.get("subway") == "yes" or tags.get("station") == "subway":
        return Mode.METRO
    if tags.get("light_rail") == "yes":
        return Mode.METRO
    if tags.get("train") == "yes":
        return Mode.RAIL
    if tags.get("tram") == "yes":
        return Mode.TRAM
    if tags.get("bus") == "yes":
        return Mode.BUS
    if tags.get("highway") == "platform" and tags.get("railway") != "platform":
        return Mode.BUS  # with railway=platform it is a railway platform, mode from tracks
    return None


# OSM light rail is the Dutch sneltram and RandstadRail, which GTFS-NL runs as metro or tram.
_TAG_MODES: tuple[tuple[str, frozenset[Mode]], ...] = (
    ("subway", frozenset({Mode.METRO})),
    ("light_rail", frozenset({Mode.METRO, Mode.TRAM})),
    ("train", frozenset({Mode.RAIL})),
    ("tram", frozenset({Mode.TRAM})),
    ("bus", frozenset({Mode.BUS})),
)
TRACK_MODES: Mapping[str, frozenset[Mode]] = {
    "subway": frozenset({Mode.METRO}),
    "light_rail": frozenset({Mode.METRO, Mode.TRAM}),
    "tram": frozenset({Mode.TRAM}),
}
"""Modes of the stops beside a track, by its ``railway`` value; any other track is rail."""


def platform_modes(tags: Mapping[str, str]) -> frozenset[Mode]:
    """Every mode whose stops the tags allow at a platform: each of ``subway``, ``light_rail``
    (metro and tram), ``train``, ``tram`` and ``bus`` that is ``yes``, plus the mode of
    ``platform_mode``. Empty when the tags don't say (the tracks then decide)."""
    out: set[Mode] = set()
    for key, modes in _TAG_MODES:
        if tags.get(key) == "yes":
            out |= modes
    first = platform_mode(tags)
    if first is not None:
        out.add(first)
    return frozenset(out)


def _is_area(way: Way) -> bool:
    t = way.tags
    if not way.closed or t.get("area") == "no":
        return False
    if is_platform(t):
        return True
    return t.get("area") == "yes" and t.get("highway") in {"pedestrian", "footway"}


def _explicit_layer(tags: Mapping[str, str]) -> int | None:
    raw = tags.get("layer")
    if raw is not None and re.fullmatch(r"\s*-?\d+\s*", raw):
        return int(raw)
    return None


def _below(tags: Mapping[str, str]) -> bool:
    """Tunnel, underground, or a negative layer. A negative layer is only a drawing order
    when a single ``level`` of 0 or more puts the way at ground level or above (a platform
    under a viaduct: ``layer=-1 level=0``)."""
    if tags.get("tunnel") not in (None, "no") or tags.get("location") == "underground":
        return True
    layer = _explicit_layer(tags)
    if layer is None or layer >= 0:
        return False
    level = _single_level(tags)
    return level is None or level < 0


def _above(tags: Mapping[str, str]) -> bool:
    return tags.get("bridge") not in (None, "no")


def _layer(tags: Mapping[str, str]) -> int:
    """Vertical order for stair direction: explicit layer, else tunnel -1 / bridge +1 / 0."""
    layer = _explicit_layer(tags)
    if layer is not None:
        return layer
    return -1 if _below(tags) else 1 if _above(tags) else 0


def _level_values(tags: Mapping[str, str]) -> list[float]:
    raw = tags.get("level")
    if not raw:
        return []
    out = []
    for part in raw.split(";"):
        try:
            out.append(float(part.strip()))
        except ValueError:
            continue
    return out


def _single_level(tags: Mapping[str, str]) -> float | None:
    lv = _level_values(tags)
    return lv[0] if len(lv) == 1 else None


def _same_plane(a: Mapping[str, str], b: Mapping[str, str]) -> bool:
    """Could two walkways meeting at a node be on the same floor?

    ``layer`` is a drawing-order hint, so an explicit layer on one side only (a platform with
    ``layer=1`` and an untagged path on it) proves nothing. Different planes are proven by
    two different single ``level`` values, a tunnel (or negative layer) against a non-tunnel,
    a bridge against a non-bridge, or two different explicit layers.
    """
    la, lb = _single_level(a), _single_level(b)
    if la is not None and lb is not None:
        return la == lb
    if _below(a) != _below(b) or _above(a) != _above(b):
        return False
    ya, yb = _explicit_layer(a), _explicit_layer(b)
    return ya is None or yb is None or ya == yb


def _at_grade_together(a: Mapping[str, str], b: Mapping[str, str]) -> bool:
    """Are two ways that cross in the plan provably on one plane at grade (decision M21)?
    Neither is a tunnel, underground, below ground or a bridge, their layers are equal (a
    missing ``layer`` is 0), and so are their ``level`` values (a missing ``level`` is 0; a way
    on several levels is not on one plane). Stricter than ``_same_plane``: a crossing is only
    flagged where nothing suggests the two pass over each other."""
    if _below(a) or _below(b) or _above(a) or _above(b):
        return False
    if (_explicit_layer(a) or 0) != (_explicit_layer(b) or 0):
        return False
    la, lb = _level_values(a) or [0.0], _level_values(b) or [0.0]
    return len(la) == 1 and la == lb


def _cells(a: Point, b: Point) -> Iterable[tuple[int, int]]:
    """The ``TRACK_CELL_M`` grid cells of the bounding box of segment a-b."""
    x0, x1 = sorted((a[0], b[0]))
    y0, y1 = sorted((a[1], b[1]))
    for cx in range(math.floor(x0 / TRACK_CELL_M), math.floor(x1 / TRACK_CELL_M) + 1):
        for cy in range(math.floor(y0 / TRACK_CELL_M), math.floor(y1 / TRACK_CELL_M) + 1):
            yield (cx, cy)


@dataclass(frozen=True)
class _TrackSegment:
    """One segment of a train or tram track, for ``_Builder._tracks_crossed``."""

    nodes: frozenset[int]
    a: Point
    b: Point
    flag: SafetyFlag
    tags: Mapping[str, str]


def _port_key(tags: Mapping[str, str], fallback: str) -> str:
    lv = _level_values(tags)
    if len(lv) == 1:
        return f"level {lv[0]:g}"
    return fallback


def _incline_sign(tags: Mapping[str, str]) -> int | None:
    raw = (tags.get("incline") or "").strip().casefold()
    if raw == "up":
        return 1
    if raw == "down":
        return -1
    m = re.fullmatch(r"([-+]?\d+(?:\.\d+)?)\s*(%|°)?", raw)
    if m and float(m.group(1)) != 0:
        return 1 if float(m.group(1)) > 0 else -1
    return None


def _conveying(tags: Mapping[str, str], override: str | None) -> str:
    """'forward' | 'backward' | 'reversible' (direction unknown or switchable) | 'no'.

    Older tagging (common in NL stations) is ``conveying=yes`` + ``oneway=yes|-1``.
    """
    raw = override or tags.get("conveying") or "no"
    if raw in {"forward", "backward", "reversible", "no"}:
        return raw
    if raw == "yes":
        oneway = tags.get("oneway")
        if oneway in {"yes", "true", "1"}:
            return "forward"
        if oneway == "-1":
            return "backward"
        return "reversible"
    return "no"


def _way_label(tags: Mapping[str, str]) -> str:
    name = tags.get("name")
    hw = tags.get("highway", "")
    kind = {
        "corridor": "corridor",
        "footway": "footway",
        "pedestrian": "pedestrian area",
        "path": "path",
        "steps": "stairs",
    }.get(hw, "street" if hw else "walkway")
    if _below(tags):
        kind = f"{kind} (tunnel)" if tags.get("tunnel") not in (None, "no") else f"{kind} (below)"
    elif _above(tags):
        kind = f"{kind} (bridge)"
    return f"{name} ({kind})" if name else kind


# --- builder ---------------------------------------------------------------------------------


class _Builder:
    def __init__(self, data: OsmData, ov: StationOverrides, origin: tuple[float, float]) -> None:
        self.d = data
        self.ov = ov
        self.excluded = ov.excluded()
        self.g = PedestrianGraph(LocalProjection(*origin))
        self._next_port = -1
        self.ports: dict[int, dict[str, int]] = {}  # elevator OSM node -> port key -> graph id
        self.track_nodes: set[int] = set()
        self.tram_nodes: set[int] = set()
        # track segments by grid cell (TRACK_CELL_M): crossings without a shared node
        self.track_cells: dict[tuple[int, int], list[_TrackSegment]] = {}
        self.elevators: set[int] = set()
        # flat walkable ways / areas through each OSM node: (source key, tags)
        self.node_planes: dict[int, list[tuple[str, Mapping[str, str]]]] = {}
        self.vertical_ends: dict[int, list[int]] = {}  # stair end -> its other end(s)
        self.vertical_at: dict[int, list[tuple[Way, bool]]] = {}  # stair end -> (way, is_last)
        self.linear_degree: dict[int, int] = {}
        self.way_gnodes: dict[str, set[int]] = {}  # 'way/1' -> graph nodes of its flat edges
        self.link_nodes: set[int] = set()  # OSM nodes that override links end at
        # single 'level' values of any floor-like way through a node (also non-walkable indoor
        # corridors and platform outlines): only used to infer stair direction
        self.level_hints: dict[int, set[float]] = {}

    # nodes ------------------------------------------------------------------------------
    def _osm_ok(self, kind: str, osm_id: int) -> bool:
        return (kind, osm_id) not in self.excluded

    def _register(self, gid: int, osm_id: int) -> None:
        if gid in self.g.xy:
            return
        n = self.d.nodes[osm_id]
        self.g.xy[gid] = self.g.proj.xy(n.lat, n.lon)
        self.g.latlon[gid] = (n.lat, n.lon)
        self.g.osm_node[gid] = osm_id
        lv = n.tags.get("level")
        self.g.level[gid] = lv

    def gnode(self, osm_id: int, port_key: str) -> int:
        """Graph node for an OSM node, as reached from a way on ``port_key``'s level."""
        if osm_id not in self.elevators:
            self._register(osm_id, osm_id)
            return osm_id
        ports = self.ports.setdefault(osm_id, {})
        if port_key not in ports:
            ports[port_key] = self._next_port
            self._next_port -= 1
            self._register(ports[port_key], osm_id)
            self.g.level[ports[port_key]] = port_key.removeprefix("level ")
        return ports[port_key]

    # main -------------------------------------------------------------------------------
    def build(self) -> PedestrianGraph:
        d = self.d
        for w in d.ways.values():
            t = w.tags
            if not self._osm_ok("way", w.id) or _lifecycle(t):
                continue
            rw = t.get("railway")
            if rw in TRACK_RAILWAYS:
                self.track_nodes.update(w.nodes)
                self._index_track(w, SafetyFlag.LEVEL_CROSSING)
            elif rw in ON_STREET_TRACKS:
                self.tram_nodes.update(w.nodes)
                self._index_track(w, SafetyFlag.TRAM_TRACKS)
        for n in d.nodes.values():
            if n.tags.get("highway") == "elevator" and self._osm_ok("node", n.id):
                self.elevators.add(n.id)

        linear = [w for w in d.ways.values() if self._walkable_linear(w)]
        for w in linear:
            for nid in w.nodes:
                self.linear_degree[nid] = self.linear_degree.get(nid, 0) + 1
            if w.tags.get("highway") == "steps":
                a, b = w.nodes[0], w.nodes[-1]
                self.vertical_ends.setdefault(a, []).append(b)
                self.vertical_ends.setdefault(b, []).append(a)
                self.vertical_at.setdefault(a, []).append((w, False))
                self.vertical_at.setdefault(b, []).append((w, True))
            else:
                for nid in w.nodes:
                    self.node_planes.setdefault(nid, []).append((element_key("way", w.id), w.tags))
        for w in d.ways.values():
            if (
                _is_area(w)
                and not is_platform(w.tags)
                and self._usable(w)
                and _foot_allowed(w.tags)
            ):
                for nid in set(w.nodes):
                    self.node_planes.setdefault(nid, []).append((element_key("way", w.id), w.tags))
        for w in d.ways.values():
            lv = _single_level(w.tags)
            floor_like = "indoor" in w.tags or is_platform(w.tags) or "highway" in w.tags
            if lv is not None and floor_like and w.tags.get("highway") != "steps":
                for nid in w.nodes:
                    self.level_hints.setdefault(nid, set()).add(lv)
        self._platform_features()
        for w in linear:
            self._add_linear(w)
        for w in d.ways.values():
            if w.tags.get("highway") == "elevator" and not w.closed and self._usable(w):
                self._add_lift_way(w)
        self._add_links()
        self._add_areas()
        self._group_islands()
        self._add_lift_rides()
        self.g.stats["graph_nodes"] = len(self.g.adj)
        self.g.stats["graph_edges"] = sum(len(v) for v in self.g.adj.values())
        return self.g

    def _usable(self, w: Way) -> bool:
        return self._osm_ok("way", w.id) and self.d.way_complete(w) and len(w.nodes) >= 2

    def _walkable_linear(self, w: Way) -> bool:
        t = w.tags
        if not self._usable(w) or _lifecycle(t) or _is_area(w):
            return False
        if is_platform(t):
            return _foot_allowed(t) or t.get("foot") is None
        hw = t.get("highway")
        if hw == "elevator":
            return False
        return hw in WALKABLE_HIGHWAYS and _foot_allowed(t)

    # platforms --------------------------------------------------------------------------
    def _platform_features(self) -> None:
        d, proj = self.d, self.g.proj
        for w in d.ways.values():
            if not is_platform(w.tags) or not self._usable(w):
                continue
            pts = [proj.xy(d.nodes[n].lat, d.nodes[n].lon) for n in w.nodes]
            area = _is_area(w)
            self.g.platforms.append(
                PlatformFeature(
                    key=element_key("way", w.id),
                    tags=w.tags,
                    tokens=ref_tokens(w.tags.get("ref") or w.tags.get("local_ref")),
                    mode=platform_mode(w.tags),
                    area=area,
                    points=pts,
                    rings=[pts[:-1]] if area else [],
                    outline=set(w.nodes),
                    modes=platform_modes(w.tags),
                )
            )
        for r in d.relations.values():
            if r.tags.get("type") != "multipolygon" or not is_platform(r.tags):
                continue
            if not self._osm_ok("relation", r.id):
                continue
            rings, outline = self._rings(r.id)
            if not rings:
                self.g.issues.append(f"relation/{r.id}: platform multipolygon has no closed ring")
                continue
            pts = [p for ring in rings for p in ring]
            self.g.platforms.append(
                PlatformFeature(
                    key=element_key("relation", r.id),
                    tags=r.tags,
                    tokens=ref_tokens(r.tags.get("ref") or r.tags.get("local_ref")),
                    mode=platform_mode(r.tags),
                    area=True,
                    points=pts,
                    rings=rings,
                    outline=outline,
                    modes=platform_modes(r.tags),
                )
            )
        self._modes_from_tracks()

    def _rings(self, rel_id: int) -> tuple[list[list[Point]], set[int]]:
        """Outer rings of a multipolygon (joining member ways end to end), and their nodes."""
        d, proj = self.d, self.g.proj
        parts: list[list[int]] = []
        for m in d.relations[rel_id].members:
            if m.type == "w" and m.role in ("outer", "") and m.ref in d.ways:
                w = d.ways[m.ref]
                if d.way_complete(w):
                    parts.append(list(w.nodes))
        rings: list[list[Point]] = []
        outline = {n for part in parts for n in part}
        while parts:
            ring = parts.pop(0)
            changed = True
            while ring[0] != ring[-1] and changed:
                changed = False
                for i, p in enumerate(parts):
                    if p[0] == ring[-1]:
                        ring += p[1:]
                    elif p[-1] == ring[-1]:
                        ring += p[-2::-1]
                    else:
                        continue
                    parts.pop(i)
                    changed = True
                    break
            if ring[0] == ring[-1] and len(ring) >= 4:
                rings.append([proj.xy(d.nodes[n].lat, d.nodes[n].lon) for n in ring[:-1]])
        return rings, outline

    def _modes_from_tracks(self) -> None:
        """Untagged platforms take the mode of the nearest track on their own plane within
        30 m (rail, subway/light rail = metro, tram), and the modes of that track's stops
        (``TRACK_MODES``: light rail also tram). Amsterdam's tram platforms lie over the metro
        tunnel, so the plane matters."""
        tracks: list[tuple[Mode, Mapping[str, str], list[Point]]] = []
        modes = {"subway": Mode.METRO, "light_rail": Mode.METRO, "tram": Mode.TRAM}
        for w in self.d.ways.values():
            rw = w.tags.get("railway")
            if rw not in TRACK_RAILWAYS | ON_STREET_TRACKS or _lifecycle(w.tags):
                continue
            if self.d.way_complete(w):
                pts = [self.g.proj.xy(self.d.nodes[n].lat, self.d.nodes[n].lon) for n in w.nodes]
                tracks.append((modes.get(rw or "", Mode.RAIL), w.tags, pts))
        for p in self.g.platforms:
            if p.mode is not None:
                continue
            centre = (
                sum(x for x, _ in p.points) / len(p.points),
                sum(y for _, y in p.points) / len(p.points),
            )
            near = [
                (distance_to_polyline(centre, pts), mode.value, i)
                for i, (mode, tags, pts) in enumerate(tracks)
                if _same_plane(tags, p.tags)
            ]
            if near and min(near)[0] <= 30:
                mode, tags, _ = tracks[min(near)[2]]
                p.mode = mode
                p.modes = TRACK_MODES.get(tags.get("railway") or "", frozenset({Mode.RAIL}))

    # linear ways ------------------------------------------------------------------------
    def _add_linear(self, w: Way) -> None:
        t = w.tags
        hw = t.get("highway")
        wov = self.ov.way(w.id)
        manual = wov is not None
        flags = frozenset(wov.safety_flags) if wov else frozenset()
        port = _port_key(t, f"way {w.id}")
        if hw == "steps":
            self._add_vertical(w, port, manual, flags)
            return
        kind = SegmentKind.PLATFORM if is_platform(t) else SegmentKind.WALK
        label = (
            platform_label(t, element_key("way", w.id))
            if kind == SegmentKind.PLATFORM
            else _way_label(t)
        )
        src = element_key("way", w.id)
        nodes = w.nodes
        seg_len = [self._dist(a, b) for a, b in itertools.pairwise(nodes)]
        scale = 1.0
        if wov is not None and wov.length_m is not None and sum(seg_len) > 0:
            scale = wov.length_m / sum(seg_len)
        for (a, b), length in zip(itertools.pairwise(nodes), seg_len, strict=True):
            self._add_flat(a, b, port, kind, length * scale, label, src, flags, manual, t)

    def _dist(self, a: int, b: int) -> float:
        na, nb = self.d.nodes[a], self.d.nodes[b]
        return math.dist(self.g.proj.xy(na.lat, na.lon), self.g.proj.xy(nb.lat, nb.lon))

    def _crossing(self, n: int) -> SafetyFlag | None:
        """What a walkway crosses at OSM node ``n`` (decision M21): ``LEVEL_CROSSING`` for train
        tracks, and for tram tracks only where the node is mapped with barriers;
        ``TRAM_TRACKS`` for other tram tracks only; None where it crosses no track. Train tracks
        win over tram tracks at a node of both. A train track node reaches here only when
        tagged as a crossing (``_add_flat`` cuts the others)."""
        tags = self.d.nodes[n].tags
        railway = tags.get("railway")
        if n in self.track_nodes:
            return SafetyFlag.LEVEL_CROSSING
        if n in self.tram_nodes:
            if tags.get("crossing:barrier") in CROSSING_BARRIERS:
                return SafetyFlag.LEVEL_CROSSING  # barriers, as at a level crossing of a train
            return SafetyFlag.TRAM_TRACKS
        if railway in LEVEL_CROSSINGS:
            return SafetyFlag.LEVEL_CROSSING
        return None

    def _index_track(self, w: Way, flag: SafetyFlag) -> None:
        for a, b in itertools.pairwise(w.nodes):
            if a not in self.d.nodes or b not in self.d.nodes:
                continue
            pa, pb = self._xy(a), self._xy(b)
            seg = _TrackSegment(frozenset((a, b)), pa, pb, flag, w.tags)
            for cell in _cells(pa, pb):
                self.track_cells.setdefault(cell, []).append(seg)

    def _xy(self, osm_id: int) -> Point:
        n = self.d.nodes[osm_id]
        return self.g.proj.xy(n.lat, n.lon)

    def _tracks_crossed(self, a: int, b: int, tags: Mapping[str, str]) -> frozenset[SafetyFlag]:
        """The flags of the track segments that the walk edge between OSM nodes ``a`` and ``b``
        (of a way or area with ``tags``) crosses without sharing a node, at grade on the same
        plane (``_at_grade_together``). Touching a track at the edge's end does not count
        (``geo.segments_cross``)."""
        pa, pb = self._xy(a), self._xy(b)
        found: set[SafetyFlag] = set()
        seen: set[int] = set()
        for cell in _cells(pa, pb):
            for seg in self.track_cells.get(cell, ()):
                if id(seg) in seen or seg.flag in found:
                    continue
                seen.add(id(seg))
                if a in seg.nodes or b in seg.nodes or not _at_grade_together(tags, seg.tags):
                    continue
                if segments_cross(pa, pb, seg.a, seg.b):
                    found.add(seg.flag)
        return frozenset(found)

    def _add_flat(
        self,
        a: int,
        b: int,
        port: str,
        kind: SegmentKind,
        length: float,
        label: str,
        src: str,
        flags: frozenset[SafetyFlag],
        manual: bool,
        tags: Mapping[str, str],
    ) -> None:
        for n in (a, b):
            if n in self.track_nodes and self.d.nodes[n].tags.get("railway") not in LEVEL_CROSSINGS:
                self.g.issues.append(
                    f"node/{n}: {src} meets a track without railway=crossing; not routed there"
                )
                self.g.count("blocked_track_nodes")
                return
        crossed = {f for f in (self._crossing(a), self._crossing(b)) if f is not None}
        if crossed:
            kind = SegmentKind.CROSSING
            label = "level crossing"
        flags = flags | crossed | self._tracks_crossed(a, b, tags)
        u, v = self.gnode(a, port), self.gnode(b, port)
        self.way_gnodes.setdefault(src, set()).update((u, v))
        for x, y in ((u, v), (v, u)):
            self.g.add_edge(Edge(x, y, kind, length, 0.0, label, src, flags, manual))

    # stairs and escalators --------------------------------------------------------------
    def _node_level(self, nid: int) -> float | None:
        planes = [t for _, t in self.node_planes.get(nid, [])]
        values = {v for tags in planes for v in _level_values(tags)[:1]}
        if len(values) == 1 and all(len(_level_values(t)) == 1 for t in planes):
            return values.pop()
        hints = self.level_hints.get(nid, set())
        return next(iter(hints)) if len(hints) == 1 else None

    def _node_layer(self, nid: int) -> int | None:
        layers = {_layer(t) for _, t in self.node_planes.get(nid, [])}
        return layers.pop() if len(layers) == 1 else None

    def _vertical_info(self, w: Way) -> tuple[float, int | None, str]:
        """(rise magnitude, sign along the way or None, how it was determined)."""
        t = w.tags
        wov = self.ov.way(w.id)
        first, last = w.nodes[0], w.nodes[-1]
        notes = []
        sign: int | None = None
        if wov is not None and wov.incline is not None:
            sign = 1 if wov.incline == "up" else -1
        if sign is None:
            sign = _incline_sign(t)
        l0, l1 = self._node_level(first), self._node_level(last)
        own = _level_values(t)
        if len(own) == 2:
            if l0 is None and l1 is not None and l1 in own:
                l0 = own[0] if own[1] == l1 else own[1]
            elif l1 is None and l0 is not None and l0 in own:
                l1 = own[0] if own[1] == l0 else own[1]
        if sign is None and l0 is not None and l1 is not None and l0 != l1:
            sign = 1 if l1 > l0 else -1
            notes.append("direction from levels")
        if sign is None:
            y0, y1 = self._node_layer(first), self._node_layer(last)
            if y0 is not None and y1 is not None and y0 != y1:
                sign = 1 if y1 > y0 else -1
                notes.append("direction from layers")
        if sign is None:
            notes.append(DIRECTION_UNKNOWN)

        rise: float
        steps = t.get("step_count", "").strip()
        if wov is not None and wov.rise_m is not None:
            rise = wov.rise_m
            notes.append("measured rise")
        elif steps.isdigit() and int(steps) > 0:
            rise = int(steps) * RISER_M
            notes.append(f"{steps} steps")
        elif l0 is not None and l1 is not None and l0 != l1:
            rise = abs(l1 - l0) * LEVEL_HEIGHT_M
            notes.append("rise from levels")
        else:
            length = sum(self._dist(a, b) for a, b in zip(w.nodes, w.nodes[1:], strict=False))
            rise = min(MAX_ESTIMATED_RISE_M, max(MIN_RISE_M, length * STAIR_RISE_PER_M))
            notes.append(RISE_ESTIMATED)
        return rise, sign, ", ".join(notes)

    def _add_vertical(self, w: Way, port: str, manual: bool, flags: frozenset[SafetyFlag]) -> None:
        t = w.tags
        wov = self.ov.way(w.id)
        conveying = _conveying(t, wov.conveying if wov else None)
        rise, sign, note = self._vertical_info(w)
        up_along = 1 if sign is None else sign
        src = element_key("way", w.id)
        seg_len = [self._dist(a, b) for a, b in zip(w.nodes, w.nodes[1:], strict=False)]
        total = sum(seg_len) or 1.0
        if wov is not None and wov.length_m is not None:
            seg_len = [s * wov.length_m / total for s in seg_len]
            total = wov.length_m
        a0, a1 = w.nodes[0], w.nodes[-1]
        for n in (a0, a1):
            if n in self.track_nodes:
                self.g.issues.append(f"node/{n}: {src} (steps) touches a track; not routed")
                return
        u_port = port
        if conveying != "no":
            self.g.count("escalators")
            u, v = self.gnode(a0, u_port), self.gnode(a1, u_port)
            directions: list[tuple[int, int, int]] = []
            if conveying in {"forward", "reversible"}:
                directions.append((u, v, up_along))
            if conveying in {"backward", "reversible"}:
                directions.append((v, u, -up_along))
            running = f"running {DIRECTION_UNKNOWN}" if conveying == "reversible" else None
            for x, y, s in directions:
                word = "up" if s > 0 else "down"
                label = f"escalator {word}"
                full = "; ".join(filter(None, [note, running]))
                self.g.add_edge(
                    Edge(
                        x,
                        y,
                        SegmentKind.ESCALATOR,
                        total,
                        s * rise,
                        label,
                        src,
                        flags,
                        manual,
                        full,
                    )
                )
            return
        self.g.count("stairs")
        nodes = w.nodes
        for (a, b), length in zip(itertools.pairwise(nodes), seg_len, strict=True):
            part = rise * length / total
            u, v = self.gnode(a, u_port), self.gnode(b, u_port)
            for x, y, s in ((u, v, up_along), (v, u, -up_along)):
                label = f"stairs {'up' if s > 0 else 'down'}"
                self.g.add_edge(
                    Edge(
                        x, y, SegmentKind.STAIRS, length, s * part, label, src, flags, manual, note
                    )
                )

    # lifts ------------------------------------------------------------------------------
    def _add_lift_way(self, w: Way) -> None:
        a, b = w.nodes[0], w.nodes[-1]
        u, v = self.gnode(a, f"way {w.id} a"), self.gnode(b, f"way {w.id} b")
        src = element_key("way", w.id)
        for x, y in ((u, v), (v, u)):
            self.g.add_edge(Edge(x, y, SegmentKind.LIFT, 0.0, 0.0, "lift", src))
        self.g.count("lifts")

    def _add_lift_rides(self) -> None:
        for osm_id, ports in sorted(self.ports.items()):
            if len(ports) < 2:
                continue
            self.g.count("lifts")
            for (ka, a), (kb, b) in itertools.permutations(sorted(ports.items()), 2):
                label = f"lift ({ka} -> {kb})"
                self.g.add_edge(Edge(a, b, SegmentKind.LIFT, 0.0, 0.0, label, f"node/{osm_id}"))

    # areas ------------------------------------------------------------------------------
    def _add_areas(self) -> None:
        d = self.d
        areas: list[
            tuple[str, Mapping[str, str], list[list[Point]], set[int], PlatformFeature | None]
        ] = []
        for p in self.g.platforms:
            if p.area:
                areas.append((p.key, p.tags, p.rings, p.outline, p))
            else:
                p.nodes = set(self.way_gnodes.get(p.key, set()))
        for w in d.ways.values():
            if _is_area(w) and not is_platform(w.tags) and self._usable(w):
                if not _foot_allowed(w.tags):
                    continue
                pts = [self.g.proj.xy(d.nodes[n].lat, d.nodes[n].lon) for n in w.nodes[:-1]]
                areas.append((element_key("way", w.id), w.tags, [pts], set(w.nodes), None))
        for key, tags, rings, outline, feature in areas:
            attached = self._attach(tags, rings, outline, key)
            if feature is not None:
                feature.nodes = set(attached)
            self._connect_area(key, tags, rings, attached, feature)

    def _stair_end_fits(self, osm_id: int, area: Mapping[str, str]) -> bool:
        """Could this stair/escalator end be on the area's floor, judging by the stair's own
        tags? Its ``level`` range must include the area's level; a street-level stair never
        ends on an underground area; a tunnel stair reaches a surface area only at its top."""
        fits = False
        for way, is_last in self.vertical_at.get(osm_id, []):
            levels = _level_values(way.tags)
            area_level = _single_level(area)
            if levels and area_level is not None:
                ok = area_level in levels
            elif _below(area) and not _below(way.tags):
                ok = False
            elif _below(way.tags) and not _below(area):
                sign = _incline_sign(way.tags)
                ok = sign is None or (sign > 0) == is_last  # this end is the upper end
            else:
                ok = True
            fits = fits or ok
        return fits

    def _group_islands(self) -> None:
        """Platform areas sharing an outline are one physical platform: the two faces of an
        island (Rotterdam 'Spoor 6' + 'Spoor 7') or adjacent sections (Amersfoort 5a | 5b).
        Stairs often attach to only one of them."""
        feats = self.g.platforms
        parent = {f.key: f.key for f in feats}

        def find(k: str) -> str:
            while parent[k] != k:
                parent[k] = parent[parent[k]]
                k = parent[k]
            return k

        areas = [f for f in feats if f.area]
        for i, a in enumerate(areas):
            for b in areas[i + 1 :]:
                same_mode = a.mode == b.mode or a.mode is None or b.mode is None
                if same_mode and a.outline & b.outline:
                    parent[find(a.key)] = find(b.key)
        groups: dict[str, set[str]] = {}
        for f in feats:
            groups.setdefault(find(f.key), set()).add(f.key)
        self.g.islands = {f.key: frozenset(groups[find(f.key)]) for f in feats}

    def _attach(
        self, tags: Mapping[str, str], rings: list[list[Point]], outline: set[int], key: str
    ) -> list[int]:
        """Graph nodes standing on an area (on its outline or inside it), on the area's plane.

        Sharing an outline node does not prove a connection: mappers often glue tunnel ways
        to the platform outline above them. So a node attaches only if every flat walkway
        through it is on the area's plane (``level``, else ``layer``/tunnel/bridge). A stair or
        escalator end attaches unless the stair's other end is on the area's plane (then this
        end is the other level); inside the area only when nothing else continues there.
        Lift nodes on or inside the area get a port on the area's level.
        """
        result: list[int] = []
        lo_x = min(x for r in rings for x, _ in r)
        hi_x = max(x for r in rings for x, _ in r)
        lo_y = min(y for r in rings for _, y in r)
        hi_y = max(y for r in rings for _, y in r)
        area_port = _port_key(tags, f"area {key}")
        for gid, (x, y) in list(self.g.xy.items()):
            if not (lo_x - 1 <= x <= hi_x + 1 and lo_y - 1 <= y <= hi_y + 1):
                continue
            osm_id = self.g.osm_node[gid]
            if osm_id in self.elevators:
                continue
            on_outline = osm_id in outline
            if not on_outline and not inside_or_on((x, y), rings):
                continue
            planes = [t for src, t in self.node_planes.get(osm_id, []) if src != key]
            if planes:
                if all(_same_plane(p, tags) for p in planes):
                    result.append(gid)
                continue
            if any(
                _same_plane(t, tags)
                for other in self.vertical_ends.get(osm_id, [])
                for src, t in self.node_planes.get(other, [])
                if src != key
            ):
                continue  # the other end of the stair is on this plane: this end is not
            if osm_id in self.link_nodes:
                result.append(gid)  # an override link ends here: the author meant it
                continue
            if osm_id not in self.vertical_at:
                continue  # mid-flight stair nodes never stand on an area
            if on_outline or (
                self.linear_degree.get(osm_id, 0) == 1 and self._stair_end_fits(osm_id, tags)
            ):
                result.append(gid)
        for osm_id in sorted(self.elevators):
            n = self.d.nodes[osm_id]
            p = self.g.proj.xy(n.lat, n.lon)
            if osm_id in outline or any(len(r) >= 3 and point_in_polygon(p, r) for r in rings):
                result.append(self.gnode(osm_id, area_port))
                result += self._landings(osm_id, tags, key)
        return sorted(set(result))

    def _landings(self, osm_id: int, area: Mapping[str, str], key: str) -> list[int]:
        """Stair and escalator ends at a lift node on an area: the stair arrives on the area
        beside the lift door, as at any other stair end (``_attach``), so its port stands on
        the area instead of being reachable only by a lift ride."""
        out = []
        for way, _ in self.vertical_at.get(osm_id, []):
            other = way.nodes[0] if way.nodes[-1] == osm_id else way.nodes[-1]
            planes = [t for src, t in self.node_planes.get(other, []) if src != key]
            if any(_same_plane(t, area) for t in planes):
                continue  # the stair's other end is on the area's plane: this end is not
            port = self.ports.get(osm_id, {}).get(_port_key(way.tags, f"way {way.id}"))
            if port is not None and self._stair_end_fits(osm_id, area):
                out.append(port)
        return out

    def _connect_area(
        self,
        key: str,
        tags: Mapping[str, str],
        rings: list[list[Point]],
        nodes: list[int],
        feature: PlatformFeature | None,
    ) -> None:
        kind = SegmentKind.PLATFORM if feature is not None else SegmentKind.WALK
        label = feature.label if feature is not None else _way_label(tags)
        src = f"area/{key}"
        osm = self.g.osm_node
        for a in nodes:
            pa = self.g.xy[a]
            others = sorted((math.dist(pa, self.g.xy[b]), b) for b in nodes if b != a)[
                :AREA_LINKS_PER_NODE
            ]
            for dist, b in others:
                if segment_within(pa, self.g.xy[b], rings):
                    flags = self._tracks_crossed(osm[a], osm[b], tags)
                    self.g.add_edge(Edge(a, b, kind, dist, 0.0, label, src, flags))
                    self.g.add_edge(Edge(b, a, kind, dist, 0.0, label, src, flags))

    # overrides --------------------------------------------------------------------------
    def _add_links(self) -> None:
        for i, link in enumerate(self.ov.links):
            missing = [n for n in (link.from_id, link.to_id) if n not in self.d.nodes]
            if missing:
                raise ValueError(f"override link {i}: node(s) {missing} not in the OSM clip")
            u = self._link_node(link.from_id)
            v = self._link_node(link.to_id)
            self.link_nodes.update((link.from_id, link.to_id))
            length = (
                link.length_m if link.length_m is not None else self._dist(link.from_id, link.to_id)
            )
            label = link.label or str(link.kind.value)
            flags = frozenset(link.safety_flags)
            src = f"link/{i}"
            self.g.add_edge(Edge(u, v, link.kind, length, link.rise_m, label, src, flags, True))
            if not link.one_way:
                self.g.add_edge(
                    Edge(v, u, link.kind, length, -link.rise_m, label, src, flags, True)
                )

    def _link_node(self, osm_id: int) -> int:
        if self.ports.get(osm_id):
            return sorted(self.ports[osm_id].values())[0]
        return self.gnode(osm_id, "link")


def build_graph(
    data: OsmData,
    origin: tuple[float, float],
    overrides: StationOverrides | None = None,
) -> PedestrianGraph:
    """Build the pedestrian graph of a clip. ``origin`` (lat, lon) anchors the local metres."""
    ov = overrides if overrides is not None else empty_overrides("unknown")
    return _Builder(data, ov, origin).build()
