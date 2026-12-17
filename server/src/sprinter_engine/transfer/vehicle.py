"""Trains on the platform (decision D30): which way a train travels along a platform, where it
stops, where its doors are, and which coach puts you closest to a path.

Positions are distances along a platform's axis, the station map's ``position_m``
(``StationPlatform.axis_start`` is position 0, ``axis_end`` is position ``length_m``). A
direction is +1 when the train travels toward increasing positions and −1 toward decreasing
ones. Coaches and units are counted from the front, 1-based.

- ``travel_direction``: the trip's previous and next stops projected on the platform's axis
  (at the first or last stop, that stop's one neighbour and the platform's middle).
- ``stop_board_front``: the front stops at the stop board for the smallest coach count of at
  least the train's coaches, among the boards for its direction; with none that large, at the
  largest.
- ``align_published``: NS's platform items (stairs, escalators, lifts in the train's drawing)
  matched to the map's access points of the same kind, the drawing's direction fixed by the
  travel direction, the offset the median of the agreeing items.
- ``train_doors``: two doors per coach at ``DOOR_FRACTIONS`` of its length.
- ``train_at_platform``: NS's position where it is usable, else the stop boards, else None; only
  doors within the platform (0 to its length) are kept.
- ``position_trusted``: whether a position gives a change a known risk (``TRUSTED_ALIGN_ITEMS``,
  ``STOP_BOARD_RISK_KNOWN``).
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from statistics import median
from typing import Literal

from sprinter_contracts.station import AccessPoint, StationPlatform

from ..types import (
    Composition,
    Door,
    PlatformItem,
    PositionSource,
    TimetableSnapshot,
    TrainAtPlatform,
)
from .constants import (
    ALIGN_MIN_ITEMS,
    ALIGN_TOLERANCE_M,
    DOOR_FRACTIONS,
    MIN_AXIS_TRAVEL_M,
    STOP_BOARD_RISK_KNOWN,
    STOP_BOARD_SPREAD_M,
    TRUSTED_ALIGN_ITEMS,
)

Direction = Literal[1, -1]

EARTH_RADIUS_M = 6_371_000.0
MAX_ALIGN_ITEMS = 40
"""Platform items considered for an alignment (NS lists a handful per platform)."""


def _project(platform: StationPlatform, lat: float, lon: float) -> float | None:
    """Distance along the platform's axis of a point (a local flat projection), or None when the
    platform has no axis."""
    start, end = platform.axis_start, platform.axis_end
    if start is None or end is None:
        return None
    scale = math.radians(1) * EARTH_RADIUS_M
    cos_lat = math.cos(math.radians(start.lat))
    ax = (end.lon - start.lon) * cos_lat * scale
    ay = (end.lat - start.lat) * scale
    norm = math.hypot(ax, ay)
    if norm == 0:
        return None
    px = (lon - start.lon) * cos_lat * scale
    py = (lat - start.lat) * scale
    return (px * ax + py * ay) / norm


def _axis_length(platform: StationPlatform) -> float | None:
    end = platform.axis_end
    return None if end is None else _project(platform, end.lat, end.lon)


def _sign(delta: float) -> Direction | None:
    if abs(delta) < MIN_AXIS_TRAVEL_M:
        return None
    return 1 if delta > 0 else -1


def travel_direction(
    snapshot: TimetableSnapshot, event_idx: int, platform: StationPlatform
) -> Direction | None:
    """The direction along ``platform`` of the trip whose stop is ``event_idx``; None when the
    platform has no axis, the neighbouring stops lie too close along it, or the trip turns back
    here (its previous and next stops on the same side)."""
    events = snapshot.events
    if not 0 <= event_idx < events.length:
        return None
    trip = snapshot.trips[int(events.trip_idx[event_idx])]
    first, last = trip.first_event, trip.first_event + trip.event_count - 1

    def along(ev: int) -> float | None:
        p = snapshot.platforms[int(events.platform_idx[ev])]
        return _project(platform, p.lat, p.lon)

    length = _axis_length(platform)
    if length is None:
        return None
    here = length / 2
    before = along(event_idx - 1) if event_idx > first else None
    after = along(event_idx + 1) if event_idx < last else None
    if before is not None and after is not None:
        arriving, leaving = _sign(here - before), _sign(after - here)
        if arriving is not None and leaving is not None and arriving != leaving:
            return None
        return _sign(after - before)
    if before is not None:
        return _sign(here - before)
    if after is not None:
        return _sign(after - here)
    return None


def stop_board_front(platform: StationPlatform, direction: Direction, coaches: int) -> float | None:
    """Where the front of a train of ``coaches`` coaches stops by the stop boards (decision
    D30); None without a board for its direction, or when boards for the chosen count
    disagree."""
    want = "increasing" if direction > 0 else "decreasing"
    entries = [
        (count, board.position_m)
        for board in platform.stop_boards
        if board.direction == want
        for count in board.carriages
    ]
    if not entries or coaches < 1:
        return None
    large_enough = [count for count, _ in entries if count >= coaches]
    chosen = min(large_enough) if large_enough else max(count for count, _ in entries)
    positions = [position for count, position in entries if count == chosen]
    if max(positions) - min(positions) > STOP_BOARD_SPREAD_M:
        return None
    return sum(positions) / len(positions)


@dataclass(frozen=True, slots=True)
class AlignmentFit:
    """How NS's platform items fit the map: the front's position (None when refused), how many
    items agreed, and whether another offset fitted as well (``ambiguous``; only said of a fit
    with enough items)."""

    front_m: float | None
    agreeing: int
    ambiguous: bool


def _matches(
    usable: Sequence[PlatformItem], by_kind: dict[str, list[float]], offset: float, s: int
) -> list[tuple[float, int, float]]:
    """A one-to-one matching of items to access points for ``offset``: every pair within
    ``ALIGN_TOLERANCE_M``, closest first, each item and access point used once. Returns
    (distance, item index, the offset that item implies) per matched item."""
    pairs: list[tuple[float, int, str, int]] = []
    for i, item in enumerate(usable):
        target = offset + s * item.x_m
        positions = by_kind[item.kind]
        lo = bisect.bisect_left(positions, target - ALIGN_TOLERANCE_M)
        hi = bisect.bisect_right(positions, target + ALIGN_TOLERANCE_M)
        for j in range(lo, hi):
            pairs.append((abs(positions[j] - target), i, item.kind, j))
    pairs.sort()
    used_items: set[int] = set()
    # Access points are told apart by their index, never by their position: two of them can
    # lie at the same spot (and float rounding can make two nearby ones equal).
    used_points: set[tuple[str, int]] = set()
    out: list[tuple[float, int, float]] = []
    for distance, i, kind, j in pairs:
        if i in used_items or (kind, j) in used_points:
            continue
        used_items.add(i)
        used_points.add((kind, j))
        out.append((distance, i, by_kind[kind][j] - s * usable[i].x_m))
    return out


def fit_published(
    items: Sequence[PlatformItem],
    composition: Composition,
    direction: Direction,
    access_points: Sequence[AccessPoint],
) -> AlignmentFit:
    """NS's platform items fitted to the map's access points (see ``align_published``)."""
    if composition.rijrichting is None:
        return AlignmentFit(None, 0, False)
    s = direction if composition.rijrichting == "RECHTS" else -direction
    by_kind: dict[str, list[float]] = {}
    for ap in access_points:
        if ap.kind is not None and str(ap.kind) in ("stairs", "escalator", "lift"):
            by_kind.setdefault(str(ap.kind), []).append(ap.position_m)
    for positions in by_kind.values():
        positions.sort()
    usable = [it for it in items if it.kind in by_kind][:MAX_ALIGN_ITEMS]
    offsets = sorted({round(p - s * item.x_m, 3) for item in usable for p in by_kind[item.kind]})
    fits = [(offset, _matches(usable, by_kind, offset, s)) for offset in offsets]
    if not fits:
        return AlignmentFit(None, 0, False)
    best_offset, best = max(fits, key=lambda f: (len(f[1]), -sum(d for d, _, _ in f[1]), -f[0]))
    count = len(best)
    ambiguous = count >= ALIGN_MIN_ITEMS and any(
        len(m) >= count and abs(o - best_offset) > ALIGN_TOLERANCE_M for o, m in fits
    )
    if count < ALIGN_MIN_ITEMS or ambiguous:
        return AlignmentFit(None, count, ambiguous)
    offset = median(implied for _, _, implied in best)
    front_x = composition.length_m if composition.rijrichting == "RECHTS" else 0.0
    return AlignmentFit(offset + s * front_x, count, False)


def align_published(
    items: Sequence[PlatformItem],
    composition: Composition,
    direction: Direction,
    access_points: Sequence[AccessPoint],
) -> float | None:
    """The front's position from NS's platform items, or None when NS gives no drawing
    direction, fewer than ``ALIGN_MIN_ITEMS`` items agree with the map within
    ``ALIGN_TOLERANCE_M``, or the fit is ambiguous.

    In the drawing the train spans 0 to its length; with ``RECHTS`` its front is the right end.
    An item at ``x`` lies at ``offset + s × x`` along the platform, ``s`` = +1 when the drawing's
    x grows in the direction of travel and −1 otherwise. Every pairing of an item with an access
    point of its kind proposes an offset. For each, items and access points of the same kind
    are matched one to one (closest pairs first, within the tolerance). The offset with the most
    matched items (then the smallest total distance) wins, refined to the median of what its
    matched items imply; it is refused when an offset more than the tolerance away matches as
    many items (equally spaced stairs, for example)."""
    return fit_published(items, composition, direction, access_points).front_m


def train_doors(
    front_m: float,
    direction: Direction,
    composition: Composition,
    source: PositionSource,
    agreeing: int = 0,
) -> TrainAtPlatform:
    """The doors of a train whose front stands at ``front_m``. With NS's drawing direction the
    units are laid out from the front with their own lengths; without it the coaches share the
    length equally, and a coach's unit is known only for a train of one unit."""
    units = composition.units
    total = sum(u.coaches for u in units)
    doors: list[Door] = []
    if composition.rijrichting is not None:
        ordered = tuple(reversed(units)) if composition.rijrichting == "RECHTS" else units
        start = 0.0
        coach = 0
        for unit_no, unit in enumerate(ordered, start=1):
            length = unit.length_m / unit.coaches
            for k in range(unit.coaches):
                coach += 1
                begin = start + k * length
                for f in DOOR_FRACTIONS:
                    doors.append(Door(coach, unit_no, front_m - direction * (begin + f * length)))
            start += unit.length_m
        unit_ids = tuple(u.unit_id for u in ordered)
    else:
        length = composition.length_m / total
        unit_of: int | None = 1 if len(units) == 1 else None
        for k in range(total):
            for f in DOOR_FRACTIONS:
                doors.append(Door(k + 1, unit_of, front_m - direction * (k + f) * length))
        unit_ids = ()
    return TrainAtPlatform(
        source=source,
        coaches=total,
        units=len(units),
        doors=tuple(doors),
        unit_ids=unit_ids,
        agreeing=agreeing,
    )


def train_at_platform(
    snapshot: TimetableSnapshot,
    event_idx: int,
    platform: StationPlatform,
    composition: Composition,
    items: Sequence[PlatformItem] = (),
) -> TrainAtPlatform | None:
    """The train of stop ``event_idx`` on ``platform`` (decision D30): NS's published position
    where its items agree with the map, otherwise the stop boards; None when neither gives one,
    the direction is unknown, or no door lies on the platform (within 0 and its length)."""
    direction = travel_direction(snapshot, event_idx, platform)
    if direction is None or not composition.units:
        return None
    coaches = sum(u.coaches for u in composition.units)
    source: PositionSource = "ns"
    fit = fit_published(items, composition, direction, platform.access_points)
    front = fit.front_m
    if front is None:
        source = "stop-board"
        front = stop_board_front(platform, direction, coaches)
    if front is None:
        return None
    train = train_doors(
        front, direction, composition, source, fit.agreeing if source == "ns" else 0
    )
    # A known direction means the platform has an axis, so it has a length.
    length = platform.length_m if platform.length_m is not None else _axis_length(platform) or 0
    doors = tuple(d for d in train.doors if 0 <= d.position_m <= length)
    return None if not doors else replace(train, doors=doors)


def nearest_door(
    train: TrainAtPlatform, position_m: float, unit: int | None = None, coach: int | None = None
) -> Door | None:
    """The door nearest ``position_m`` (of ``unit`` and of ``coach`` when given; None when the
    train has no such door)."""
    best: Door | None = None
    for door in train.doors:
        if (unit is not None and door.unit != unit) or (coach is not None and door.coach != coach):
            continue
        if best is None or abs(door.position_m - position_m) < abs(best.position_m - position_m):
            best = door
    return best


def position_trusted(train: TrainAtPlatform) -> bool:
    """Whether a train's position gives a change a known risk: an NS position with at least
    ``TRUSTED_ALIGN_ITEMS`` agreeing items, or a stop-board position while
    ``STOP_BOARD_RISK_KNOWN``."""
    if train.source == "ns":
        return train.agreeing >= TRUSTED_ALIGN_ITEMS
    return STOP_BOARD_RISK_KNOWN


def unit_by_id(train: TrainAtPlatform, unit_id: str | None) -> int | None:
    """The unit (counted from the front) with NS's unit number ``unit_id``; None when the
    units' order or that number is not known."""
    if unit_id is None:
        return None
    for i, known in enumerate(train.unit_ids, start=1):
        if known == unit_id:
            return i
    return None
