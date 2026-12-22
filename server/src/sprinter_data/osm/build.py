"""Build one StationArtefact per complex from its OSM clip.

Steps per complex:
1. pedestrian graph of the clip (``graph.py``), with the complex's overrides applied;
2. GTFS platform -> OSM platform(s): rail by ``platform_code`` vs OSM ``ref`` (sections and
   island refs handled in ``refs.py``); every other stop (metro, tram and bus stops, which
   mostly have no GTFS code) takes an OSM platform whose modes include its own (light rail
   serves metro and tram): the one whose ref is its code, else the nearest (and the artefact
   notes say so for a stop without a code), then the ``platform-ambiguous`` gate;
3. each rail platform's NS stop boards (``boards.py``);
4. for every ordered platform pair but two bus stops (``quality.routes_pair``), up to four
   candidate paths (``paths.py``), sanity-checked, then, unless either platform is a bus stop
   (``quality.group_paths_for``), the per-group candidates (``_group_paths``) after them;
5. the plausibility gates (decision D29): a rail platform matched far from its GTFS stop, a
   path that detours far beyond the straight line, a pair whose best running path is too slow
   for a change inside one station (or, with a tram or bus stop, between a station and its
   street-level stops). What a gate rejects is left to the engine's heuristic and recorded as
   one ``gate`` note per item (``gate_note`` / ``parse_gate_note``);
6. ``data/stations/<complex_id with ':' -> '_'>.json``, then the readable tables
   (``tables.py``: ``transfer-times.csv``, ``coverage.csv`` and ``stop-boards.csv``) from
   every artefact there.

Positions along a platform (access points, stop boards, where a path leaves or reaches it)
are distances along the principal axis of its matched OSM platforms (``geo.PlatformAxis``),
from where their outline starts along it; ``axis_start`` / ``axis_end`` are the axis' ends.
``[0, length_m]`` is the extent of those OSM platforms, where the platform's trains stand. A
position before 0 is negative, and one beyond ``length_m`` is above it: a point on another area
of the platform's island beyond its ends (a section, the head of a terminus), which is part of
the platform when no track lies between it and the platform (``platform_nodes``).

Without ``--stations`` every target of the targets file (``targets.read_targets``) is built,
and artefacts of complexes that are no longer targets are removed.

Usage:
    uv run python -m sprinter_data.osm.build [--stations rtd,ut] [--fixture tt2027_20261214]
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import os
import sys
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from sprinter_contracts.common import Mode
from sprinter_contracts.station import (
    AccessPoint,
    AccessPointKind,
    Coverage,
    GeometrySource,
    GeoPoint,
    PathFeatures,
    PathSegment,
    PlatformPair,
    SafetyFlag,
    SegmentKind,
    StationArtefact,
    StationPlatform,
    StopBoard,
)
from sprinter_engine.transfer.paths import path_times

from ..verify.load import load_station_artefacts
from .boards import RailPlatform, TrackMap, station_boards, track_map
from .download import DEFAULT_DIR, PBF_NAME, DownloadError, OsmSource
from .extract import DEFAULT_CLIP_DIR, ensure_clips
from .geo import PlatformAxis, Point, distance_m, nearest_on_segment, point_in_polygon
from .graph import PedestrianGraph, PlatformFeature, build_graph
from .model import OsmData, load_osm
from .overrides import StationOverrides, empty_overrides, load_overrides
from .paths import FoundPath, PathFinder, features
from .quality import (
    GATE_AMBIGUOUS_M,
    GATE_PLATFORM_M,
    MAX_LIFTS,
    MAX_PATH_M,
    PROFILES,
    RUNNING,
    Gate,
    Mark,
    best_path,
    detour_limit_m,
    flags,
    gate_note,
    group_paths_for,
    routed_pair_count,
    routes_pair,
    running_limit_s,
    running_s_without_lifts,
    usable_paths,
)
from .refs import match_quality
from .tables import write_tables
from .targets import (
    REPO_ROOT,
    TARGETS_FILE,
    GtfsPlatform,
    TargetComplex,
    choose_targets,
    known_position,
    parse_stations,
    target_codes,
)

# Bump when the output for the same inputs changes.
BUILDER_VERSION = "osm-6"
ON_PLATFORM_DEFAULT_M = 20.0  # docs/transfer-model.md HEURISTIC_ON_PLATFORM_M; nothing measured
SAME_PLATFORM_MIN_M = 10.0  # as the engine's heuristic for the same physical platform
RAIL_MATCH_M = 300.0
NEAREST_MATCH_M = 150.0
"""A stop that is not matched by rail ref takes an OSM platform within this distance whose
modes (``PlatformFeature.modes``) include the stop's mode."""
ACCESS_GROUP_M = 15.0
"""Access points of a platform within this distance of each other along it form one group."""
GROUP_SLACK_S = 120.0
"""A per-group path slower than the pair's best by more than this for every default profile
is left out."""
STATIONS_DIR = REPO_ROOT / "data" / "stations"
OVERRIDES_DIR = STATIONS_DIR / "overrides"
ATTRIBUTION = (
    "Map data © OpenStreetMap contributors, ODbL 1.0 (https://www.openstreetmap.org/copyright). "
    "This artefact is a derived database of OpenStreetMap."
)


@dataclass
class PlatformMatch:
    platform: GtfsPlatform
    features: list[PlatformFeature]
    how: str
    island: list[PlatformFeature] = field(default_factory=list)
    distance_m: float | None = None  # GTFS stop -> nearest matched OSM platform
    gate: tuple[Gate, str] | None = None  # (rule, note) when a gate rejected the match
    axis: PlatformAxis | None = None  # of the matched OSM platforms (``features``)
    access_groups: list[frozenset[int]] = field(default_factory=list)  # graph nodes, by position
    on: set[int] | None = None  # ``platform_nodes``, once computed

    @property
    def nodes(self) -> set[int]:
        """Graph nodes on the platform (``platform_nodes``); before that is computed, every
        node of its island."""
        if self.on is not None:
            return self.on
        return {n for f in (self.island or self.features) for n in f.nodes}

    @property
    def island_keys(self) -> set[str]:
        return {f.key for f in (self.island or self.features)}

    @property
    def mapped(self) -> bool:
        return bool(self.features)


@dataclass
class StationReport:
    target: TargetComplex
    artefact: StationArtefact
    matches: list[PlatformMatch]
    missing_pairs: list[tuple[str, str]]
    rejected_paths: list[str]
    graph: PedestrianGraph
    found: dict[tuple[str, str], list[FoundPath]] = field(default_factory=dict)
    gates: list[tuple[Gate, tuple[str, ...]]] = field(default_factory=list)
    seconds: float = 0.0  # build time


# --- platform matching -----------------------------------------------------------------------


def match_platforms(
    target: TargetComplex, g: PedestrianGraph, ov: StationOverrides
) -> list[PlatformMatch]:
    by_key = {f.key: f for f in g.platforms}
    forced = {p.gtfs: p for p in ov.platforms}
    result: list[PlatformMatch] = []
    by_proximity: dict[str, list[tuple[float, str]]] = {}  # stop -> (distance, OSM platform)
    for p in target.platforms:
        here = g.proj.xy(p.lat, p.lon)
        po = forced.get(p.platform_id) or (forced.get(p.code) if p.code else None)
        if po is not None:
            if po.unmapped:
                result.append(PlatformMatch(p, [], "unmapped (override)"))
                continue
            missing = [k for k in po.osm if k not in by_key]
            if missing:
                raise ValueError(
                    f"{target.complex_id}: override for platform {po.gtfs!r} names {missing}, "
                    "which are not OSM platforms in the clip"
                )
            result.append(PlatformMatch(p, [by_key[k] for k in po.osm], "override"))
            continue
        if not known_position(p.lat, p.lon):
            result.append(PlatformMatch(p, [], "unmapped: GTFS gives no position for this stop"))
            continue
        if p.mode == Mode.RAIL and p.code:
            scored = [
                (match_quality(p.code, f.tokens), f)
                for f in g.platforms
                if f.mode in (Mode.RAIL, None) and f.distance_m(here) <= RAIL_MATCH_M
            ]
            best = max((q for q, _ in scored), default=0)
            if best == 0:
                result.append(PlatformMatch(p, [], f"unmapped: no OSM platform with ref {p.code}"))
                continue
            how = {3: "ref", 2: "ref (OSM sections)", 1: "ref (GTFS section of OSM platform)"}
            chosen = sorted((f for q, f in scored if q == best), key=lambda f: f.key)
            d = min(f.distance_m(here) for f in chosen)
            if d > GATE_PLATFORM_M:
                osm_keys = ", ".join(f.key for f in chosen)
                note = gate_note(
                    Gate.PLATFORM_FAR,
                    p.label,
                    f"OSM platform {osm_keys} with ref {p.code} is {d:.0f} m from the GTFS stop "
                    f"(limit {GATE_PLATFORM_M:.0f} m); its pairs use the engine's heuristic",
                    [p.platform_id],
                )
                how_far = f"gate: ref {p.code} {d:.0f} m away"
                result.append(PlatformMatch(p, [], how_far, [], d, (Gate.PLATFORM_FAR, note)))
                continue
            result.append(PlatformMatch(p, chosen, how[best], distance_m=d))
            continue
        near = sorted(
            (f.distance_m(here), f.key, f)
            for f in g.platforms
            if p.mode in f.modes and f.distance_m(here) <= NEAREST_MATCH_M
        )
        if not near:
            result.append(
                PlatformMatch(
                    p,
                    [],
                    f"unmapped: no OSM {p.mode.value} platform within {NEAREST_MATCH_M:.0f} m",
                )
            )
            continue
        named = [x for x in near if p.code and match_quality(p.code, x[2].tokens) == 3]
        if named:
            d, _, f = named[0]
            result.append(
                PlatformMatch(p, [f], f"ref {p.code}, {p.mode.value} ({d:.0f} m)", distance_m=d)
            )
            continue
        d, _, f = near[0]
        result.append(
            PlatformMatch(p, [f], f"nearest {p.mode.value} platform ({d:.0f} m)", distance_m=d)
        )
        by_proximity[p.platform_id] = [(dist, key) for dist, key, _ in near]
    for m in result:
        keys = sorted({k for f in m.features for k in g.islands.get(f.key, {f.key})})
        m.island = [by_key[k] for k in keys]
    return _ambiguous(result, by_proximity, g)


def _ambiguous(
    matches: list[PlatformMatch],
    by_proximity: dict[str, list[tuple[float, str]]],
    g: PedestrianGraph,
) -> list[PlatformMatch]:
    """The ``platform-ambiguous`` gate. Several stops matched by proximity to one platform are
    either on that platform (an island) or on platforms GTFS cannot tell apart (side
    platforms, stops at one coordinate). The match is ambiguous when another OSM platform of
    the mode, matched by no stop, lies within ``GATE_AMBIGUOUS_M`` of being as near.

    Bus stops and the other stops are gated apart: bus stops form their own groups, and a
    platform counts as matched for them only when a bus stop is matched to it (for the others,
    when another stop is). Buses share platforms with trams, so the verdict on a station's
    train, metro and tram stops does not depend on its bus stops."""

    def bus(m: PlatformMatch) -> bool:
        return m.platform.mode == Mode.BUS

    used = {
        kind: {k for m in matches for k in m.island_keys if m.mapped and bus(m) == kind}
        for kind in (False, True)
    }
    groups: dict[tuple[frozenset[str], bool], list[PlatformMatch]] = {}
    for m in matches:
        if m.mapped and m.platform.platform_id in by_proximity:
            groups.setdefault((frozenset(m.island_keys), bus(m)), []).append(m)
    for (keys, kind), group in groups.items():
        if len(group) < 2:
            continue
        rivals = sorted(
            {
                (dist, key)
                for m in group
                for dist, key in by_proximity[m.platform.platform_id]
                if key not in used[kind]
                and dist <= (m.distance_m or 0.0) + GATE_AMBIGUOUS_M
                and not keys & g.islands.get(key, frozenset({key}))
            }
        )
        if not rivals:
            continue
        stops = ", ".join(m.platform.label for m in group)
        shared = ", ".join(sorted(keys))
        rival = ", ".join(sorted({key for _, key in rivals}))
        for m in group:
            note = gate_note(
                Gate.PLATFORM_AMBIGUOUS,
                m.platform.label,
                f"GTFS stops {stops} are all nearest to OSM platform {shared}; OSM platform "
                f"{rival}, matched to no {'bus stop' if kind else 'stop'}, is at most "
                f"{GATE_AMBIGUOUS_M:.0f} m farther "
                "from one of them. Which stop is on which platform is unclear, so its pairs "
                "use the engine's heuristic",
                [m.platform.platform_id],
            )
            m.features, m.island, m.gate = [], [], (Gate.PLATFORM_AMBIGUOUS, note)
            m.how = f"gate: ambiguous between {shared} and {rival}"
    return matches


# --- artefact pieces -------------------------------------------------------------------------


_ACCESS_KINDS = (
    (SegmentKind.ESCALATOR, AccessPointKind.ESCALATOR),
    (SegmentKind.STAIRS, AccessPointKind.STAIRS),
    (SegmentKind.LIFT, AccessPointKind.LIFT),
)


def access_kind(edges: set[SegmentKind]) -> AccessPointKind:
    """How an access point leaves or reaches its platform, from the kinds of its edges that do:
    escalator, stairs or lift when one of them does (in that order), else walk."""
    for segment, kind in _ACCESS_KINDS:
        if segment in edges:
            return kind
    return AccessPointKind.WALK


def platform_nodes(g: PedestrianGraph, tracks: TrackMap, m: PlatformMatch) -> set[int]:
    """The graph nodes that stand on the platform: those on its own OSM platforms, and those
    on the other areas of its island from which the straight line to its own OSM platforms
    crosses no track (on their plane). Areas join an island when they share outline nodes, so
    an island can hold areas beyond the platform's ends (a section, the head of a terminus
    beyond the buffer stops) and, through such an area, another platform across the tracks;
    nodes on that other platform are not this platform's."""
    own = {n for f in m.features for n in f.nodes}
    out = set(own)
    for f in m.island:
        for n in f.nodes - own:
            if n in out:
                continue
            p = g.xy[n]
            near = min(
                (_nearest_point(f_own, p) for f_own in m.features),
                key=lambda q: math.dist(p, q[0]),
            )
            if near[1] or not tracks.crosses(p, near[0], near[2]):
                out.add(n)
    return out


def _nearest_point(f: PlatformFeature, p: Point) -> tuple[Point, bool, Mapping[str, str]]:
    """The point of ``f``'s outline (or line) nearest ``p``, whether ``p`` lies inside the
    area, and ``f``'s tags."""
    if f.area and f.rings:
        if any(len(r) >= 3 and point_in_polygon(p, r) for r in f.rings):
            return p, True, f.tags
        edges = [(r[i], r[(i + 1) % len(r)]) for r in f.rings for i in range(len(r))]
    else:
        edges = list(itertools.pairwise(f.points)) or [(f.points[0], f.points[0])]
    best = min((nearest_on_segment(p, a, b) for a, b in edges), key=lambda q: math.dist(p, q))
    return best, False, f.tags


def position_m(m: PlatformMatch, g: PedestrianGraph, node: int) -> float | None:
    """A graph node's distance along the platform's axis: negative before position 0, above
    ``length_m`` beyond the platform's end; None without a matched OSM platform."""
    if m.axis is None:
        return None
    return round(m.axis.position(g.xy[node]) + 0.0, 1)


def _access_points(g: PedestrianGraph, m: PlatformMatch) -> list[tuple[int, AccessPoint]]:
    """(graph node, access point) of every node on the platform (``platform_nodes``) where an
    edge leaves or reaches it (the top of an up escalator only reaches it), or that a stair,
    escalator or lift edge touches; by position, unclamped (``position_m``)."""
    if m.axis is None:
        return []
    on = m.nodes
    touching: dict[int, set[SegmentKind]] = {}
    for e in g.edges():
        if (e.u in on) == (e.v in on) and (
            e.u not in on or e.kind in (SegmentKind.PLATFORM, SegmentKind.WALK)
        ):
            continue
        for n in (e.u, e.v):
            if n in on:
                touching.setdefault(n, set()).add(e.kind)
    aps: list[tuple[int, AccessPoint]] = []
    for n in sorted(touching):
        lat, lon = g.latlon[n]
        osm = g.osm_node[n]
        ident = f"node/{osm}" if n == osm else f"node/{osm}@{g.level.get(n) or 'port'}"
        aps.append(
            (
                n,
                AccessPoint(
                    id=ident,
                    position_m=round(m.axis.position(g.xy[n]) + 0.0, 1),  # = position_m()
                    lat=round(lat, 7),
                    lon=round(lon, 7),
                    level=g.level.get(n),
                    kind=access_kind(touching[n]),
                ),
            )
        )
    aps.sort(key=lambda x: (x[1].position_m, x[1].id))
    return aps


def access_groups(aps: Sequence[tuple[int, AccessPoint]]) -> list[frozenset[int]]:
    """Access points (sorted by position) within ``ACCESS_GROUP_M`` of the previous one along
    the platform form one group."""
    groups: list[list[int]] = []
    last = -math.inf
    for n, ap in aps:
        if groups and ap.position_m - last <= ACCESS_GROUP_M:
            groups[-1].append(n)
        else:
            groups.append([n])
        last = ap.position_m
    return [frozenset(grp) for grp in groups]


def _axis_ends(g: PedestrianGraph, axis: PlatformAxis) -> tuple[GeoPoint, GeoPoint]:
    def at(position: float) -> GeoPoint:
        lat, lon = g.proj.latlon(axis.point(position))
        return GeoPoint(lat=round(lat, 7), lon=round(lon, 7))

    return at(0.0), at(axis.length)


def stop_boards(tracks: TrackMap, matches: Sequence[PlatformMatch]) -> dict[str, list[StopBoard]]:
    """GTFS platform id -> its stop boards, for the rail platforms with a code and an axis."""
    ids: list[str] = []
    platforms: list[RailPlatform] = []
    for m in matches:
        code, axis = m.platform.code, m.axis
        if m.platform.mode != Mode.RAIL or not code or axis is None or axis.hi <= axis.lo:
            continue
        keys = {f.key for f in m.features}
        others = [f for f in m.island if f.key not in keys]
        ids.append(m.platform.platform_id)
        platforms.append(RailPlatform(code, m.features, others, axis))
    return dict(zip(ids, station_boards(tracks, platforms), strict=True))


def _platform(g: PedestrianGraph, m: PlatformMatch, boards: list[StopBoard]) -> StationPlatform:
    """The artefact's platform; sets the match's access groups."""
    aps = _access_points(g, m)
    m.access_groups = access_groups(aps)
    axis = m.axis
    length = round(axis.length, 1) if axis is not None and axis.hi > axis.lo else None
    ends = _axis_ends(g, axis) if axis is not None and length is not None else (None, None)
    return StationPlatform(
        platform_id=m.platform.platform_id,
        code=m.platform.code,
        mode=m.platform.mode,
        length_m=length,
        access_points=[ap for _, ap in aps],
        axis_start=ends[0],
        axis_end=ends[1],
        stop_boards=boards,
    )


def same_physical_platform(a: PlatformMatch, b: PlatformMatch) -> str | None:
    """A label when A and B stand on one physical platform: the same OSM platform, or areas
    of one island (two faces, or adjacent sections sharing an outline)."""
    kb = {f.key for f in b.features}
    for fa in a.features:
        if fa.key in kb:
            return fa.label
    if a.island_keys & b.island_keys:
        labels = sorted({f.label for f in [*a.features, *b.features]})
        return f"{' / '.join(labels)}, one island"
    return None


def same_platform_path(a: GtfsPlatform, b: GtfsPlatform, label: str) -> PathFeatures:
    d = max(SAME_PLATFORM_MIN_M, distance_m(a.lat, a.lon, b.lat, b.lon))
    return PathFeatures(
        horizontal_m=round(d, 1),
        stairs_up_rise_m=0,
        stairs_down_rise_m=0,
        geometry=GeometrySource.OSM,
        segments=[
            PathSegment(
                kind=SegmentKind.PLATFORM,
                length_m=round(d, 1),
                rise_m=0,
                label=f"same platform ({label}): along/across it, GTFS stop distance",
            )
        ],
    )


def _sane(g: PedestrianGraph, p: FoundPath) -> str | None:
    length = p.planar_length_m
    if length > MAX_PATH_M:
        return f"{length:.0f} m > {MAX_PATH_M:.0f} m"
    lifts = sum(1 for e in p.edges if e.kind == SegmentKind.LIFT)
    if lifts > MAX_LIFTS:
        return f"{lifts} lift rides > {MAX_LIFTS}"
    straight = math.dist(g.xy[p.start], g.xy[p.end])
    if length + 1.0 < straight:
        return f"{length:.0f} m shorter than the straight line {straight:.0f} m"
    return None


def _detour(g: PedestrianGraph, p: FoundPath) -> str | None:
    """The ``detour`` gate: a path far longer than the straight line between its end points."""
    length = p.planar_length_m
    straight = math.dist(g.xy[p.start], g.xy[p.end])
    limit = detour_limit_m(straight)
    if length > limit:
        return f"{length:.0f} m path for a {straight:.0f} m straight line (limit {limit:.0f} m)"
    return None


@dataclass
class _Routed:
    paths: list[PathFeatures]
    found: list[FoundPath] | None = None  # None: no search (same platform, or not connected)
    gate: tuple[Gate, str] | None = None
    dropped: list[str] = field(default_factory=list)  # candidates removed, with the rule


def _route_pair(
    g: PedestrianGraph, finder: PathFinder, a: PlatformMatch, b: PlatformMatch
) -> _Routed:
    same = same_physical_platform(a, b)
    if same is not None:
        return _Routed([same_platform_path(a.platform, b.platform, same)])
    if not (a.nodes and b.nodes):
        return _Routed([])
    found: list[FoundPath] = []
    removed: list[tuple[Gate, str, FoundPath]] = []
    for p in finder.candidates(a.nodes, b.nodes):
        problem = _sane(g, p)
        if problem:
            removed.append((Gate.SANITY, problem, p))
            continue
        problem = _detour(g, p)
        if problem:
            removed.append((Gate.DETOUR, problem, p))
            continue
        found.append(p)
    paths: list[PathFeatures] = []
    for p in found:
        f = _features(g, a, b, p)
        if f not in paths:
            paths.append(f)
    dropped = [f"{rule.value}: {detail}" for rule, detail, _ in removed]
    if not paths:
        if not removed:
            return _Routed([], found, None, dropped)
        # report the rule that removed the running profile's path, else the first
        rule, detail, _ = next((r for r in removed if RUNNING.id in r[2].profile_ids), removed[0])
        return _Routed([], found, (rule, detail), dropped)
    seconds = running_s_without_lifts(best_path(paths, RUNNING))
    limit = running_limit_s(a.platform.mode, b.platform.mode)
    if seconds > limit:
        detail = f"best running path takes {seconds:.0f} s without lift rides (limit {limit:.0f} s)"
        return _Routed([], found, (Gate.SLOW, detail), dropped)
    if not group_paths_for(a.platform.mode, b.platform.mode):
        return _Routed(paths, found, None, dropped)
    return _Routed([*paths, *_group_paths(g, finder, a, b, paths, found)], found, None, dropped)


def _features(g: PedestrianGraph, a: PlatformMatch, b: PlatformMatch, p: FoundPath) -> PathFeatures:
    return features(p.edges, position_m(a, g, p.start), position_m(b, g, p.end))


def _seconds(path: PathFeatures) -> tuple[float, ...]:
    """pathTime of each default profile, as the engine computes it."""
    return tuple(sum(path_times(path, profile)) for profile in PROFILES)


def _dominates(
    d: PathFeatures, d_s: Sequence[float], c: PathFeatures, c_s: Sequence[float]
) -> bool:
    """From any door on A to any door on B, path ``d`` is no slower than ``c`` for every
    default profile: its path time plus the walk along both platforms between their ends is
    at most ``c``'s path time (``d_s``, ``c_s``: path times per default profile)."""
    d_from, d_to, c_from, c_to = (
        d.from_position_m,
        d.to_position_m,
        c.from_position_m,
        c.to_position_m,
    )
    if d_from is None or d_to is None or c_from is None or c_to is None:
        return False
    gap = abs(d_from - c_from) + abs(d_to - c_to)
    return all(
        ds + gap / profile.flat_pace_mps <= cs
        for ds, cs, profile in zip(d_s, c_s, PROFILES, strict=True)
    )


def _group_paths(
    g: PedestrianGraph,
    finder: PathFinder,
    a: PlatformMatch,
    b: PlatformMatch,
    paths: Sequence[PathFeatures],
    found: Sequence[FoundPath],
) -> list[PathFeatures]:
    """The fastest path of each default profile from each access group of A
    (``PathFinder.from_groups``), after the pair's own candidates. A path is left out when:

    - a pair candidate has the same edges or features;
    - it fails the sanity or detour check;
    - it is slower than the pair's best by more than ``GROUP_SLACK_S`` for every default
      profile;
    - it is faster than the pair's best for a default profile (possible only through
      rounding), so each default profile keeps the path it has without them;
    - another kept path is no slower from any door (``_dominates``).

    Paths with a lift ride count only when the pair's candidates need one too (the engine's
    lift policy)."""
    if len(a.access_groups) < 2:
        return []
    lifts = all(p.lifts for p in paths)
    best = [sum(path_times(best_path(paths, profile), profile)) for profile in PROFILES]
    known = {tuple((e.u, e.v, e.source) for e in p.edges) for p in found}
    pair = [(p, _seconds(p)) for p in paths]
    out: list[tuple[PathFeatures, tuple[float, ...]]] = []
    for p in finder.from_groups(a.access_groups, a.nodes, b.nodes, lifts=lifts):
        if tuple((e.u, e.v, e.source) for e in p.edges) in known or _sane(g, p) or _detour(g, p):
            continue
        f = _features(g, a, b, p)
        if f in paths or any(f == x for x, _ in out):
            continue
        seconds = _seconds(f)
        if any(s < x for s, x in zip(seconds, best, strict=True)):
            continue
        if all(s - x > GROUP_SLACK_S for s, x in zip(seconds, best, strict=True)):
            continue
        if any(_dominates(d, d_s, f, seconds) for d, d_s in [*pair, *out]):
            continue
        out = [(x, x_s) for x, x_s in out if not _dominates(f, seconds, x, x_s)]
        out.append((f, seconds))
    return [f for f, _ in out]


def build_station(
    target: TargetComplex,
    data: OsmData,
    *,
    source: OsmSource | None,
    overrides: StationOverrides | None = None,
) -> StationReport:
    started = time.perf_counter()
    ov = overrides if overrides is not None else empty_overrides(target.complex_id)
    g = build_graph(data, (target.lat, target.lon), ov)
    matches = match_platforms(target, g, ov)
    finder = PathFinder(g)
    tracks = track_map(data, g.proj)
    for m in matches:
        if m.features:
            m.axis = PlatformAxis.of([p for f in m.features for p in f.points])
            m.on = platform_nodes(g, tracks, m)
    boards = stop_boards(tracks, matches)
    platforms = [_platform(g, m, boards.get(m.platform.platform_id, [])) for m in matches]

    pairs: list[PlatformPair] = []
    missing: list[tuple[str, str]] = []
    rejected: list[str] = []
    gates: list[tuple[Gate, tuple[str, ...]]] = []
    gate_notes: list[str] = []
    found_all: dict[tuple[str, str], list[FoundPath]] = {}
    for m in matches:
        if m.gate is not None:
            gates.append((m.gate[0], (m.platform.platform_id,)))
            gate_notes.append(m.gate[1])
    mapped = [m for m in matches if m.mapped]
    for a in mapped:
        for b in mapped:
            if a is b or not routes_pair(a.platform.mode, b.platform.mode):
                continue
            pid = (a.platform.platform_id, b.platform.platform_id)
            what = f"{a.platform.label} -> {b.platform.label}"
            routed = _route_pair(g, finder, a, b)
            rejected += [f"{what}: {x}" for x in routed.dropped]
            if routed.found is not None:
                found_all[pid] = routed.found
            if routed.paths:
                pairs.append(
                    PlatformPair(from_platform_id=pid[0], to_platform_id=pid[1], paths=routed.paths)
                )
                continue
            missing.append(pid)
            if routed.gate is not None:
                rule, detail = routed.gate
                gates.append((rule, pid))
                gate_notes.append(
                    gate_note(rule, what, f"{detail}; the engine uses its heuristic", pid)
                )
    for m in matches:
        if not m.mapped:
            for other in matches:
                if other is not m and routes_pair(m.platform.mode, other.platform.mode):
                    missing.append((m.platform.platform_id, other.platform.platform_id))
                    missing.append((other.platform.platform_id, m.platform.platform_id))
    missing = sorted(set(missing))

    unmapped = sorted(m.platform.platform_id for m in matches if not m.mapped)
    if not pairs:
        coverage = Coverage.HEURISTIC
    elif missing or unmapped:
        coverage = Coverage.OSM_PARTIAL
    else:
        coverage = Coverage.OSM_ROUTED
    gated = {ids for _, ids in gates if len(ids) == 2}
    gated_platforms = {ids[0] for _, ids in gates if len(ids) == 1}
    gated |= {x for x in missing if gated_platforms & set(x)}  # explained by their gate note
    notes = [
        ATTRIBUTION,
        *_notes(matches, [x for x in missing if x not in gated], rejected),
        *_flag_notes(matches, pairs),
        *gate_notes,
        *ov.notes,
    ]
    artefact = StationArtefact(
        complex_id=target.complex_id,
        name=target.name,
        coverage=coverage,
        osm_timestamp=source.osm_timestamp if source else None,
        source_sha256=source.sha256 if source else None,
        builder_version=BUILDER_VERSION,
        on_platform_default_m=(
            ov.on_platform_default_m
            if ov.on_platform_default_m is not None
            else ON_PLATFORM_DEFAULT_M
        ),
        platforms=platforms,
        pairs=pairs,
        unmapped_platforms=unmapped,
        notes=notes,
    )
    return StationReport(
        target,
        artefact,
        matches,
        missing,
        rejected,
        g,
        found_all,
        gates,
        time.perf_counter() - started,
    )


def _pair_list(labels: dict[str, str], ids: Sequence[tuple[str, str]], limit: int = 12) -> str:
    shown = ", ".join(f"{labels[a]}->{labels[b]}" for a, b in ids[:limit])
    more = f" (+{len(ids) - limit} more)" if len(ids) > limit else ""
    return f"{shown}{more}"


def _notes(
    matches: Sequence[PlatformMatch],
    missing: Sequence[tuple[str, str]],
    rejected: Sequence[str],
) -> list[str]:
    notes = []
    for m in matches:
        if m.platform.code is None and m.mapped:
            notes.append(
                f"{m.platform.label}: GTFS has no platform code for {m.platform.mode.value}; "
                "matched by mode and "
                f"proximity to {', '.join(f.key for f in m.features)} ({m.how})."
            )
        elif not m.mapped and m.gate is None:
            notes.append(f"{m.platform.label}: {m.how}.")
        elif m.mapped and not m.nodes:
            notes.append(
                f"{m.platform.label}: OSM platform {', '.join(f.key for f in m.features)} is not "
                "connected to any mapped pedestrian way."
            )
    if missing:
        labels = {m.platform.platform_id: m.platform.label for m in matches}
        notes.append(
            f"{len(missing)} ordered platform pairs have no OSM path; the engine uses its "
            f"heuristic for them: {_pair_list(labels, missing)}."
        )
    if rejected:
        notes.append(
            f"{len(rejected)} candidate paths failed the sanity or detour checks and were dropped."
        )
    return notes


def _flag_notes(matches: Sequence[PlatformMatch], pairs: Sequence[PlatformPair]) -> list[str]:
    """What the running profile's best path of each routed pair rests on (kept, but flagged)."""
    labels = {m.platform.platform_id: m.platform.label for m in matches}
    by_flag: dict[str, list[tuple[str, str]]] = {}
    for pair in pairs:
        best = best_path(pair.paths, RUNNING)
        pid = (pair.from_platform_id, pair.to_platform_id)
        for flag in flags(best):
            by_flag.setdefault(flag, []).append(pid)
    texts = {
        Mark.LIFT_ONLY: "pairs are only connected by a lift in OSM (risk unknown)",
        SafetyFlag.LEVEL_CROSSING: (
            "pairs' best running path crosses train tracks at a level crossing (legal; flagged, "
            "and a change over it has an unknown chance, decision M21)"
        ),
        SafetyFlag.TRAM_TRACKS: (
            "pairs' best running path crosses tram tracks (legal; flagged, decision M21)"
        ),
        Mark.RISE_ESTIMATED: (
            "pairs' best running path has a stair or escalator rise estimated from mapped length "
            "(no step_count or levels in OSM); see segment labels"
        ),
        Mark.DIRECTION_UNKNOWN: (
            "pairs' best running path has stairs or an escalator whose direction OSM does not "
            "give; see segment labels"
        ),
    }
    notes = []
    for key, text in texts.items():
        ids = sorted(by_flag.get(str(key), []))
        if ids:
            notes.append(f"{len(ids)} {text}: {_pair_list(labels, ids)}.")
    return notes


def artefact_path(out_dir: Path, complex_id: str) -> Path:
    return out_dir / f"{complex_id.replace(':', '_')}.json"


def dumps_artefact(artefact: StationArtefact) -> str:
    """JSON with one platform / pair / note per line: compact, yet diffs stay per pair."""
    data = artefact.model_dump(mode="json")

    def one(v: object) -> str:
        return json.dumps(v, ensure_ascii=False, separators=(",", ":"))

    lines = []
    for key, value in data.items():
        if isinstance(value, list) and value:
            items = ",\n".join(f"  {one(v)}" for v in value)
            lines.append(f" {one(key)}: [\n{items}\n ]")
        else:
            lines.append(f" {one(key)}: {one(value)}")
    return "{\n" + ",\n".join(lines) + "\n}\n"


def write_artefact(artefact: StationArtefact, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = artefact_path(out_dir, artefact.complex_id)
    path.write_text(dumps_artefact(artefact), encoding="utf-8")
    return path


def overrides_for(target: TargetComplex, overrides_dir: Path = OVERRIDES_DIR) -> StationOverrides:
    return load_overrides(overrides_dir / f"{target.file_stem}.yaml", target.complex_id)


def summary_line(r: StationReport) -> str:
    a = r.artefact
    n = len(a.platforms)
    gates = Counter(rule.value for rule, _ in r.gates)
    gated = ", ".join(f"{k} {v}" for k, v in sorted(gates.items())) or "none"
    routable = routed_pair_count([p.mode for p in a.platforms])
    return (
        f"{a.name} ({a.complex_id}): {a.coverage.value}; platforms {n - len(a.unmapped_platforms)}"
        f"/{n} mapped; pairs {len(a.pairs)}/{routable} routed; "
        f"{len(r.rejected_paths)} paths rejected; gates: {gated}"
    )


@dataclass(frozen=True)
class _Built:
    complex_id: str
    text: str  # the artefact JSON
    summary: str
    gates: tuple[tuple[str, int], ...]  # rule, items
    lift_only: int


def _build_one(job: tuple[TargetComplex, Path, OsmSource, Path]) -> _Built:
    """One station, in a worker process: returns only what the main process writes."""
    target, clip, source, overrides_dir = job
    report = build_station(
        target, load_osm(clip), source=source, overrides=overrides_for(target, overrides_dir)
    )
    a = report.artefact
    return _Built(
        complex_id=a.complex_id,
        text=dumps_artefact(a),
        summary=summary_line(report),
        gates=tuple(sorted(Counter(rule.value for rule, _ in report.gates).items())),
        lift_only=sum(1 for p in a.pairs if all(x.lifts for x in usable_paths(p.paths))),
    )


def _report(built: Sequence[_Built], seconds: float) -> list[str]:
    artefacts = [StationArtefact.model_validate_json(b.text) for b in built]
    by_cov = Counter(a.coverage.value for a in artefacts)
    pairs = sum(routed_pair_count([p.mode for p in a.platforms]) for a in artefacts)
    routed = sum(len(a.pairs) for a in artefacts)
    gates: Counter[str] = Counter()
    for b in built:
        for rule, n in b.gates:
            gates[rule] += n
    return [
        f"stations: {len(built)} built in {seconds:.0f} s; "
        + ", ".join(f"{c.value} {by_cov.get(c.value, 0)}" for c in Coverage),
        f"pairs: {routed} of {pairs} have OSM paths",
        "gates: " + (", ".join(f"{k} {v}" for k, v in sorted(gates.items())) or "none"),
        f"lift-only pairs: {sum(b.lift_only for b in built)}",
    ]


def _remove_stale(out_dir: Path, keep: set[str]) -> list[Path]:
    """Artefacts of complexes that are no longer targets (a full build only)."""
    stale = [p for p in sorted(out_dir.glob("*.json")) if p.stem not in keep]
    for p in stale:
        p.unlink()
    return stale


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build station artefacts from OSM.")
    parser.add_argument(
        "--stations", default="", help="IFF codes or complex ids; default: every target"
    )
    parser.add_argument("--targets", type=Path, default=TARGETS_FILE, help="targets file")
    parser.add_argument(
        "--fixture", default=None, help="take the targets from this fixture's snapshot instead"
    )
    parser.add_argument("--pbf", type=Path, default=DEFAULT_DIR / PBF_NAME)
    parser.add_argument("--clips", type=Path, default=DEFAULT_CLIP_DIR)
    parser.add_argument("--out", type=Path, default=STATIONS_DIR)
    parser.add_argument("--overrides", type=Path, default=OVERRIDES_DIR)
    parser.add_argument(
        "--jobs", type=int, default=min(8, os.cpu_count() or 1), help="worker processes"
    )
    args = parser.parse_args(argv)
    started = time.perf_counter()
    codes = parse_stations(args.stations)
    every_target = choose_targets(args.fixture, args.targets, None)
    targets = every_target if codes is None else choose_targets(args.fixture, args.targets, codes)
    try:
        manifest = ensure_clips(targets, pbf=args.pbf, clip_dir=args.clips)
    except DownloadError as exc:
        print(f"stations: {exc}", file=sys.stderr)
        return 1
    jobs = [
        (t, args.clips / manifest.clips[t.complex_id].file, manifest.source, args.overrides)
        for t in targets
    ]
    if args.jobs > 1 and len(jobs) > 1:
        with ProcessPoolExecutor(max_workers=args.jobs) as pool:
            built = list(pool.map(_build_one, jobs, chunksize=4))
    else:
        built = [_build_one(j) for j in jobs]
    args.out.mkdir(parents=True, exist_ok=True)
    for b in built:
        path = artefact_path(args.out, b.complex_id)
        path.write_text(b.text, encoding="utf-8")
        shown = path.relative_to(REPO_ROOT) if path.is_relative_to(REPO_ROOT) else path
        print(f"{b.summary} -> {shown}")
    if codes is None:
        for p in _remove_stale(args.out, {t.file_stem for t in targets}):
            print(f"removed {p.name}: no longer a target")
    artefacts = load_station_artefacts(args.out).values()
    tables = write_tables(args.out, artefacts, target_codes(every_target))
    for p in tables:
        print(f"wrote {p.relative_to(REPO_ROOT) if p.is_relative_to(REPO_ROOT) else p}")
    for line in _report(built, time.perf_counter() - started):
        print(line)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
