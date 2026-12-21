"""Engine types: the snapshot, profiles, transfer estimates, risk, queries and results.

Frozen slotted dataclasses with snake_case fields. ``serialize.to_json`` turns any of them into
camelCase JSON.

Conventions:
- Times are ``Epoch`` (UTC seconds). Local time is for messages only.
- Inside the engine, stations, platforms and trips are addressed by row index (``*_idx``) into
  the snapshot; queries and results also carry string ids.
- ``None`` means "explicitly unknown": the engine never invents a value.
- Boundary types produced by Python builders (``PathFeatures``, ``StationArtefact``,
  ``ModeConfig``, ``DelayModel``, ``RealtimeOverlay``) are the pydantic contracts themselves.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, cast, overload

import numpy as np
import numpy.typing as npt

from sprinter_contracts.modes import ModeConfig
from sprinter_contracts.station import PathFeatures

from .columns import SortedIndex, StringColumn, readonly

Epoch = int
"""UTC seconds since 1970-01-01."""
Seconds = float
ServiceDate = str
Mode = str
ProfileId = str

I32 = npt.NDArray[np.int32]
U8 = npt.NDArray[np.uint8]
F64 = npt.NDArray[np.float64]
I64 = npt.NDArray[np.int64]

# ---------------------------------------------------------------------------------------------
# Timetable snapshot
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Complex:
    id: str
    name: str
    lat: float
    lon: float
    iff_code: str | None
    standard_change_s: int | None
    """NS's official standard change time (IFF), or None when unknown."""
    other_names: tuple[str, ...] = ()
    """Names of the stop areas merged into the complex that differ from ``name``."""


@dataclass(frozen=True, slots=True)
class Platform:
    id: str
    complex_idx: int
    code: str | None
    """'5a', '11b', tram 'A'; None for metro stops and most tram stops, which have no platform
    code in GTFS-NL."""
    mode: Mode
    lat: float
    lon: float


@dataclass(frozen=True, slots=True)
class Route:
    id: str
    agency_id: str | None
    short_name: str | None
    long_name: str | None
    mode: Mode


@dataclass(frozen=True, slots=True)
class Trip:
    """One run of a trip on one service date."""

    id: str
    """'<gtfs_trip_id>@<YYYYMMDD>'"""
    gtfs_trip_id: str
    route_idx: int
    service_date: ServiceDate
    train_number: str | None
    realtime_trip_id: str | None
    headsign: str | None
    product: str | None
    first_event: int
    event_count: int


@dataclass(frozen=True, slots=True, eq=False)
class TripTable(Sequence[Trip]):
    """The snapshot's trips as columns, one row per trip (the fields of ``Trip``). Indexing gives
    a ``Trip`` built from the row (a slice gives a tuple of them); ``id_index`` finds a trip's
    row by its id. Numeric columns are read-only numpy arrays, string columns
    ``StringColumn``s."""

    id: StringColumn
    gtfs_trip_id: StringColumn
    route_idx: I32
    service_date: StringColumn
    train_number: StringColumn
    realtime_trip_id: StringColumn
    headsign: StringColumn
    product: StringColumn
    first_event: I32
    event_count: I32
    _index: list[TripIndex] = field(default_factory=list, init=False, repr=False)

    def __post_init__(self) -> None:
        for name in ("route_idx", "first_event", "event_count"):
            object.__setattr__(self, name, readonly(getattr(self, name), np.int32))

    @classmethod
    def of(cls, trips: Iterable[Trip]) -> TripTable:
        rows = list(trips)
        return cls(
            id=StringColumn.of(t.id for t in rows),
            gtfs_trip_id=StringColumn.of(t.gtfs_trip_id for t in rows),
            route_idx=np.array([t.route_idx for t in rows], dtype=np.int32),
            service_date=StringColumn.of(t.service_date for t in rows),
            train_number=StringColumn.of(t.train_number for t in rows),
            realtime_trip_id=StringColumn.of(t.realtime_trip_id for t in rows),
            headsign=StringColumn.of(t.headsign for t in rows),
            product=StringColumn.of(t.product for t in rows),
            first_event=np.array([t.first_event for t in rows], dtype=np.int32),
            event_count=np.array([t.event_count for t in rows], dtype=np.int32),
        )

    def __len__(self) -> int:
        return len(self.route_idx)

    @overload
    def __getitem__(self, i: int) -> Trip: ...
    @overload
    def __getitem__(self, i: slice) -> tuple[Trip, ...]: ...
    def __getitem__(self, i: int | slice) -> Trip | tuple[Trip, ...]:
        if isinstance(i, slice):
            return tuple(self[r] for r in range(*i.indices(len(self))))
        if i < 0:
            i += len(self)
        if not 0 <= i < len(self):
            raise IndexError("trip index out of range")
        return Trip(
            id=cast(str, self.id[i]),
            gtfs_trip_id=cast(str, self.gtfs_trip_id[i]),
            route_idx=int(self.route_idx[i]),
            service_date=cast(str, self.service_date[i]),
            train_number=self.train_number[i],
            realtime_trip_id=self.realtime_trip_id[i],
            headsign=self.headsign[i],
            product=self.product[i],
            first_event=int(self.first_event[i]),
            event_count=int(self.event_count[i]),
        )

    def __iter__(self) -> Iterator[Trip]:
        return (self[i] for i in range(len(self)))

    @property
    def id_index(self) -> TripIndex:
        """Trip id → row, built on first use and kept with the table."""
        if not self._index:
            self._index.append(TripIndex(self.id))
        return self._index[0]

    @property
    def nbytes(self) -> int:
        strings = (
            self.id, self.gtfs_trip_id, self.service_date, self.train_number,
            self.realtime_trip_id, self.headsign, self.product,
        )  # fmt: skip
        numbers = (self.route_idx, self.first_event, self.event_count)
        return sum(s.nbytes for s in strings) + sum(int(a.nbytes) for a in numbers)


class TripIndex(Mapping[str, int]):
    """Trip id → row in the trips table, as ``{t.id: i for i, t in enumerate(trips)}`` would
    answer (the last row wins for an id given twice), searched in the id column instead of held
    in a dict. ``find`` looks up many ids at once."""

    __slots__ = ("_ids", "_sorted")

    def __init__(self, ids: StringColumn) -> None:
        self._ids = ids
        self._sorted = SortedIndex(ids)

    def find(self, ids: Sequence[str]) -> I32:
        """Per id, its row (-1 when there is no such trip)."""
        return self._sorted.find(ids)

    def find_encoded(self, offsets: I64, data: U8) -> I32:
        """``find`` for ids given as UTF-8 bytes in one array with ``len + 1`` offsets."""
        return self._sorted.find_encoded(offsets, data)

    def __getitem__(self, trip_id: str) -> int:
        row = self._sorted.get(trip_id) if isinstance(trip_id, str) else None
        if row is None:
            raise KeyError(trip_id)
        return row

    def get(self, trip_id: str, default: Any = None) -> Any:
        row = self._sorted.get(trip_id) if isinstance(trip_id, str) else None
        return default if row is None else row

    def __contains__(self, trip_id: object) -> bool:
        return isinstance(trip_id, str) and self._sorted.get(trip_id) is not None

    def __iter__(self) -> Iterator[str]:
        seen = self._sorted
        for row in range(len(self._ids)):
            trip_id = self._ids[row]
            if trip_id is not None and seen.get(trip_id) == row:
                yield trip_id

    def __len__(self) -> int:
        return sum(1 for _ in self)


@dataclass(frozen=True, slots=True)
class StopEvents:
    """Stop events as parallel columns. Row i = one stop of one trip. Times are epochs (whole
    seconds) as float64, the type the search reads. The columns are read-only numpy arrays,
    converted to these types when given otherwise."""

    trip_idx: I32
    seq: I32
    platform_idx: I32
    arrival: F64
    departure: F64
    pickup: U8
    """GTFS pickup_type: 0 = can board."""
    drop_off: U8
    """GTFS drop_off_type: 0 = can alight."""
    timepoint: U8
    """GTFS timepoint: 1 = the published times are exact, 0 = they are an estimate (decision
    D32: a bus may leave such a stop early)."""

    def __post_init__(self) -> None:
        for name, dtype in _EVENT_TYPES:
            object.__setattr__(self, name, readonly(getattr(self, name), dtype))

    @property
    def length(self) -> int:
        return len(self.trip_idx)


_EVENT_TYPES = (
    ("trip_idx", np.int32), ("seq", np.int32), ("platform_idx", np.int32),
    ("arrival", np.float64), ("departure", np.float64),
    ("pickup", np.uint8), ("drop_off", np.uint8), ("timepoint", np.uint8),
)  # fmt: skip


@dataclass(frozen=True, slots=True)
class ChangeRule:
    """An official change rule from GTFS transfers.txt (NS IFF changes.dat)."""

    from_platform_idx: int
    to_platform_idx: int
    from_trip_idx: int | None
    """None = any trip."""
    to_trip_idx: int | None
    transfer_type: Literal[0, 1, 2, 3]
    """0 allowed, 1 timed (onward may wait), 2 minimum time, 3 not possible."""
    min_transfer_time_s: int | None


@dataclass(frozen=True, slots=True, eq=False, weakref_slot=True)
class TimetableSnapshot:
    id: str
    service_dates: tuple[ServiceDate, ...]
    valid_from: Epoch
    valid_to: Epoch
    modes: ModeConfig
    complexes: tuple[Complex, ...]
    platforms: tuple[Platform, ...]
    routes: tuple[Route, ...]
    trips: TripTable
    """Given as a sequence of ``Trip``, it is stored as a ``TripTable``."""
    events: StopEvents
    change_rules: tuple[ChangeRule, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.trips, TripTable):
            object.__setattr__(self, "trips", TripTable.of(self.trips))


# ---------------------------------------------------------------------------------------------
# Mobility profile
# ---------------------------------------------------------------------------------------------

EscalatorMode = Literal["stand", "walk", "run"]


@dataclass(frozen=True, slots=True)
class EscalatorUse:
    mode: EscalatorMode
    added_speed_mps: float
    """Your speed on top of the belt."""


@dataclass(frozen=True, slots=True)
class MobilityProfile:
    id: ProfileId
    label: str
    flat_pace_mps: float
    """Horizontal pace on the flat, m/s."""
    stair_up_mps: float
    """Stairs: vertical metres per second going up / down."""
    stair_down_mps: float
    escalator: EscalatorUse
    alight_s: float
    """From the train stopping to you standing on the platform."""
    personal_reserve_s: float
    respect_door_close_lead: bool
    """Plan with the operator's door-close lead (decision M11, off by default)."""
    lift_policy: Literal["only-if-no-alternative"] = "only-if-no-alternative"
    confidence_floor: float | None = None
    """Hide aggressive options below this chance of making it (None = show everything)."""


# ---------------------------------------------------------------------------------------------
# Trains on the platform (decision D30)
# ---------------------------------------------------------------------------------------------

PositionSource = Literal["ns", "stop-board"]
"""Where a train's position along the platform comes from: NS's published platform items
aligned to the station map (``ns``), or the stop-board rule (``stop-board``)."""
Rijrichting = Literal["RECHTS", "LINKS"]
"""NS Virtual Train's drawing direction: the train travels to the right (its front is the right
end of the drawing) or to the left."""


@dataclass(frozen=True, slots=True)
class TrainUnit:
    """One unit of a train (NS ``materieeldeel``): coaches cannot be walked through between
    units."""

    coaches: int
    length_m: float
    unit_id: str | None
    """NS's unit number (``materieelnummer``), when known: the same unit at another station."""

    def __post_init__(self) -> None:
        if self.coaches < 1 or not (math.isfinite(self.length_m) and self.length_m > 0):
            raise ValueError("a unit has at least one coach and a finite positive length")


@dataclass(frozen=True, slots=True)
class Composition:
    """A train's composition at one station, in NS's drawing order (left to right)."""

    units: tuple[TrainUnit, ...]
    length_m: float
    rijrichting: Rijrichting | None
    """Which end is the front in the drawing; None when NS does not say (then the units' order
    from the front is not known)."""

    def __post_init__(self) -> None:
        if not (math.isfinite(self.length_m) and self.length_m > 0):
            raise ValueError("a composition has a finite positive length")


@dataclass(frozen=True, slots=True)
class PlatformItem:
    """A platform feature NS publishes next to the train (``perronVoorzieningen``): its kind and
    the centre's distance from the drawing's left end, in metres."""

    kind: Literal["stairs", "escalator", "lift"]
    x_m: float


@dataclass(frozen=True, slots=True)
class Door:
    coach: int
    """1-based, counted from the front."""
    unit: int | None
    """1-based, counted from the front; None when the units' order is not known."""
    position_m: float
    """Along the platform's axis (the station map's ``position_m``)."""


@dataclass(frozen=True, slots=True)
class TrainAtPlatform:
    """Where a train's doors are along one platform."""

    source: PositionSource
    coaches: int
    units: int
    doors: tuple[Door, ...]
    unit_ids: tuple[str | None, ...]
    """NS's unit numbers from the front; empty when the units' order is not known."""
    agreeing: int = 0
    """NS's platform items that agreed with the map (``source`` ``ns``); 0 for the stop boards."""


@dataclass(frozen=True, slots=True)
class TransferVehicles:
    """The trains of one change on their platforms (any side may be unknown)."""

    inbound: TrainAtPlatform | None
    onward: TrainAtPlatform | None
    onward_unit: int | None = None
    """Board only this unit of the onward train (counted from its front): the next change needs
    it. None: any door."""
    onward_coach: int | None = None
    """Board only this coach of the onward train (counted from its front): the next change
    advises it, and the train's units cannot be told apart. None: any door (or ``onward_unit``)."""


# ---------------------------------------------------------------------------------------------
# Transfer model
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TransferContext:
    complex_idx: int
    from_platform_idx: int
    to_platform_idx: int
    profile: MobilityProfile
    at: Epoch
    """Arrival time of the inbound train (for time-of-day corrections)."""
    inbound_trip_idx: int
    onward_trip_idx: int
    vehicles: TransferVehicles | None = None
    """Where the trains stand along the platforms (decision D30). The search never sets it: its
    estimates assume the best door."""


@dataclass(frozen=True, slots=True)
class TransferBreakdown:
    """Each term of t_needed, in seconds."""

    alight: float
    on_platform: float
    horizontal: float
    vertical: float
    gates: float
    door_lead: float
    reserve: float
    calibration: float


TextParam = int | float | str | None
"""A parameter of a coded text: a number, an epoch, an id, a train number or a name."""
TextParams = Mapping[str, TextParam]
"""A coded text's parameters by name (read-only for the engine's shared constants)."""


@dataclass(frozen=True, slots=True)
class Assumption:
    """An assumption of a transfer estimate (decision D27): a stable ``code`` with its
    ``params``, and the English sentence (``text``). ``sprinter_contracts.texts`` lists every
    code with its parameters."""

    code: str
    params: TextParams = field(hash=False)
    text: str


@dataclass(frozen=True, slots=True)
class LearnedCorrection:
    """What calibration put into a personal estimate (its seconds are ``breakdown.calibration``)."""

    speed_factor: float
    """α for the profile (1 = the model as it is)."""
    speed_outcomes: float
    """Logged outcomes behind α, weighted by age."""
    pair_correction_s: float
    """β for the platform pair at the time bucket used; 0 without an entry."""
    pair_outcomes: float
    """Logged outcomes behind β, weighted by age; 0 without an entry."""


@dataclass(frozen=True, slots=True)
class TransferEstimate:
    seconds: float
    sigma_s: float
    breakdown: TransferBreakdown
    path: PathFeatures
    geometry: str
    assumptions: tuple[Assumption, ...]
    safety_flags: tuple[str, ...]
    learned: LearnedCorrection | None = None
    """Set on personal estimates that calibration changed (None otherwise)."""


# ---------------------------------------------------------------------------------------------
# Risk
# ---------------------------------------------------------------------------------------------

RiskBand = Literal["high", "medium", "low", "unknown"]


@dataclass(frozen=True, slots=True)
class RiskDriver:
    """Why a risk is what it is (decision D27): its ``kind``, the English sentence
    (``detail``), and a stable ``code`` (the kind, or the kind and a variant) with its
    ``params``. ``sprinter_contracts.texts`` lists every code with its parameters."""

    kind: str
    detail: str
    code: str
    params: TextParams = field(hash=False)


@dataclass(frozen=True, slots=True)
class Risk:
    p_make: float | None
    """Probability of making it, or None when it cannot be estimated honestly."""
    band: RiskBand
    drivers: tuple[RiskDriver, ...]


@dataclass(frozen=True, slots=True)
class LiveInput:
    inbound_delay_s: float
    age_s: float


@dataclass(frozen=True, slots=True)
class RiskInput:
    slack_s: float
    needed: TransferEstimate
    complex_idx: int
    inbound_trip_idx: int
    onward_trip_idx: int
    at: Epoch
    live: LiveInput | None = None
    from_platform_idx: int | None = None
    to_platform_idx: int | None = None
    platform_confirmed: bool | None = None
    """False when realtime data exists but did not confirm the platforms; None = no statement."""
    unvalidated_positions: tuple[PositionSource, ...] = ()
    """The sources of train positions the estimate used that do not give a known risk
    (``transfer.vehicle.position_trusted``; decision D30)."""
    onward_timepoint: bool = field(kw_only=True)
    """False when the onward trip's published departure where it is boarded is an estimate
    (``StopEvents.timepoint`` 0; decision D32). Required (keyword only), so no caller can
    leave it out and have an approximate bus time count as exact."""


# ---------------------------------------------------------------------------------------------
# Calibration
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PersonalCalibration:
    alpha: float
    n: float


@dataclass(frozen=True, slots=True)
class PairCalibrationEntry:
    beta_s: float
    sigma_s: float
    n: float


@dataclass(frozen=True, slots=True, eq=False)
class CalibrationState:
    personal: dict[ProfileId, PersonalCalibration] = field(default_factory=dict)
    """Multiplier on movement time per profile (1 = model as-is)."""
    pairs: dict[str, PairCalibrationEntry] = field(default_factory=dict)
    """Additive correction per ``complexId|fromPlatformId|toPlatformId|timeBucket``."""
    version: Literal[1] = 1


# ---------------------------------------------------------------------------------------------
# Queries and results
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Query:
    """A journey question: leave at or after ``depart_after``, or arrive by ``arrive_by``
    (exactly one of the two is set; ``ValueError`` otherwise)."""

    from_: str
    """Complex id of the origin (``from`` in JSON)."""
    to: str
    depart_after: Epoch | None
    """Leave at or after this time; None in an arrive-by query."""
    window_s: int
    """How many seconds of departures to consider: from ``depart_after`` on, or (arrive by)
    those ending at the latest departure that could still arrive by ``arrive_by`` (decision
    D24, docs/engine.md)."""
    profile: MobilityProfile
    max_transfers: int
    arrive_by: Epoch | None = None
    """Arrive at or before this time (the deadline); None in a depart-after query."""
    earlier_s: int = 0
    """Leaving after: also consider departures up to this many seconds before ``depart_after``,
    but none before the caller's clock (decision M17). Ignored when arriving by."""
    modes: tuple[Mode, ...] | None = None
    """The modes whose trips the search may board (decision D34), sorted and each once; None:
    every mode. The official options, the bets and their fallbacks all keep to them."""

    def __post_init__(self) -> None:
        if (self.depart_after is None) == (self.arrive_by is None):
            raise ValueError("a query has either depart_after or arrive_by, not both or neither")
        if self.earlier_s < 0:
            raise ValueError("earlier_s must not be negative")
        if self.modes is not None and (
            not self.modes or list(self.modes) != sorted(set(self.modes))
        ):
            raise ValueError("modes must be None or a non-empty sorted tuple, each mode once")


@dataclass(frozen=True, slots=True)
class PlatformState:
    planned_idx: int
    actual_idx: int | None
    confirmed: bool


@dataclass(frozen=True, slots=True)
class RideLeg:
    trip_idx: int
    trip_id: str
    train_number: str | None
    mode: Mode
    from_: PlatformState
    to: PlatformState
    departure: Epoch
    arrival: Epoch
    kind: Literal["ride"] = "ride"


SlackBand = int
"""0: slack ≥ 120 s, 1: 60–120 s, 2: 30–60 s, 3: 0–30 s, 4: below 0 s (the change does not fit;
only an itinerary refined with the trains' positions has it, a search never)."""


@dataclass(frozen=True, slots=True)
class ItinerarySummary:
    departure: Epoch
    arrival: Epoch
    transfers: int
    train_numbers: tuple[str | None, ...]


@dataclass(frozen=True, slots=True)
class Fallback:
    itinerary: ItinerarySummary | None
    arrival: Epoch | None
    cost_vs_plan_s: float | None
    cost_vs_baseline_s: float | None


@dataclass(frozen=True, slots=True)
class TransferLeg:
    complex_idx: int
    inbound_trip_idx: int
    onward_trip_idx: int
    from_: PlatformState
    to: PlatformState
    available_s: float
    needed: TransferEstimate
    conservative_needed_s: float | None
    slack_s: float
    required_pace_mps: float | None
    tight: bool
    risk: Risk
    fallback: Fallback | None
    personal_needed: TransferEstimate | None
    kind: Literal["transfer"] = "transfer"


Leg = RideLeg | TransferLeg


@dataclass(frozen=True, slots=True)
class Bet:
    """docs/risk-model.md, "The bet". Depart after: the saving is the earlier arrival. Arrive by
    (decision D24): the saving is the later departure, and ``late_if_missed_s`` says how late
    the latest fallback arrives."""

    p_make: float | None
    saving_if_made_s: float | None
    """None only in an arrive-by plan without an official journey arriving in time."""
    cost_if_missed_vs_baseline_s: float | None
    expected_saving_s: float | None
    free_bet: bool
    late_if_missed_s: float | None = None
    """Arrive by: the latest fallback arrival minus the deadline (≤ 0: still in time); None when
    a fallback is missing, and always in a depart-after query."""


@dataclass(frozen=True, slots=True)
class Itinerary:
    kind: Literal["baseline", "aggressive"]
    legs: tuple[Leg, ...]
    departure: Epoch
    arrival: Epoch
    transfers: int
    worst_slack_band: SlackBand
    saving_s: float | None
    """Aggressive options: the time gained against the official reference (depart after: the
    earlier arrival; arrive by: the later departure); None without a reference."""
    bet: Bet | None
    label: Literal["baseline", "sprinter-estimate"]


@dataclass(frozen=True, slots=True)
class SearchDiagnostics:
    runs: int
    rounds: int
    labels: int
    boardings: int


@dataclass(frozen=True, slots=True)
class DepartureWindow:
    """The departures from the origin a search considered (both ends included)."""

    start: Epoch
    end: Epoch


@dataclass(frozen=True, slots=True)
class SearchResult:
    baseline: tuple[Itinerary, ...]
    aggressive: tuple[Itinerary, ...]
    diagnostics: SearchDiagnostics
    asked_at: Epoch
    """The moment the realtime data's age is measured against (decision M9): depart after,
    ``depart_after``, or the caller's ``now`` when that is later; arrive by, the window's start
    (no earlier than ``now``)."""
    window: DepartureWindow | None = None
    """Depart after: ``depart_after`` to ``depart_after + window_s``. Arrive by: ``window_s``
    seconds ending at the deadline minus the shortest travel time the timetable allows, and
    starting no earlier than the caller's ``now``. None when no departure can arrive in time
    (the window would end before ``now``, or no rides connect the stations) and for one
    station to itself."""
    arrive_by_empty: Literal["past", "unreachable"] | None = None
    """Arrive by, when nothing is found: ``past``, nothing leaving at ``now`` or later arrives
    by the deadline (no train you can still take arrives by then): the window would end before
    ``now`` (``window`` None), or ``now`` cut the window's start and what is left of it holds no
    journey in time; ``unreachable``, no sequence of rides in the timetable connects the two
    stations. None otherwise, also when a window that ``now`` did not cut holds no journey."""


@dataclass(frozen=True, slots=True)
class ExpectedTransfer:
    complex_id: str
    arrive_trip_id: str
    depart_trip_id: str


@dataclass(frozen=True, slots=True)
class TransferDiagnosis:
    """Why an expected transfer was or wasn't found. Which fields are set depends on ``kind``:
    ``itinerary`` (found, dominated-by, saves-no-time: the official itinerary that leaves no
    earlier and arrives as early, decision M12; below-confidence-floor: the pass-2 bet that
    matches or beats the best journey through the transfer and is not shown, which need not use
    the transfer itself), ``p_make`` and ``floor`` (below-confidence-floor: the bet's chance of
    making all its transfers and the profile's confidence floor), ``trip_id``
    (trip-not-in-snapshot), ``detail`` with its ``code`` and ``params`` (outside-window,
    no-path; decision D27), ``needed_transfers`` (max-transfers), ``available_s`` and ``needed``
    (infeasible)."""

    kind: Literal[
        "found",
        "trip-not-in-snapshot",
        "outside-window",
        "max-transfers",
        "no-path",
        "infeasible",
        "dominated-by",
        "saves-no-time",
        "below-confidence-floor",
    ]
    itinerary: Itinerary | None = None
    trip_id: str | None = None
    detail: str | None = None
    needed_transfers: int | None = None
    """Transfers a journey through the expected transfer needs at least (max-transfers); the
    JSON key is ``needed``."""
    available_s: float | None = None
    needed: TransferEstimate | None = None
    p_make: float | None = None
    floor: float | None = None
    code: str | None = None
    """The stable code of ``detail`` (``sprinter_contracts.texts``)."""
    params: TextParams | None = field(default=None, hash=False)
