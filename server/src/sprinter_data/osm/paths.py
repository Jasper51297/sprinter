"""Candidate paths between two platforms, and their PathFeatures (docs/transfer-model.md).

``candidates``: for each of the four default profiles, the fastest path from any node on
platform A to any node on platform B (multi-source Dijkstra, cost = that profile's
``pathTime`` per edge). Lifts are used only when no lift-free path exists. The candidates are
deduplicated and kept in profile order, at most four.

``from_groups``: the same per profile, from one group of A's access points at a time; the
path leaves A at that group and never enters A's other nodes, so each group gets its own way
to B (for the walk from a known door to the nearest way off the platform, decision D30).
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from sprinter_contracts.station import (
    Escalator,
    GeometrySource,
    PathFeatures,
    PathSegment,
    SafetyFlag,
    SegmentKind,
)

from .graph import Edge, PedestrianGraph
from .profiles import DEFAULT_PROFILES, LIFT_COST_S, Profile

FLAT_KINDS = frozenset({SegmentKind.WALK, SegmentKind.PLATFORM, SegmentKind.CROSSING})


def edge_cost_s(e: Edge, profile: Profile) -> float:
    if e.kind in FLAT_KINDS:
        return profile.walk_s(e.length_m)
    if e.kind == SegmentKind.STAIRS:
        return profile.stairs_s(e.rise_m)
    if e.kind == SegmentKind.ESCALATOR:
        return profile.escalator_s(e.travel_length_m)
    return LIFT_COST_S


@dataclass(frozen=True)
class Tree:
    dist: dict[int, float]
    pred: dict[int, Edge]

    def path_to(self, node: int) -> tuple[Edge, ...]:
        out: list[Edge] = []
        while node in self.pred:
            e = self.pred[node]
            out.append(e)
            node = e.u
        return tuple(reversed(out))


def shortest_tree(
    g: PedestrianGraph,
    sources: Iterable[int],
    profile: Profile,
    *,
    allow_lifts: bool,
    blocked: frozenset[int] = frozenset(),
) -> Tree:
    """Dijkstra from every source at once; ``blocked`` nodes are never entered."""
    dist: dict[int, float] = {}
    pred: dict[int, Edge] = {}
    heap: list[tuple[float, int]] = [(0.0, s) for s in sorted(set(sources)) if s in g.adj]
    heapq.heapify(heap)
    best = {s: 0.0 for _, s in heap}
    while heap:
        d, u = heapq.heappop(heap)
        if u in dist:
            continue
        dist[u] = d
        for e in g.adj.get(u, ()):
            if (e.kind == SegmentKind.LIFT and not allow_lifts) or e.v in blocked:
                continue
            nd = d + edge_cost_s(e, profile)
            if e.v not in dist and nd < best.get(e.v, math.inf) - 1e-9:
                best[e.v] = nd
                pred[e.v] = e
                heapq.heappush(heap, (nd, e.v))
    return Tree(dist, pred)


@dataclass(frozen=True)
class FoundPath:
    edges: tuple[Edge, ...]
    start: int
    end: int
    profile_ids: tuple[str, ...]

    @property
    def planar_length_m(self) -> float:
        return sum(e.length_m for e in self.edges)


class PathFinder:
    """Caches one shortest-path tree per (sources, blocked nodes, profile, lift policy)."""

    def __init__(self, g: PedestrianGraph, profiles: Sequence[Profile] = DEFAULT_PROFILES) -> None:
        self.g = g
        self.profiles = profiles
        self._trees: dict[tuple[frozenset[int], frozenset[int], str, bool], Tree] = {}

    def _tree(
        self,
        sources: frozenset[int],
        profile: Profile,
        lifts: bool,
        blocked: frozenset[int] = frozenset(),
    ) -> Tree:
        key = (sources, blocked, profile.id.value, lifts)
        if key not in self._trees:
            self._trees[key] = shortest_tree(
                self.g, sources, profile, allow_lifts=lifts, blocked=blocked
            )
        return self._trees[key]

    def candidates(self, sources: Iterable[int], targets: Iterable[int]) -> list[FoundPath]:
        src = frozenset(sources)
        tgt = sorted(set(targets) - src)
        if not src or not tgt:
            return []
        found: dict[tuple[tuple[int, int, str], ...], FoundPath] = {}
        for profile in self.profiles:
            best: tuple[float, int] | None = None
            tree = self._tree(src, profile, False)
            reach = [(tree.dist[t], t) for t in tgt if t in tree.dist]
            if not reach:
                tree = self._tree(src, profile, True)
                reach = [(tree.dist[t], t) for t in tgt if t in tree.dist]
            if not reach:
                continue
            best = min(reach)
            edges = tree.path_to(best[1])
            if not edges:
                continue
            key = tuple((e.u, e.v, e.source) for e in edges)
            prev = found.get(key)
            ids = (*prev.profile_ids, profile.id.value) if prev else (profile.id.value,)
            found[key] = FoundPath(edges, edges[0].u, edges[-1].v, ids)
        return list(found.values())

    def from_groups(
        self,
        groups: Sequence[frozenset[int]],
        sources: Iterable[int],
        targets: Iterable[int],
        *,
        lifts: bool,
    ) -> list[FoundPath]:
        """Per group of source nodes, in order, the fastest path of each profile from that
        group to a target, entering no other source node. Without ``lifts``, a group that
        reaches no target without a lift gives nothing. Deduplicated, in group then profile
        order."""
        src = frozenset(sources)
        tgt = sorted(set(targets) - src)
        found: dict[tuple[tuple[int, int, str], ...], FoundPath] = {}
        if not tgt:
            return []
        for group in groups:
            start = group & src
            if not start:
                continue
            blocked = src - start
            for profile in self.profiles:
                tree = self._tree(start, profile, lifts, blocked)
                reach = [(tree.dist[t], t) for t in tgt if t in tree.dist]
                if not reach:
                    continue
                edges = tree.path_to(min(reach)[1])
                if not edges:
                    continue
                key = tuple((e.u, e.v, e.source) for e in edges)
                prev = found.get(key)
                ids = (*prev.profile_ids, profile.id.value) if prev else (profile.id.value,)
                found[key] = FoundPath(edges, edges[0].u, edges[-1].v, ids)
        return list(found.values())


def _r(x: float, nd: int = 1) -> float:
    return round(x + 0.0, nd)


def features(
    edges: Sequence[Edge],
    from_position_m: float | None = None,
    to_position_m: float | None = None,
) -> PathFeatures:
    """PathFeatures of a path (docs/transfer-model.md, 'PathFeatures semantics'), with where
    it leaves platform A and reaches platform B, as distances along their axes."""
    horizontal = sum(e.length_m for e in edges if e.kind in FLAT_KINDS)
    up = sum(e.rise_m for e in edges if e.kind == SegmentKind.STAIRS and e.rise_m > 0)
    down = -sum(e.rise_m for e in edges if e.kind == SegmentKind.STAIRS and e.rise_m < 0)
    escalators = [
        Escalator(
            length_m=_r(max(e.travel_length_m, 0.1)),
            rise_m=_r(max(abs(e.rise_m), 0.1), 2),
            direction="up" if e.rise_m > 0 else "down",
        )
        for e in edges
        if e.kind == SegmentKind.ESCALATOR
    ]
    lifts = sum(1 for e in edges if e.kind == SegmentKind.LIFT)
    flags: set[SafetyFlag] = set()
    for e in edges:
        flags |= e.flags
    return PathFeatures(
        horizontal_m=_r(horizontal),
        stairs_up_rise_m=_r(up, 2),
        stairs_down_rise_m=_r(down, 2),
        escalators=escalators,
        lifts=lifts,
        safety_flags=sorted(flags),
        geometry=GeometrySource.OSM_MANUAL if any(e.manual for e in edges) else GeometrySource.OSM,
        segments=segments(edges),
        from_position_m=from_position_m,
        to_position_m=to_position_m,
    )


def segments(edges: Sequence[Edge]) -> list[PathSegment]:
    """Consecutive edges of the same kind and label merge into one segment."""
    groups: list[list[Edge]] = []
    for e in edges:
        if (
            groups
            and groups[-1][-1].kind == e.kind
            and groups[-1][-1].label == e.label
            and e.kind not in (SegmentKind.ESCALATOR, SegmentKind.LIFT)
        ):
            groups[-1].append(e)
        else:
            groups.append([e])
    out = []
    for grp in groups:
        flags: set[SafetyFlag] = set()
        notes = sorted({e.note for e in grp if e.note})
        for e in grp:
            flags |= e.flags
        label = grp[0].label + (f" ({'; '.join(notes)})" if notes else "")
        out.append(
            PathSegment(
                kind=grp[0].kind,
                length_m=_r(sum(e.length_m for e in grp)),
                rise_m=_r(sum(e.rise_m for e in grp), 2),
                label=label,
                safety_flags=sorted(flags),
            )
        )
    return out
