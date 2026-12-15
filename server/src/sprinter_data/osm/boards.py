"""NS stop boards along each GTFS rail platform (decision D30), from the station's OSM clip.

An NS stop board is an OSM node tagged ``railway=signal`` and ``railway:signal:stop=NL:304``
on a ``railway=rail`` way. ``railway:signal:stop:carriages`` gives the coach counts it is for
(``6``; ``4;6`` for two) and ``railway:signal:direction`` the direction of travel it applies to,
relative to the node order of the way: ``forward``, ``backward``, or both (``forward;backward``,
``both``). A train of N coaches stops with its front at the board for the smallest coach count
of at least N among the boards for its direction, or at the largest when none is large enough;
the engine applies that rule, the builder only records the boards.

**Tracks** (``track_map``). Track ways (``railway=rail``, ``light_rail``, ``subway``,
``narrow_gauge``, ``monorail``) joined end to end at a node where no other track way starts,
ends or passes form one track. A way's ref is its own ``railway:track_ref``; a way without one
takes its track's ref when the track's ways name exactly one value, and has none when they name
none. A board on a way without a ref of its own on a track whose ways name several values is
not used, nor one whose ref is not up to 24 letters, digits, spaces and ``;/.-`` starting with a
letter or digit (``_TRACK_REF``).

**Tracks beside a platform** (``beside``): every ``SAMPLE_STEP_M`` along the platform's axis, a
line across the axis meets the platform's own OSM platforms and, on each side, the nearest
track or other area of its island within ``SIDEWAYS_M`` of the platform's edge. A track is
beside the platform when it is that nearest thing on at least ``BESIDE_SHARE`` of the lines;
an island drawn as one area per face therefore has one track beside each face.

**Which boards a GTFS rail platform gets** (``platform_boards``):
1. boards whose way's ref is the GTFS platform code (``4a``); when there are none, boards whose
   way's ref is the code's number (``5`` for ``5a``);
2. boards on a way without a ref, when the platform has tracks beside it on one side only, the
   board's track is one of them, and no platform with another track number has that track
   beside it (``station_boards``);
3. never a board more than ``SIDEWAYS_M`` sideways from the platform's outline or more than
   ``BEYOND_END_M`` beyond its ends along the axis, one whose coach counts or direction are
   missing or invalid (counts are whole numbers 1-20, at most ``MAX_COUNTS`` per board), one on
   ways of different tracks or on ways that run against each other at the board, or one whose
   way runs more than 45° off the platform's axis;
4. per direction, all or none: along the direction of travel, each board's coach counts must
   exceed the previous board's (a longer train stops further on); when they do not, the
   platform has no boards for that direction.

Position and direction are along the platform's axis (``PlatformAxis``, the axis of
``AccessPoint.position_m``): an ``increasing`` board is for trains that travel towards larger
positions.
"""

from __future__ import annotations

import itertools
import math
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from typing import Literal

from sprinter_contracts.station import StopBoard

from .geo import LocalProjection, PlatformAxis, Point, line_hit, segments_cross
from .graph import TRACK_RAILWAYS, PlatformFeature, _lifecycle, _same_plane
from .model import OsmData
from .refs import base_number, ref_tokens

STOP_BOARD = "NL:304"
SIDEWAYS_M = 15.0
"""A board farther than this from the platform's outline (beside it) is not the platform's."""
BEYOND_END_M = 30.0
"""A board may lie this far beyond either end of the platform along its axis."""
SAMPLE_STEP_M = 5.0
"""Spacing of the lines across the platform that find the tracks beside it."""
BESIDE_SHARE = 0.25
"""A track is beside the platform when it is the nearest on its side on at least this share of
the lines across the platform."""
BLOCK_TOLERANCE_M = 0.5
"""An island area whose edge is this close inside the platform's edge still lies beside it."""
MAX_CARRIAGES = 20
MAX_COUNTS = 8  # StopBoard.carriages max_length
MIN_ALONG_COS = math.cos(math.radians(45))
_COUNT = re.compile(r"[0-9]{1,2}")
_TRACK_REF = re.compile(r"[0-9A-Za-z][0-9A-Za-z;/ .-]{0,23}")
"""A ``railway:track_ref`` the builder records: it starts with a letter or digit, so it is never
read as a formula when ``stop-boards.csv`` is opened in a spreadsheet."""


def parse_carriages(raw: str | None) -> tuple[int, ...] | None:
    """``"6"`` -> (6,); ``"4;6"`` -> (4, 6); None for anything else (empty parts, words,
    ranges, values outside 1-20, more than ``MAX_COUNTS`` values)."""
    if raw is None:
        return None
    parts = [p.strip() for p in raw.split(";")]
    if not all(_COUNT.fullmatch(p) for p in parts):
        return None
    values = sorted({int(p) for p in parts})
    if values[0] < 1 or values[-1] > MAX_CARRIAGES or len(values) > MAX_COUNTS:
        return None
    return tuple(values)


def parse_directions(raw: str | None) -> tuple[int, ...] | None:
    """+1 for ``forward``, -1 for ``backward`` (along the way's node order); both for
    ``forward;backward`` or ``both``; None for anything else."""
    if raw is None:
        return None
    parts = {p.strip().casefold() for p in raw.split(";")}
    if parts == {"forward"}:
        return (1,)
    if parts == {"backward"}:
        return (-1,)
    if parts in ({"forward", "backward"}, {"both"}):
        return (1, -1)
    return None


@dataclass(frozen=True)
class Board:
    node: int
    xy: Point
    carriages: tuple[int, ...]
    directions: tuple[int, ...]  # +1: along the way's node order
    heading: Point  # unit vector of the way at the board, in node order
    track: int
    ref: str | None  # the board's way's railway:track_ref, own or taken over from its track

    @property
    def tokens(self) -> tuple[str, ...]:
        return ref_tokens(self.ref)


@dataclass(frozen=True)
class _Segment:
    track: int
    a: Point
    b: Point
    lo_x: float
    hi_x: float
    lo_y: float
    hi_y: float
    tags: Mapping[str, str]


@dataclass
class TrackMap:
    """The tracks and stop boards of one clip."""

    segments: list[_Segment] = field(default_factory=list)
    boards: list[Board] = field(default_factory=list)

    def crosses(self, a: Point, b: Point, plane: Mapping[str, str]) -> bool:
        """Does the straight line a-b cross a track that may lie on the plane of a way or area
        with the tags ``plane`` (``graph._same_plane``: a track in a tunnel under a platform, or
        on a bridge over it, does not count)?"""
        lo_x, hi_x = sorted((a[0], b[0]))
        lo_y, hi_y = sorted((a[1], b[1]))
        return any(
            s.hi_x >= lo_x
            and s.lo_x <= hi_x
            and s.hi_y >= lo_y
            and s.lo_y <= hi_y
            and segments_cross(a, b, s.a, s.b)
            and _same_plane(s.tags, plane)
            for s in self.segments
        )


def _tracks(ways: Sequence[tuple[int, tuple[int, ...]]]) -> dict[int, int]:
    """Way id -> track id (the smallest way id of the track): ways joined end to end at a node
    where exactly two way ends meet and no way passes through."""
    ends: dict[int, list[int]] = {}
    inner: set[int] = set()
    for wid, nodes in ways:
        ends.setdefault(nodes[0], []).append(wid)
        ends.setdefault(nodes[-1], []).append(wid)
        inner.update(nodes[1:-1])
    parent = {wid: wid for wid, _ in ways}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for node, wids in ends.items():
        if len(wids) == 2 and wids[0] != wids[1] and node not in inner:
            a, b = find(wids[0]), find(wids[1])
            if a != b:
                parent[max(a, b)] = min(a, b)
    return {wid: find(wid) for wid, _ in ways}


def track_map(data: OsmData, proj: LocalProjection) -> TrackMap:
    """Tracks, their refs and geometry, and the valid stop boards on rail tracks."""
    ways = sorted(
        (
            w
            for w in data.ways.values()
            if w.tags.get("railway") in TRACK_RAILWAYS
            and not _lifecycle(w.tags)
            and len(w.nodes) >= 2
            and data.way_complete(w)
        ),
        key=lambda w: w.id,
    )
    track_of = _tracks([(w.id, w.nodes) for w in ways])
    own = {w.id: (w.tags.get("railway:track_ref") or "").strip() or None for w in ways}
    named: dict[int, set[str]] = {}
    for w in ways:
        ref = own[w.id]
        named.setdefault(track_of[w.id], set()).update([ref] if ref else [])
    refs: dict[int, str | None] = {}
    unclear: set[int] = set()  # without a ref on a track that names several, or an odd ref
    for w in ways:
        on_track = named[track_of[w.id]]
        if own[w.id] is not None:
            refs[w.id] = own[w.id]
        elif len(on_track) > 1:
            unclear.add(w.id)
        else:
            refs[w.id] = next(iter(on_track), None)
        ref = refs.get(w.id)
        if ref is not None and not _TRACK_REF.fullmatch(ref):
            unclear.add(w.id)
    out = TrackMap()
    xy: dict[int, Point] = {}

    def at(nid: int) -> Point:
        if nid not in xy:
            n = data.nodes[nid]
            xy[nid] = proj.xy(n.lat, n.lon)
        return xy[nid]

    on_rail: dict[int, list[tuple[int, int]]] = {}  # node -> (way index in ways, node index)
    for k, w in enumerate(ways):
        t = track_of[w.id]
        for i in range(len(w.nodes) - 1):
            a, b = at(w.nodes[i]), at(w.nodes[i + 1])
            lo_x, hi_x = sorted((a[0], b[0]))
            lo_y, hi_y = sorted((a[1], b[1]))
            out.segments.append(_Segment(t, a, b, lo_x, hi_x, lo_y, hi_y, w.tags))
        if w.tags.get("railway") == "rail":
            for i, nid in enumerate(w.nodes):
                on_rail.setdefault(nid, []).append((k, i))
    for nid in sorted(on_rail):
        node = data.nodes[nid]
        tags = node.tags
        if (
            tags.get("railway") != "signal"
            or tags.get("railway:signal:stop") != STOP_BOARD
            or _lifecycle(tags)
        ):
            continue
        carriages = parse_carriages(tags.get("railway:signal:stop:carriages"))
        directions = parse_directions(tags.get("railway:signal:direction"))
        if carriages is None or directions is None:
            continue
        on = [ways[k].id for k, _ in on_rail[nid]]
        tracks = {track_of[wid] for wid in on}
        board_refs = {refs.get(wid) for wid in on}
        if len(tracks) != 1 or len(board_refs) != 1 or unclear.intersection(on):
            continue
        headings = [h for k, i in on_rail[nid] if (h := _heading(ways[k].nodes, i, at))]
        if len(headings) != len(on_rail[nid]):
            continue
        first = headings[0]
        if any(h[0] * first[0] + h[1] * first[1] < 0 for h in headings):
            continue  # the board's ways run against each other: 'forward' is ambiguous
        out.boards.append(
            Board(nid, at(nid), carriages, directions, first, tracks.pop(), board_refs.pop())
        )
    return out


def _heading(nodes: Sequence[int], i: int, at: Callable[[int], Point]) -> Point | None:
    a = at(nodes[max(i - 1, 0)])
    b = at(nodes[min(i + 1, len(nodes) - 1)])
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dy)
    if length < 1e-6:
        return None
    return (dx / length, dy / length)


# --- tracks beside a platform ------------------------------------------------------------------


def _edges(features: Iterable[PlatformFeature]) -> list[tuple[Point, Point]]:
    out: list[tuple[Point, Point]] = []
    for f in features:
        if f.area and f.rings:
            for ring in f.rings:
                out += [(ring[i], ring[(i + 1) % len(ring)]) for i in range(len(ring))]
        else:
            out += list(zip(f.points, f.points[1:], strict=False))
    return out


def beside(
    tracks: TrackMap,
    own: Sequence[PlatformFeature],
    others: Sequence[PlatformFeature],
    axis: PlatformAxis,
) -> dict[int, set[int]]:
    """Side (+1 / -1 of the axis' normal) -> the tracks beside the platform on that side.

    ``own``: the platform's OSM platforms; ``others``: the other areas of its island. Seen
    from ``own``, an island area nearer than a track on a side hides that track: an island
    drawn as one area per face has one track beside each face."""
    edges = _edges(own)
    blockers = _edges(others)
    pts = [p for f in own for p in f.points]
    if not edges or not pts or axis.length <= 0:
        return {}
    margin = SIDEWAYS_M + 1.0
    lo_x, hi_x = min(p[0] for p in pts) - margin, max(p[0] for p in pts) + margin
    lo_y, hi_y = min(p[1] for p in pts) - margin, max(p[1] for p in pts) + margin
    near = [
        s
        for s in tracks.segments
        if s.hi_x >= lo_x and s.lo_x <= hi_x and s.hi_y >= lo_y and s.lo_y <= hi_y
    ]
    n = axis.normal
    seen: dict[int, Counter[int]] = {1: Counter(), -1: Counter()}
    sampled = 0
    steps = int(axis.length // SAMPLE_STEP_M)
    for k in range(steps + 1):
        c = axis.point(min(k * SAMPLE_STEP_M, axis.length))
        across = [s for a, b in edges if (s := line_hit(c, n, a, b)) is not None]
        if not across:
            continue
        s_lo, s_hi = min(across), max(across)
        sampled += 1
        # per side, the nearest thing within SIDEWAYS_M of the platform's edge:
        # (gap, 0, 0) for an island area, (gap, 1, track id) for a track; an area wins a tie
        hits: list[tuple[int, tuple[float, int, int]]] = []
        for a, b in blockers:
            s = line_hit(c, n, a, b)
            if s is not None:
                if s >= s_hi - BLOCK_TOLERANCE_M:
                    hits.append((1, (max(0.0, s - s_hi), 0, 0)))
                if s <= s_lo + BLOCK_TOLERANCE_M:
                    hits.append((-1, (max(0.0, s_lo - s), 0, 0)))
        for seg in near:
            s = line_hit(c, n, seg.a, seg.b)
            if s is not None and s > s_hi:
                hits.append((1, (s - s_hi, 1, seg.track)))
            elif s is not None and s < s_lo:
                hits.append((-1, (s_lo - s, 1, seg.track)))
        for side in (1, -1):
            found = min((h for sd, h in hits if sd == side and h[0] <= SIDEWAYS_M), default=None)
            if found is not None and found[1] == 1:
                seen[side][found[2]] += 1
    out = {
        side: {t for t, n in counts.items() if n >= BESIDE_SHARE * sampled}
        for side, counts in seen.items()
    }
    return {side: t for side, t in out.items() if t}


# --- boards of a platform ----------------------------------------------------------------------


def _sideways_m(p: Point, own: Sequence[PlatformFeature], axis: PlatformAxis) -> float:
    """Distance to the platform's outline, as if the point lay within its length."""
    pos = axis.position(p)
    shift = -pos if pos < 0 else axis.length - pos if pos > axis.length else 0.0
    q = (p[0] + shift * axis.direction[0], p[1] + shift * axis.direction[1])
    return min(f.distance_m(q) for f in own)


@dataclass(frozen=True)
class RailPlatform:
    """A GTFS rail platform as ``station_boards`` needs it."""

    code: str
    own: Sequence[PlatformFeature]  # the OSM platforms matched to it; ``axis`` is theirs
    others: Sequence[PlatformFeature]  # the other areas of its island
    axis: PlatformAxis


def _number(code: str) -> str:
    return base_number(code) or code.casefold()


def station_boards(tracks: TrackMap, platforms: Sequence[RailPlatform]) -> list[list[StopBoard]]:
    """The stop boards of each platform (module docstring), sorted by position. A track
    without a ref that lies beside platforms of more than one track number (the ``5`` of
    ``5a``) gives none of them a board."""
    if not tracks.boards:
        return [[] for _ in platforms]
    sides = [beside(tracks, p.own, p.others, p.axis) for p in platforms]
    numbers: dict[int, set[str]] = {}
    for p, by_side in zip(platforms, sides, strict=True):
        for side in by_side.values():
            for track in side:
                numbers.setdefault(track, set()).add(_number(p.code))
    shared = {track for track, n in numbers.items() if len(n) > 1}
    return [
        platform_boards(tracks, p, by_side, shared)
        for p, by_side in zip(platforms, sides, strict=True)
    ]


def platform_boards(
    tracks: TrackMap,
    platform: RailPlatform,
    sides: Mapping[int, set[int]],
    shared: AbstractSet[int] = frozenset(),
) -> list[StopBoard]:
    """The stop boards of one platform; ``sides``: its ``beside`` tracks; ``shared``: tracks
    without a ref beside platforms of several track numbers."""
    axis, own = platform.axis, platform.own
    if not own or axis.length <= 0:
        return []
    near: list[tuple[Board, float, int]] = []  # board, position, way direction along the axis
    for b in tracks.boards:
        pos = axis.position(b.xy)
        if not -BEYOND_END_M <= pos <= axis.length + BEYOND_END_M:
            continue
        cos = b.heading[0] * axis.direction[0] + b.heading[1] * axis.direction[1]
        if abs(cos) < MIN_ALONG_COS or _sideways_m(b.xy, own, axis) > SIDEWAYS_M:
            continue
        near.append((b, pos, 1 if cos > 0 else -1))
    wanted = platform.code.casefold()
    number = base_number(wanted)
    chosen = [x for x in near if wanted in x[0].tokens]
    if not chosen and number is not None and number != wanted:
        chosen = [x for x in near if number in x[0].tokens]
    if len(sides) == 1:
        (only,) = sides.values()
        chosen += [
            x for x in near if x[0].ref is None and x[0].track in only and x[0].track not in shared
        ]
    out: dict[tuple[int, str], StopBoard] = {}
    for b, pos, way_sign in chosen:
        for d in b.directions:
            direction: Literal["increasing", "decreasing"] = (
                "increasing" if d * way_sign > 0 else "decreasing"
            )
            out[(b.node, direction)] = StopBoard(
                position_m=round(pos + 0.0, 1),
                carriages=list(b.carriages),
                direction=direction,
                track_ref=b.ref,
            )
    by_direction: dict[str, list[StopBoard]] = {}
    for board in out.values():
        by_direction.setdefault(board.direction, []).append(board)
    kept = [b for group in by_direction.values() if _ordered(group) for b in group]
    return sorted(kept, key=lambda s: (s.position_m, s.direction, s.carriages))


def _ordered(boards: Sequence[StopBoard]) -> bool:
    """Along the direction of travel, every board's coach counts exceed the previous board's:
    a longer train stops further on."""
    sign = 1 if boards and boards[0].direction == "increasing" else -1
    along = sorted(boards, key=lambda b: sign * b.position_m)
    return all(max(a.carriages) < min(b.carriages) for a, b in itertools.pairwise(along))
