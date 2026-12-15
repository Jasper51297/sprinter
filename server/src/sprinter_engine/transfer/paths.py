"""Candidate walking paths per platform pair, and the fastest one for a profile.

Paths come from the station artefact when it covers the pair, otherwise from the heuristic
(geometry.py). Paths that need a lift are only kept when no path without a lift exists
(``lift_policy: 'only-if-no-alternative'``, decision M4).

Without the trains' positions, the walk along the platforms is the pair's ``on_platform_m`` (the
best-door assumption) and the fastest path is cached per profile. With them (decision D30,
``select(..., vehicles)``, never cached), each candidate's walk along the platforms runs from the
inbound train's door nearest where the path leaves platform A, and from where it reaches
platform B to the onward train's nearest door (of the unit, or the coach, the next change needs,
when one is named); a side whose train or path position is unknown, or whose train has no such
door, counts half of ``on_platform_m``. The candidate with the least walking time wins.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from sprinter_contracts.station import PathFeatures, PlatformPair, StationArtefact

from ..lru import Lru
from ..types import Door, MobilityProfile, TimetableSnapshot, TrainAtPlatform, TransferVehicles
from .constants import ESCALATOR_BELT_MPS, ESCALATOR_ENTRY_S, HEURISTIC_ON_PLATFORM_M, LIFT_COST_S
from .geometry import heuristic_path
from .validate import validate_profile
from .vehicle import nearest_door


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
    """Pair geometry (cached per pair) and the fastest path per profile (cached for the most
    recently used profiles)."""

    def __init__(
        self, snapshot: TimetableSnapshot, stations: Mapping[str, StationArtefact]
    ) -> None:
        self._snapshot = snapshot
        self._stations = stations
        self._pairs: dict[int, PairGeometry | None] = {}
        self._artefact_pairs: dict[str, dict[str, PlatformPair]] = {}
        self._selections: Lru[MobilityProfile, dict[int, SelectedPath | None]] = Lru()

    def pair(self, from_idx: int, to_idx: int) -> PairGeometry | None:
        """Geometry of a platform pair, or None when the platforms are not in one complex."""
        key = from_idx * len(self._snapshot.platforms) + to_idx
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
        key = from_idx * len(self._snapshot.platforms) + to_idx
        if key in cache:
            return cache[key]
        pair = self.pair(from_idx, to_idx)
        selected = None if pair is None else _fastest(pair, profile)
        cache[key] = selected
        return selected

    def _build(self, from_idx: int, to_idx: int) -> PairGeometry | None:
        platforms = self._snapshot.platforms
        if not (0 <= from_idx < len(platforms) and 0 <= to_idx < len(platforms)):
            return None
        from_ = platforms[from_idx]
        to = platforms[to_idx]
        if from_.complex_idx != to.complex_idx:
            return None
        complex_id = self._snapshot.complexes[from_.complex_idx].id
        artefact = self._stations.get(complex_id)
        on_platform_m = (
            HEURISTIC_ON_PLATFORM_M if artefact is None else artefact.on_platform_default_m
        )
        mapped = None if artefact is None else self._artefact_pair(artefact, from_.id, to.id)
        if mapped is None:
            path = heuristic_path(from_idx, to_idx, from_, to)
            return PairGeometry(from_.complex_idx, (path,), on_platform_m, False)
        without_lift = tuple(p for p in mapped.paths if p.lifts == 0)
        return PairGeometry(
            from_.complex_idx,
            without_lift if without_lift else tuple(mapped.paths),
            on_platform_m,
            True,
        )

    def _artefact_pair(
        self, artefact: StationArtefact, from_id: str, to_id: str
    ) -> PlatformPair | None:
        index = self._artefact_pairs.get(artefact.complex_id)
        if index is None:
            index = {f"{p.from_platform_id}|{p.to_platform_id}": p for p in artefact.pairs}
            self._artefact_pairs[artefact.complex_id] = index
        return index.get(f"{from_id}|{to_id}")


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
