"""Candidate walking paths per platform pair, and the fastest one for a profile.

Paths come from the station artefact when it covers the pair, otherwise from the heuristic
(geometry.py). Paths that need a lift are only kept when no path without a lift exists
(``lift_policy: 'only-if-no-alternative'``, decision M4).

Without the trains' positions, the walk along the platforms is the pair's ``on_platform_m`` (the
best-door assumption) and the fastest path is cached per profile. The movement time (walk along
the platforms plus the fastest path) of every pair within a complex at once, the table the
compiled search reads, comes from ``movement``: computed with array operations from the
candidates' numbers (``PairTable``, built once per catalog), equal number for number to
``select``'s, and cached per profile. With the trains' positions (decision D30,
``select(..., vehicles)``, never cached), each candidate's walk along the platforms runs from the
inbound train's door nearest where the path leaves platform A, and from where it reaches
platform B to the onward train's nearest door (of the unit, or the coach, the next change needs,
when one is named); a side whose train or path position is unknown, or whose train has no such
door, counts half of ``on_platform_m``. The candidate with the least walking time wins.
"""

from __future__ import annotations

import threading
import weakref
from collections.abc import Mapping
from dataclasses import dataclass
from typing import NamedTuple

import numpy as np

from sprinter_contracts.station import PathFeatures, PlatformPair, StationArtefact

from ..lru import Lru
from ..types import (
    F64,
    I32,
    I64,
    Door,
    MobilityProfile,
    Platform,
    TimetableSnapshot,
    TrainAtPlatform,
    TransferVehicles,
)
from .constants import ESCALATOR_BELT_MPS, ESCALATOR_ENTRY_S, HEURISTIC_ON_PLATFORM_M, LIFT_COST_S
from .geometry import heuristic_numbers, heuristic_path
from .validate import validate_profile
from .vehicle import nearest_door


class PairLayout(NamedTuple):
    """Ids of the platform pairs within a complex: pair (a, b) of complex c is
    ``pair_base[c] + local_idx[a] * complex_size[c] + local_idx[b]``, where ``local_idx`` numbers
    a complex's platforms in index order."""

    platform_complex: I32
    local_idx: I32
    complex_size: I32
    pair_base: I64
    pair_count: int


_LAYOUTS: weakref.WeakKeyDictionary[TimetableSnapshot, PairLayout] = weakref.WeakKeyDictionary()


def pair_layout(snapshot: TimetableSnapshot) -> PairLayout:
    """The snapshot's ``PairLayout``, computed once per snapshot. Its arrays are read-only."""
    layout = _LAYOUTS.get(snapshot)
    if layout is not None:
        return layout
    platforms = snapshot.platforms
    platform_complex = np.fromiter(
        (p.complex_idx for p in platforms), dtype=np.int32, count=len(platforms)
    )
    sizes = np.bincount(platform_complex, minlength=len(snapshot.complexes)).astype(np.int64)
    first = np.zeros(len(sizes), dtype=np.int64)
    if len(sizes):
        np.cumsum(sizes[:-1], out=first[1:])
    order = np.argsort(platform_complex, kind="stable")
    local_idx = np.zeros(len(platforms), dtype=np.int32)
    local_idx[order] = np.arange(len(platforms), dtype=np.int64) - first[platform_complex[order]]
    pair_base = np.zeros(len(sizes), dtype=np.int64)
    if len(sizes):
        np.cumsum((sizes**2)[:-1], out=pair_base[1:])
    layout = PairLayout(
        platform_complex=platform_complex,
        local_idx=local_idx,
        complex_size=sizes.astype(np.int32),
        pair_base=pair_base,
        pair_count=int((sizes**2).sum()),
    )
    for array in layout[:4]:
        array.flags.writeable = False
    _LAYOUTS[snapshot] = layout
    return layout


@dataclass(frozen=True, slots=True, eq=False)
class PairTable:
    """The candidate paths of every pair within a complex, as numbers (by pair id,
    ``PairLayout``): pair ``p`` walks ``on_platform_m[p]`` along the platforms and has the
    candidates ``cand_start[p]`` .. ``cand_start[p + 1]`` (after the lift policy, in the order
    ``PairGeometry.paths`` has them); candidate ``c`` has the escalators ``esc_start[c]`` ..
    ``esc_start[c + 1]``, in its path's order."""

    on_platform_m: F64
    cand_start: I64
    horizontal_m: F64
    up_m: F64
    down_m: F64
    lifts: F64
    esc_start: I64
    esc_length_m: F64


@dataclass(frozen=True, slots=True, eq=False)
class PairGeometry:
    complex_idx: int
    paths: tuple[PathFeatures, ...]
    """Candidate paths after the lift policy; never empty."""
    on_platform_m: float
    """Door → access point on A plus access point → door on B, assuming the best door (the
    trains' positions along the platforms unknown)."""
    mapped: bool
    """False when the heuristic stood in for a missing artefact or pair."""


@dataclass(frozen=True, slots=True)
class DoorChoice:
    """The door used on one side of a change, on a train whose position is known."""

    train: TrainAtPlatform
    door: Door
    distance_m: float
    """Along the platform between the door and the path's end there."""


@dataclass(frozen=True, slots=True, eq=False)
class SelectedPath:
    pair: PairGeometry
    path: PathFeatures
    on_platform_s: float
    horizontal_s: float
    vertical_s: float
    on_platform_m: float
    """The walk along the platforms (``pair.on_platform_m`` without the trains' positions)."""
    inbound: DoorChoice | None = None
    """The inbound train's door: the coach to ride in (None: its position is not used)."""
    onward: DoorChoice | None = None
    """The onward train's door (None: its position is not used)."""
    onward_unit: int | None = None
    """The unit ``onward``'s door had to belong to (the next change needs it)."""
    onward_coach: int | None = None
    """The coach ``onward``'s door had to belong to (the next change advises it)."""


def _seconds_for(metres: float, speed: float) -> float:
    """Time to cover ``metres`` at ``speed``; zero distance takes zero time even at zero speed."""
    return 0 if metres == 0 else metres / speed


def path_times(path: PathFeatures, profile: MobilityProfile) -> tuple[float, float]:
    """pathTime(P) of docs/transfer-model.md, split into (horizontal, vertical) seconds."""
    own_escalator_speed = (
        0 if profile.escalator.mode == "stand" else profile.escalator.added_speed_mps
    )
    vertical_s = (
        _seconds_for(path.stairs_up_rise_m, profile.stair_up_mps)
        + _seconds_for(path.stairs_down_rise_m, profile.stair_down_mps)
        + path.lifts * LIFT_COST_S
    )
    for escalator in path.escalators:
        vertical_s += ESCALATOR_ENTRY_S + escalator.length_m / (
            ESCALATOR_BELT_MPS + own_escalator_speed
        )
    return _seconds_for(path.horizontal_m, profile.flat_pace_mps), vertical_s


class PathCatalog:
    """Pair geometry (cached per pair asked for), the fastest path per profile and the movement
    table per profile (both cached for the most recently used profiles). It does not depend on
    calibration, so the transfer models of one snapshot and one set of station artefacts may
    share one."""

    def __init__(
        self, snapshot: TimetableSnapshot, stations: Mapping[str, StationArtefact]
    ) -> None:
        self.snapshot = snapshot
        self.stations = stations
        self._pairs: dict[int, PairGeometry | None] = {}
        self._artefact_pairs: dict[str, dict[str, PlatformPair]] = {}
        self._selections: Lru[MobilityProfile, dict[int, SelectedPath | None]] = Lru()
        self._movements: Lru[MobilityProfile, F64] = Lru()
        self._table: PairTable | None = None
        self._table_lock = threading.Lock()

    def pair(self, from_idx: int, to_idx: int) -> PairGeometry | None:
        """Geometry of a platform pair, or None when the platforms are not in one complex."""
        key = from_idx * len(self.snapshot.platforms) + to_idx
        if key in self._pairs:
            return self._pairs[key]
        geometry = self._build(from_idx, to_idx)
        self._pairs[key] = geometry
        return geometry

    def select(
        self,
        from_idx: int,
        to_idx: int,
        profile: MobilityProfile,
        vehicles: TransferVehicles | None = None,
    ) -> SelectedPath | None:
        """The fastest candidate path for this profile, or None when the platforms are not in
        one complex. With ``vehicles``, the walk along the platforms uses the trains' doors (not
        cached). Raises ``TransferInputError`` for an invalid profile."""
        cache = self._selections.get(profile)
        if cache is None:
            validate_profile(profile)
            cache = {}
            self._selections.put(profile, cache)
        if vehicles is not None:
            pair = self.pair(from_idx, to_idx)
            return None if pair is None else _nearest_doors(pair, profile, vehicles)
        key = from_idx * len(self.snapshot.platforms) + to_idx
        if key in cache:
            return cache[key]
        pair = self.pair(from_idx, to_idx)
        selected = None if pair is None else _fastest(pair, profile)
        cache[key] = selected
        return selected

    def movement(self, profile: MobilityProfile) -> F64:
        """Per pair id (``pair_layout``), the movement seconds of every pair within a complex
        for ``profile``: ``on_platform_s + horizontal_s + vertical_s`` of the path ``select``
        chooses, with the same operations in the same order (read-only; cached for the most
        recently used profiles). Raises ``TransferInputError`` for an invalid profile."""
        cached = self._movements.get(profile)
        if cached is None:
            validate_profile(profile)
            cached = _movement(self.pair_table(), profile)
            cached.flags.writeable = False
            self._movements.put(profile, cached)
        return cached

    def pair_table(self) -> PairTable:
        """The candidates of every pair within a complex as numbers (built once)."""
        table = self._table
        if table is None:
            with self._table_lock:
                table = self._table
                if table is None:
                    table = self._table = self._build_table()
        return table

    def _build_table(self) -> PairTable:
        platforms = self.snapshot.platforms
        layout = pair_layout(self.snapshot)
        members: list[list[int]] = [[] for _ in range(len(layout.complex_size))]
        for i, c in enumerate(layout.platform_complex.tolist()):
            members[c].append(i)
        on_platform = np.zeros(layout.pair_count, dtype=np.float64)
        n_cand = np.zeros(layout.pair_count, dtype=np.int64)
        horizontal: list[float] = []
        up: list[float] = []
        down: list[float] = []
        lifts: list[float] = []
        n_esc: list[int] = []
        esc_length: list[float] = []
        pair = 0  # pair ids run complex by complex, then a's and b's local index
        for group in members:
            for a in group:
                from_ = platforms[a]
                for b in group:
                    to = platforms[b]
                    on_platform_m, paths = self._mapped(from_, to)
                    on_platform[pair] = on_platform_m
                    if paths is None:
                        h, u, d = heuristic_numbers(a, b, from_, to)
                        horizontal.append(h)
                        up.append(u)
                        down.append(d)
                        lifts.append(0)
                        n_esc.append(0)
                        n_cand[pair] = 1
                    else:
                        for path in paths:
                            horizontal.append(path.horizontal_m)
                            up.append(path.stairs_up_rise_m)
                            down.append(path.stairs_down_rise_m)
                            lifts.append(path.lifts)
                            n_esc.append(len(path.escalators))
                            esc_length.extend(e.length_m for e in path.escalators)
                        n_cand[pair] = len(paths)
                    pair += 1
        return PairTable(
            on_platform_m=on_platform,
            cand_start=_starts(n_cand),
            horizontal_m=np.array(horizontal, dtype=np.float64),
            up_m=np.array(up, dtype=np.float64),
            down_m=np.array(down, dtype=np.float64),
            lifts=np.array(lifts, dtype=np.float64),
            esc_start=_starts(np.array(n_esc, dtype=np.int64)),
            esc_length_m=np.array(esc_length, dtype=np.float64),
        )

    def _build(self, from_idx: int, to_idx: int) -> PairGeometry | None:
        platforms = self.snapshot.platforms
        if not (0 <= from_idx < len(platforms) and 0 <= to_idx < len(platforms)):
            return None
        from_ = platforms[from_idx]
        to = platforms[to_idx]
        if from_.complex_idx != to.complex_idx:
            return None
        on_platform_m, paths = self._mapped(from_, to)
        if paths is None:
            path = heuristic_path(from_idx, to_idx, from_, to)
            return PairGeometry(from_.complex_idx, (path,), on_platform_m, False)
        return PairGeometry(from_.complex_idx, paths, on_platform_m, True)

    def _mapped(
        self, from_: Platform, to: Platform
    ) -> tuple[float, tuple[PathFeatures, ...] | None]:
        """Two platforms of one complex: the walk along the platforms, and the candidate paths
        from the complex's artefact after the lift policy (None: no artefact or no such
        pair)."""
        complex_id = self.snapshot.complexes[from_.complex_idx].id
        artefact = self.stations.get(complex_id)
        on_platform_m = (
            HEURISTIC_ON_PLATFORM_M if artefact is None else artefact.on_platform_default_m
        )
        mapped = None if artefact is None else self._artefact_pair(artefact, from_.id, to.id)
        if mapped is None:
            return on_platform_m, None
        without_lift = tuple(p for p in mapped.paths if p.lifts == 0)
        return on_platform_m, without_lift if without_lift else tuple(mapped.paths)

    def _artefact_pair(
        self, artefact: StationArtefact, from_id: str, to_id: str
    ) -> PlatformPair | None:
        index = self._artefact_pairs.get(artefact.complex_id)
        if index is None:
            index = {f"{p.from_platform_id}|{p.to_platform_id}": p for p in artefact.pairs}
            self._artefact_pairs[artefact.complex_id] = index
        return index.get(f"{from_id}|{to_id}")


def _starts(counts: I64) -> I64:
    starts = np.zeros(len(counts) + 1, dtype=np.int64)
    np.cumsum(counts, out=starts[1:])
    return starts


def _seconds_all(metres: F64, speed: float) -> F64:
    """``_seconds_for`` of every element."""
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(metres == 0, 0.0, metres / speed)


def _movement(table: PairTable, profile: MobilityProfile) -> F64:
    """``on_platform_s + horizontal_s + vertical_s`` of ``_fastest``'s path, for every pair:
    ``path_times`` and ``_fastest`` on arrays, term by term in their order (the first candidate
    wins a tie)."""
    own_escalator_speed = (
        0 if profile.escalator.mode == "stand" else profile.escalator.added_speed_mps
    )
    horizontal = _seconds_all(table.horizontal_m, profile.flat_pace_mps)
    vertical = (
        _seconds_all(table.up_m, profile.stair_up_mps)
        + _seconds_all(table.down_m, profile.stair_down_mps)
        + table.lifts * LIFT_COST_S
    )
    n_esc = np.diff(table.esc_start)
    for k in range(int(n_esc.max(initial=0))):
        has = np.flatnonzero(n_esc > k)
        vertical[has] = vertical[has] + (
            ESCALATOR_ENTRY_S
            + table.esc_length_m[table.esc_start[has] + k]
            / (ESCALATOR_BELT_MPS + own_escalator_speed)
        )
    total = horizontal + vertical
    first = table.cand_start[:-1]
    n_cand = np.diff(table.cand_start)
    best_h, best_v, best_total = horizontal[first], vertical[first], total[first]
    for j in range(1, int(n_cand.max(initial=0))):
        pairs = np.flatnonzero(n_cand > j)
        cand = first[pairs] + j
        better = total[cand] < best_total[pairs]
        pairs, cand = pairs[better], cand[better]
        best_h[pairs] = horizontal[cand]
        best_v[pairs] = vertical[cand]
        best_total[pairs] = total[cand]
    return _seconds_all(table.on_platform_m, profile.flat_pace_mps) + best_h + best_v


def _fastest(pair: PairGeometry, profile: MobilityProfile) -> SelectedPath:
    on_platform_s = _seconds_for(pair.on_platform_m, profile.flat_pace_mps)
    best: SelectedPath | None = None
    for path in pair.paths:
        horizontal_s, vertical_s = path_times(path, profile)
        if best is None or horizontal_s + vertical_s < best.horizontal_s + best.vertical_s:
            best = SelectedPath(
                pair, path, on_platform_s, horizontal_s, vertical_s, pair.on_platform_m
            )
    assert best is not None  # paths is never empty
    return best


def _door_choice(
    train: TrainAtPlatform | None,
    position_m: float | None,
    unit: int | None = None,
    coach: int | None = None,
) -> DoorChoice | None:
    if train is None or position_m is None:
        return None
    door = nearest_door(train, position_m, unit, coach)
    if door is None:
        return None
    return DoorChoice(train, door, abs(door.position_m - position_m))


def _nearest_doors(
    pair: PairGeometry, profile: MobilityProfile, vehicles: TransferVehicles
) -> SelectedPath:
    """The candidate with the least walking time from the inbound train's door to the onward
    train's door (decision D30)."""
    half = pair.on_platform_m / 2
    best: SelectedPath | None = None
    best_total = 0.0
    for path in pair.paths:
        horizontal_s, vertical_s = path_times(path, profile)
        inbound = _door_choice(vehicles.inbound, path.from_position_m)
        onward = _door_choice(
            vehicles.onward, path.to_position_m, vehicles.onward_unit, vehicles.onward_coach
        )
        on_platform_m = (half if inbound is None else inbound.distance_m) + (
            half if onward is None else onward.distance_m
        )
        on_platform_s = _seconds_for(on_platform_m, profile.flat_pace_mps)
        total = on_platform_s + horizontal_s + vertical_s
        if best is None or total < best_total:
            best_total = total
            best = SelectedPath(
                pair,
                path,
                on_platform_s,
                horizontal_s,
                vertical_s,
                on_platform_m,
                inbound,
                onward,
                None if onward is None else vehicles.onward_unit,
                None if onward is None else vehicles.onward_coach,
            )
    assert best is not None  # paths is never empty
    return best
