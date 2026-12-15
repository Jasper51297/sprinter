"""Which coach to ride in (decision D30): ``POST /api/coach`` and the trains' positions for
``POST /api/reestimate``.

**Compositions** come from NS Virtual Train (``sprinter_data.ns``) with the server's NS key, one
call per train and station, through ``CoachService``: answers are kept in memory for
``COMPOSITION_TTL_S`` and NS's refusals (and answers the parser refuses) for ``REFUSAL_TTL_S``,
with one call per train and station at a time. Each call first asks ``budget`` with the account
it is made for (the coach advice's own NS budget, ``limits.py``); when it is spent the request
answers 429. All calls of one request together wait at most ``FETCH_DEADLINE_S``; a train whose
answer did not come in time has no advice. NS answers with a length only for today's trains
(Europe/Amsterdam), so only trains whose service date is today are asked for.

**A request** (``plan`` then ``answer``, both in the engine's threadpool): the itinerary's rides
are found in the timetable in service (409 ``snapshot-changed`` for another snapshot, 422 when a
ride or change does not belong to it). For each change the arriving train is placed on its
platform and the departing one on its own (``sprinter_engine.transfer.vehicle``), from the last
change to the first, so that boarding a train whose next change needs one of its units counts
the walk to a door of that unit (matched by NS's unit number). A bet is then built again by the
engine's own code (``SprinterEngine.refine``): estimates, slack, risk and bet; an official
option gets only its ``personalNeeded`` again. When no position was used, the itinerary is
answered as it was sent.

Train numbers stay in POST bodies and in memory; nothing here logs them.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from sprinter_contracts.coach import CoachRequest, CoachUnavailable
from sprinter_contracts.search import Fallback as FallbackContract
from sprinter_contracts.search import ReestimateRequest, RideLeg, TransferLeg
from sprinter_contracts.station import StationArtefact, StationPlatform
from sprinter_data.ns.client import STATION_CODE, TRAIN_NUMBER, NsApiError, NsClient
from sprinter_data.ns.virtual_train import VirtualTrain, parse_virtual_train
from sprinter_engine.engine import ChangeStops, SprinterEngine
from sprinter_engine.search.journey import Ride
from sprinter_engine.serialize import to_json
from sprinter_engine.transfer.geometry import base_number
from sprinter_engine.transfer.vehicle import train_at_platform, unit_by_id
from sprinter_engine.types import (
    Fallback,
    ItinerarySummary,
    MobilityProfile,
    TimetableSnapshot,
    TrainAtPlatform,
    TransferVehicles,
)

from .errors import ApiProblem

log = logging.getLogger("sprinter.coach")
AMS = ZoneInfo("Europe/Amsterdam")
COMPOSITION_TTL_S = 120.0
REFUSAL_TTL_S = 60.0
FETCH_DEADLINE_S = 8.0
NS_TIMEOUT_S = 5.0
MAX_CACHED = 2000
"""Compositions kept at most (the oldest go first)."""


@dataclass(frozen=True, slots=True)
class TrainKey:
    """One train at one station on one service date."""

    service_date: str
    number: str
    station: str
    """The station's NS code, lower case (``ut``)."""


class CoachBudgetSpent(Exception):
    """The coach advice's NS budget (the account's share, or the server's) is spent for now."""

    def __init__(self, retry_after_s: int) -> None:
        super().__init__("NS call budget spent")
        self.retry_after_s = retry_after_s


class CoachService:
    """Compositions from NS Virtual Train, cached in memory (see the module docstring)."""

    def __init__(
        self,
        ns: NsClient,
        *,
        budget: Callable[[str], int | None] = lambda account: None,
        monotonic: Callable[[], float] = time.monotonic,
        deadline_s: float = FETCH_DEADLINE_S,
    ) -> None:
        self._ns = ns
        self._budget = budget
        self._monotonic = monotonic
        self._deadline_s = deadline_s
        self._cache: dict[TrainKey, tuple[float, VirtualTrain | None]] = {}
        self._locks: dict[TrainKey, asyncio.Lock] = {}

    def cached(self, key: TrainKey) -> VirtualTrain | None:
        """A composition already held and still fresh; never asks NS."""
        hit = self._cache.get(key)
        if hit is None or hit[1] is None:
            return None
        return hit[1] if self._monotonic() - hit[0] < COMPOSITION_TTL_S else None

    def _fresh(self, key: TrainKey, now: float) -> tuple[bool, VirtualTrain | None]:
        hit = self._cache.get(key)
        if hit is None:
            return False, None
        ttl = COMPOSITION_TTL_S if hit[1] is not None else REFUSAL_TTL_S
        return (True, hit[1]) if now - hit[0] < ttl else (False, None)

    def _keep(self, key: TrainKey, now: float, value: VirtualTrain | None) -> None:
        self._cache = {
            k: v
            for k, v in self._cache.items()
            if now - v[0] < (COMPOSITION_TTL_S if v[1] is not None else REFUSAL_TTL_S)
        }
        if len(self._cache) >= MAX_CACHED:
            for old in sorted(self._cache, key=lambda k: self._cache[k][0])[
                : len(self._cache) - MAX_CACHED + 1
            ]:
                del self._cache[old]
        self._cache[key] = (now, value)

    async def _one(self, key: TrainKey, account: str) -> VirtualTrain | None:
        known, value = self._fresh(key, self._monotonic())
        if known:
            return value
        lock = self._locks.setdefault(key, asyncio.Lock())
        try:
            async with lock:  # one NS call per train and station even under concurrent requests
                known, value = self._fresh(key, self._monotonic())
                if known:
                    return value
                retry_after = self._budget(account)
                if retry_after is not None:
                    raise CoachBudgetSpent(retry_after)
                try:
                    response = await self._ns.virtual_train(key.number, key.station)
                except NsApiError:
                    self._keep(key, self._monotonic(), None)
                    return None
                except (httpx.HTTPError, ValueError) as exc:
                    log.info("composition not fetched (%s)", type(exc).__name__)
                    return None
                parsed = parse_virtual_train(response.json)
                self._keep(key, self._monotonic(), parsed)
                return parsed
        finally:
            if not lock.locked() and self._locks.get(key) is lock:
                del self._locks[key]

    async def trains(
        self, keys: Sequence[TrainKey], account: str
    ) -> dict[TrainKey, VirtualTrain | None]:
        """The compositions of ``keys`` for ``account`` (None where there is none, or none in
        time). ``CoachBudgetSpent`` when the NS budget refused a call."""
        if not keys:
            return {}
        tasks = {key: asyncio.create_task(self._one(key, account)) for key in dict.fromkeys(keys)}
        done, pending = await asyncio.wait(tasks.values(), timeout=self._deadline_s)
        for task in pending:
            task.cancel()
        out: dict[TrainKey, VirtualTrain | None] = {}
        spent: list[int] = []
        for key, task in tasks.items():
            if task not in done:
                out[key] = None
                continue
            exc = task.exception()
            if isinstance(exc, CoachBudgetSpent):
                spent.append(exc.retry_after_s)
            elif exc is not None:
                raise exc
            else:
                out[key] = task.result()
        if spent:
            raise CoachBudgetSpent(max(spent))
        return out


# -- one request ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Side:
    """One train of a change: its key at NS (None when it has none) or why not."""

    key: TrainKey | None
    unavailable: CoachUnavailable | None
    platform: StationPlatform | None
    event: int
    platform_idx: int


@dataclass(frozen=True, slots=True)
class ChangePlan:
    leg: int
    """The change's index in the itinerary's legs."""
    stops: ChangeStops
    inbound: Side
    onward: Side


@dataclass(frozen=True, slots=True, eq=False)
class CoachPlan:
    request: CoachRequest
    engine: SprinterEngine
    rides: tuple[Ride, ...]
    changes: tuple[ChangePlan, ...]
    overlay: Any
    """The realtime overlay the rides were placed with (None: planned times)."""

    @property
    def keys(self) -> tuple[TrainKey, ...]:
        keys = [s.key for c in self.changes for s in (c.inbound, c.onward) if s.key is not None]
        return tuple(dict.fromkeys(keys))


def station_platform(
    stations: Mapping[str, StationArtefact], snapshot: TimetableSnapshot, platform_idx: int
) -> StationPlatform | None:
    """The station map's platform for a snapshot platform, when the map has it."""
    platform = snapshot.platforms[platform_idx]
    artefact = stations.get(snapshot.complexes[platform.complex_idx].id)
    if artefact is None:
        return None
    return next((p for p in artefact.platforms if p.platform_id == platform.id), None)


def today_of(now: float) -> str:
    """The service date of today in Europe/Amsterdam (YYYYMMDD)."""
    return datetime.fromtimestamp(now, AMS).strftime("%Y%m%d")


def _side(
    snapshot: TimetableSnapshot,
    stations: Mapping[str, StationArtefact],
    trip_idx: int,
    event: int,
    platform_idx: int,
    today: str,
) -> Side:
    trip = snapshot.trips[trip_idx]
    complex_ = snapshot.complexes[snapshot.platforms[platform_idx].complex_idx]
    platform = station_platform(stations, snapshot, platform_idx)

    def without(reason: CoachUnavailable) -> Side:
        return Side(None, reason, platform, event, platform_idx)

    number = trip.train_number
    if number is None or not TRAIN_NUMBER.match(number):
        return without("no-train-number")
    if trip.service_date != today:
        return without("not-today")
    if platform is None:
        return without("no-station-map")
    code = complex_.iff_code
    if code is None or not STATION_CODE.match(code):
        return without("no-composition")
    return Side(
        TrainKey(trip.service_date, number, code.lower()), None, platform, event, platform_idx
    )


def plan(
    engine: SprinterEngine,
    stations: Mapping[str, StationArtefact],
    request: CoachRequest,
    overlay: Any,
    now: float,
) -> CoachPlan:
    """The rides and changes of ``request``'s itinerary in ``engine``'s timetable, and the
    trains to ask NS about (422 ``invalid-request`` when they do not belong to it)."""
    legs = request.itinerary.legs
    rides_in = [leg for leg in legs if isinstance(leg, RideLeg)]
    changes_in = [(i, leg) for i, leg in enumerate(legs) if isinstance(leg, TransferLeg)]
    try:
        rides = engine.rides_of(
            [(r.trip_idx, r.from_.planned_idx, r.to.planned_idx) for r in rides_in]
        )
        stops = engine.change_stops(rides, overlay)
    except (ValueError, IndexError):
        raise ApiProblem(
            422, "invalid-request", "the itinerary does not belong to the current timetable"
        ) from None
    snapshot = engine.snapshot
    today = today_of(now)
    changes: list[ChangePlan] = []
    for k, ((leg_idx, leg), stop) in enumerate(zip(changes_in, stops, strict=True)):
        if (
            leg.inbound_trip_idx != rides[k].trip
            or leg.onward_trip_idx != rides[k + 1].trip
            or leg.complex_idx != stop.complex_idx
            or leg.from_.planned_idx != rides_in[k].to.planned_idx
            or leg.to.planned_idx != rides_in[k + 1].from_.planned_idx
        ):
            raise ApiProblem(
                422, "invalid-request", "the itinerary does not belong to the current timetable"
            )
        changes.append(
            ChangePlan(
                leg=leg_idx,
                stops=stop,
                inbound=_side(
                    snapshot,
                    stations,
                    rides[k].trip,
                    stop.alight_event,
                    stop.from_platform_idx,
                    today,
                ),
                onward=_side(
                    snapshot,
                    stations,
                    rides[k + 1].trip,
                    stop.board_event,
                    stop.to_platform_idx,
                    today,
                ),
            )
        )
    return CoachPlan(request, engine, rides, tuple(changes), overlay)


def place(
    snapshot: TimetableSnapshot, side: Side, vt: VirtualTrain | None
) -> TrainAtPlatform | None:
    """The train of ``side`` on its platform, with NS's items only when NS's answer is for
    this platform's track."""
    if side.platform is None or vt is None:
        return None
    code = snapshot.platforms[side.platform_idx].code
    same_track = vt.track is not None and base_number(vt.track) == base_number(code)
    items = vt.items if same_track else ()
    return train_at_platform(snapshot, side.event, side.platform, vt.composition, items)


def _fallback(f: FallbackContract | None) -> Fallback | None:
    if f is None:
        return None
    summary = (
        None
        if f.itinerary is None
        else ItinerarySummary(
            departure=f.itinerary.departure,
            arrival=f.itinerary.arrival,
            transfers=f.itinerary.transfers,
            train_numbers=tuple(f.itinerary.train_numbers),
        )
    )
    return Fallback(summary, f.arrival, f.cost_vs_plan_s, f.cost_vs_baseline_s)


def answer(
    p: CoachPlan, trains: Mapping[TrainKey, VirtualTrain | None], profile: MobilityProfile
) -> dict[str, Any]:
    """The ``CoachView`` (camelCase JSON) for a plan and the compositions fetched for it."""
    engine = p.engine
    snapshot = engine.snapshot
    catalog = engine.personal.catalog
    n = len(p.changes)
    vehicles: list[TransferVehicles | None] = [None] * n
    out: list[dict[str, Any]] = [{}] * n
    used = False
    next_unit_id: str | None = None  # the unit the following change needs of its arriving train
    for k in reversed(range(n)):
        change = p.changes[k]
        inbound = (
            None
            if change.inbound.key is None
            else place(snapshot, change.inbound, trains.get(change.inbound.key))
        )
        onward = (
            None
            if change.onward.key is None
            else place(snapshot, change.onward, trains.get(change.onward.key))
        )
        unit = None if onward is None else unit_by_id(onward, next_unit_id)
        v = None if inbound is None and onward is None else TransferVehicles(inbound, onward, unit)
        vehicles[k] = v
        selected = (
            None
            if v is None
            else catalog.select(
                change.stops.from_platform_idx, change.stops.to_platform_idx, profile, v
            )
        )
        used = used or (
            selected is not None and (selected.inbound is not None or selected.onward is not None)
        )
        next_unit_id = None
        advice: dict[str, Any] | None = None
        if selected is not None and selected.inbound is not None:
            door, train = selected.inbound.door, selected.inbound.train
            advice = {
                "coach": door.coach,
                "coaches": train.coaches,
                "unit": door.unit,
                "units": train.units,
                "source": train.source,
                "doorToPathM": round(selected.inbound.distance_m, 1),
            }
            if door.unit is not None and len(train.unit_ids) >= door.unit:
                next_unit_id = train.unit_ids[door.unit - 1]
        reason: CoachUnavailable | None = None
        if advice is None:
            if change.inbound.unavailable is not None:
                reason = change.inbound.unavailable
            elif change.inbound.key is not None and trains.get(change.inbound.key) is None:
                reason = "no-composition"
            elif inbound is None:
                reason = "no-position"
            else:
                reason = "no-path-position"
        out[k] = {"leg": change.leg, "advice": advice, "unavailable": reason}
    request = p.request
    original = request.itinerary
    itinerary: Any = original.model_dump(mode="json", by_alias=True, exclude_unset=True)
    if used and original.kind == "aggressive":
        transfers = [leg for leg in original.legs if isinstance(leg, TransferLeg)]
        saving = original.saving_s
        latest: tuple[float, float | None] | None = None
        if request.deadline is not None and saving is not None:
            arrivals = [
                leg.fallback.arrival - leg.fallback.cost_vs_baseline_s
                for leg in transfers
                if leg.fallback is not None
                and leg.fallback.arrival is not None
                and leg.fallback.cost_vs_baseline_s is not None
            ]
            latest = (original.departure - saving, arrivals[0] if arrivals else None)
        refined = engine.refine(
            p.rides,
            vehicles,
            [_fallback(leg.fallback) for leg in transfers],
            profile=profile,
            overlay=p.overlay,
            asked_at=request.window_start,
            reference=None
            if request.deadline is not None or saving is None
            else original.arrival + saving,
            deadline=request.deadline,
            latest=latest,
        )
        itinerary = to_json(refined)
    elif used:
        estimates = engine.personal_estimates(p.rides, vehicles, profile=profile, overlay=p.overlay)
        for change, v, estimate in zip(p.changes, vehicles, estimates, strict=True):
            if v is not None:
                itinerary["legs"][change.leg]["personalNeeded"] = to_json(estimate)
    return {"itinerary": itinerary, "changes": out, "updated": used}


def reestimate_vehicles(
    snapshot: TimetableSnapshot,
    stations: Mapping[str, StationArtefact],
    request: ReestimateRequest,
    to_idx: int,
    lookup: Callable[[TrainKey], VirtualTrain | None],
) -> TransferVehicles | None:
    """The trains' positions for a re-estimate from the compositions already held (422 when
    the train numbers or service date are not the trips' own)."""
    numbers, date = request.train_numbers, request.service_date
    if numbers is None or date is None:
        return None
    inbound_trip = snapshot.trips[request.inbound_trip_idx]
    onward_trip = snapshot.trips[request.onward_trip_idx]
    if (
        numbers != [inbound_trip.train_number, onward_trip.train_number]
        or inbound_trip.service_date != date
        or onward_trip.service_date != date
    ):
        raise ApiProblem(422, "invalid-request", "the train numbers do not match the trips")
    code = snapshot.complexes[request.complex_idx].iff_code
    if code is None:
        return None
    events = snapshot.events

    def stop_of(trip_idx: int, arriving: bool) -> int | None:
        trip = snapshot.trips[trip_idx]
        span = range(trip.first_event, trip.first_event + trip.event_count)
        for e in span[1:] if arriving else span[:-1]:
            if snapshot.platforms[int(events.platform_idx[e])].complex_idx == request.complex_idx:
                return e
        return None

    def side(trip_idx: int, number: str, platform_idx: int, arriving: bool) -> Side | None:
        event = stop_of(trip_idx, arriving)
        platform = station_platform(stations, snapshot, platform_idx)
        if event is None or platform is None:
            return None
        return Side(TrainKey(date, number, code.lower()), None, platform, event, platform_idx)

    inbound_side = side(request.inbound_trip_idx, numbers[0], request.from_platform_idx, True)
    onward_side = side(request.onward_trip_idx, numbers[1], to_idx, False)
    inbound = (
        None
        if inbound_side is None or inbound_side.key is None
        else place(snapshot, inbound_side, lookup(inbound_side.key))
    )
    onward = (
        None
        if onward_side is None or onward_side.key is None
        else place(snapshot, onward_side, lookup(onward_side.key))
    )
    return None if inbound is None and onward is None else TransferVehicles(inbound, onward)
