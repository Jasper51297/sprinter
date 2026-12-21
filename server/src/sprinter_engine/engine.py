"""The engine: two passes, the diff, bets, fallbacks and ``explain_transfer``.

docs/engine.md describes the engine in full:
1. Pass 1 (baseline): the conservative model, like an official planner.
2. Pass 2: personal-or-official, with the slack band as a criterion.
3. The diff: pass-2 journeys leaving inside the window with a tight transfer that no pass-1
   journey beats, and that arrive before their pass-1 reference (decision M12), are the
   aggressive options, each a bet with its fallbacks.
An arrive-by query (decision D24) searches the window before its deadline and keeps, per number
of transfers, the latest departure that arrives in time; its bets leave later than the latest
official option.

The timetables an engine searches (planned, and with the latest realtime overlay) depend only
on the snapshot, so engines built from one snapshot may share one ``TimetableSource``; by
default each engine has its own ``Timetables``.
"""

from __future__ import annotations

import functools
import itertools
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Literal, Protocol

from .jsmath import js_round, num_str
from .profiles import DEFAULT_PROFILES
from .realtime.overlay import Overlay
from .risk import RiskModel
from .search.bounds import shortest_ride_s
from .search.journey import Journey, Ride, deadline_front, dominates, journey_of, pareto
from .search.needed import KIND_COMBINED, KIND_CONSERVATIVE, NeededTables
from .search.raptor import Label, SearchSpec, Seed, search, slack_band
from .search.timetable import Timetable, build_timetable
from .time_ams import format_local_time
from .transfer import ConservativeModel, PersonalModel, TransferModels, official_change_bound_s
from .transfer.modes import door_lead_s
from .transfer.validate import validate_profile
from .types import (
    Bet,
    DepartureWindow,
    Epoch,
    ExpectedTransfer,
    Fallback,
    Itinerary,
    ItinerarySummary,
    Leg,
    LiveInput,
    MobilityProfile,
    PlatformState,
    Query,
    RideLeg,
    Risk,
    RiskDriver,
    RiskInput,
    SearchDiagnostics,
    SearchResult,
    TextParam,
    TextParams,
    TimetableSnapshot,
    TransferContext,
    TransferDiagnosis,
    TransferEstimate,
    TransferLeg,
    TransferVehicles,
)

ENGINE_IMPLEMENTED = True
DIAGNOSIS_MAX_TRIPS = 8
"""Ride limit for the diagnosis searches (enough to say how many transfers a journey needs)."""
DEFAULT_MAX_TRIPS = 5
"""Ride limit of ``fallback_from``, which takes no query (4 transfers)."""
JOURNEY_HORIZON_S = 24 * 3600
"""A search never boards a train that leaves more than this after the end of the query's window
(for a fallback: after the missed connection's arrival). It keeps a search's cost independent of
how many days the snapshot holds (docs/engine.md)."""

Pass = Literal["baseline", "aggressive"]


@dataclass
class Stats:
    runs: int = 0
    rounds: int = 0
    labels: int = 0
    boardings: int = 0


@dataclass(frozen=True, slots=True, eq=False)
class Plan:
    tt: Timetable
    query: Query
    from_: int
    to: int
    departures: tuple[float, ...]
    result: SearchResult
    pass1: tuple[Journey, ...]
    pass2: tuple[Journey, ...]
    build: Builder


@dataclass(frozen=True, slots=True, eq=False)
class Builder:
    """Builds the itineraries of one plan."""

    itinerary: Callable[[Journey, Pass], Itinerary]
    reference: Callable[[float], Journey | None]
    """The pass-1 journey leaving no earlier than a departure that arrives first; in an
    arrive-by plan, the latest official journey arriving in time, whatever the departure."""


MAX_RIDE_SHIFT_S = 6 * 3600
"""``rides_of`` finds a ride's stops at most this far from its departure and arrival."""


@dataclass(frozen=True, slots=True)
class RideCall:
    """A ride of an itinerary as the search returned it: the trip, its planned boarding and
    alighting platforms, and its departure and arrival (realtime times when it had them)."""

    trip_idx: int
    board_platform_idx: int
    alight_platform_idx: int
    departure: float
    arrival: float


def modes_left_out(tt: Timetable, modes: Sequence[str] | None) -> tuple[int, ...]:
    """The mode indices of ``tt`` (``Timetable.mode_names``) not in ``modes``; none when
    ``modes`` is None (every mode; decision D34)."""
    if modes is None:
        return ()
    return tuple(i for i, name in enumerate(tt.mode_names) if name not in modes)


def leg_band(slack_s: float) -> int:
    """A change's slack band: ``slack_band`` (0–3), and 4 below 0 s, a change that does not fit
    (only in an itinerary refined with the trains' positions; live mode says NO-GO)."""
    return 4 if slack_s < 0 else slack_band(slack_s)


@dataclass(frozen=True, slots=True)
class ChangeStops:
    """One change of an itinerary: its station, the inbound train's stop and platform, and the
    onward train's stop and platform (realtime platforms when known)."""

    complex_idx: int
    alight_event: int
    from_platform_idx: int
    board_event: int
    to_platform_idx: int


def saves_time(build: Builder, j: Journey) -> bool:
    """Decision M12: an aggressive journey is shown only when it arrives before its reference."""
    reference = build.reference(j.dep)
    return reference is None or reference.arr - j.arr > 0


@dataclass(frozen=True, slots=True, eq=False)
class _Found:
    """A destination label and the search state that holds its chain."""

    label: Label
    journey: Callable[[], Journey]


class TimetableSource(Protocol):
    """Gives the timetable of the source's snapshot: planned (``overlay`` None) or with a
    realtime overlay. Engines built from that snapshot may share one."""

    def timetable(self, overlay: Overlay | None = None) -> Timetable: ...


class Timetables:
    """The planned timetable and the latest overlay's, each built on first use.

    Not synchronised: callers that share one between threads must serialise ``timetable`` (a
    build may run twice otherwise, and the latest overlay's timetable replaces another's).
    ``cached`` only reads, so it needs no lock."""

    def __init__(
        self, snapshot: TimetableSnapshot, trip_index: Mapping[str, int] | None = None
    ) -> None:
        """``trip_index`` (trip id to index in ``snapshot.trips``) defaults to the snapshot's
        own (``TripTable.id_index``)."""
        self.snapshot = snapshot
        self.trip_index = snapshot.trips.id_index if trip_index is None else trip_index
        self._base: Timetable | None = None
        self._overlays: dict[int, tuple[Overlay, Timetable]] = {}

    def cached(self, overlay: Overlay | None = None) -> Timetable | None:
        """The timetable when it is built already; None otherwise (nothing is built)."""
        if overlay is None:
            return self._base
        cached = self._overlays.get(id(overlay))
        return cached[1] if cached is not None and cached[0] is overlay else None

    def timetable(self, overlay: Overlay | None = None) -> Timetable:
        if overlay is None:
            if self._base is None:
                self._base = build_timetable(self.snapshot, self.trip_index)
            return self._base
        cached = self._overlays.get(id(overlay))
        if cached is None or cached[0] is not overlay:
            cached = (
                overlay,
                build_timetable(self.snapshot, self.trip_index, overlay, planned=self._base),
            )
            self._overlays = {id(overlay): cached}  # the latest overlay only
        return cached[1]


class SprinterEngine:
    def __init__(
        self,
        snapshot: TimetableSnapshot,
        models: TransferModels,
        risk: RiskModel,
        timetables: TimetableSource | None = None,
    ) -> None:
        """Calibration reaches the engine only through the transfer and risk models.
        ``timetables`` must belong to ``snapshot`` (default: the engine's own)."""
        self.snapshot = snapshot
        self.models = models
        self.risk = risk
        self.trip_index: Mapping[str, int] = snapshot.trips.id_index
        self.complex_index = {c.id: i for i, c in enumerate(snapshot.complexes)}
        self.platform_index = {p.id: i for i, p in enumerate(snapshot.platforms)}
        personal = models.aggressive
        conservative = models.conservative
        if not isinstance(personal, PersonalModel) or not isinstance(
            conservative, ConservativeModel
        ):
            raise TypeError("the engine needs the transfer models of create_transfer_models")
        self.personal: PersonalModel = personal
        self.conservative: ConservativeModel = conservative
        self.rule_horizon_s = official_change_bound_s(snapshot, conservative)
        self.needed = NeededTables(snapshot, personal, conservative)
        self.timetables: TimetableSource = (
            Timetables(snapshot, self.trip_index) if timetables is None else timetables
        )
        """Shared with other engines of ``snapshot`` when given; ``timetable`` refuses a
        timetable of another snapshot."""

    # -- public API ---------------------------------------------------------------------------

    def search(
        self, query: Query, overlay: Overlay | None = None, now: Epoch | None = None
    ) -> SearchResult:
        """``now``: the caller's clock (the engine reads none): the earliest departure an
        arrive-by query or ``Query.earlier_s`` may offer, and the age of realtime data."""
        return self.plan(query, overlay, now).result

    def fallback_from(
        self,
        complex_id: str,
        platform_id: str,
        time: Epoch,
        to: str,
        exclude_trip_ids: list[str],
        overlay: Overlay | None = None,
        modes: tuple[str, ...] | None = None,
    ) -> Itinerary | None:
        """Best conservative continuation if you miss a connection at ``platform_id``, boarding
        only trips of ``modes`` (None: every mode; decision D34)."""
        if modes is not None:
            modes = tuple(sorted(set(modes)))
        tt = self.timetable(overlay)
        complex_ = self.complex_index.get(complex_id)
        platform = self.platform_index.get(platform_id)
        target = self.complex_index.get(to)
        if (
            complex_ is None
            or platform is None
            or target is None
            or int(tt.platform_complex[platform]) != complex_
        ):
            return None
        exclude = tuple(
            dict.fromkeys(t for i in exclude_trip_ids if (t := self.trip_index.get(i)) is not None)
        )
        profile = DEFAULT_PROFILES["relaxed"]
        stats = Stats()
        best = self._continuation(
            tt,
            platform,
            time,
            -1,
            exclude,
            target,
            DEFAULT_MAX_TRIPS,
            profile,
            stats,
            modes_left_out(tt, modes),
        )
        if best is None:
            return None
        query = Query(
            from_=complex_id,
            to=to,
            depart_after=time,
            window_s=0,
            profile=profile,
            max_transfers=DEFAULT_MAX_TRIPS - 1,
            modes=modes,
        )
        return self._builder(tt, query, target, (), stats).itinerary(best, "baseline")

    def explain_transfer(
        self,
        query: Query,
        expected: ExpectedTransfer,
        overlay: Overlay | None = None,
        now: Epoch | None = None,
    ) -> TransferDiagnosis:
        """Why ``expected`` is or is not in the results of a depart-after ``query`` searched at
        ``now`` (as ``search``; ``ValueError`` for an arrive-by query). The departure window is
        the search's own, ``Query.earlier_s`` included."""
        if query.depart_after is None:
            raise ValueError("explain_transfer takes a depart-after query")
        in_trip = self.trip_index.get(expected.arrive_trip_id)
        if in_trip is None:
            return TransferDiagnosis("trip-not-in-snapshot", trip_id=expected.arrive_trip_id)
        out_trip = self.trip_index.get(expected.depart_trip_id)
        if out_trip is None:
            return TransferDiagnosis("trip-not-in-snapshot", trip_id=expected.depart_trip_id)
        for cid in (expected.complex_id, query.from_, query.to):
            if cid not in self.complex_index:
                return _detail(
                    "no-path",
                    "no-path.unknown-station",
                    {"complexId": cid},
                    f"station {cid} is not in the snapshot",
                )
        cx = self.complex_index[expected.complex_id]
        plan = self.plan(query, overlay, now)
        for it in (*plan.result.aggressive, *plan.result.baseline):
            if any(
                isinstance(leg, TransferLeg)
                and leg.complex_idx == cx
                and leg.inbound_trip_idx == in_trip
                and leg.onward_trip_idx == out_trip
                for leg in it.legs
            ):
                return TransferDiagnosis("found", itinerary=it)
        return self._why_not(plan, cx, in_trip, out_trip)

    # -- refining an itinerary with the trains' positions (decision D30) ----------------------

    def rides_of(self, rides: Sequence[RideCall]) -> tuple[Ride, ...]:
        """The rides of an itinerary in this snapshot, from each ride's trip, planned boarding
        and alighting platforms, departure and arrival (``RideCall``): the trip's stop at the
        boarding platform whose planned departure lies nearest the ride's departure, and its
        later stop at the alighting platform whose planned arrival lies nearest the ride's
        arrival, each at most ``MAX_RIDE_SHIFT_S`` away, where the timetable lets passengers
        board and alight. ``ValueError`` when a trip or such a stop is not in the snapshot."""
        snapshot = self.snapshot
        events = snapshot.events

        def nearest(span: range, platform: int, times: Any, flags: Any, at: float) -> int:
            best, best_d = -1, float(MAX_RIDE_SHIFT_S)
            for e in span:
                d = abs(float(times[e]) - at)
                if events.platform_idx[e] == platform and flags[e] == 0 and d <= best_d:
                    if best < 0 or d < best_d:
                        best, best_d = e, d
            return best

        out: list[Ride] = []
        for call in rides:
            if not 0 <= call.trip_idx < len(snapshot.trips):
                raise ValueError("unknown trip")
            trip = snapshot.trips[call.trip_idx]
            first, end = trip.first_event, trip.first_event + trip.event_count
            board = nearest(
                range(first, end - 1),
                call.board_platform_idx,
                events.departure,
                events.pickup,
                call.departure,
            )
            alight = (
                -1
                if board < 0
                else nearest(
                    range(board + 1, end),
                    call.alight_platform_idx,
                    events.arrival,
                    events.drop_off,
                    call.arrival,
                )
            )
            if alight < 0:
                raise ValueError("the trip does not call at these platforms then")
            out.append(Ride(call.trip_idx, board, alight))
        return tuple(out)

    def change_stops(
        self, rides: Sequence[Ride], overlay: Overlay | None = None
    ) -> tuple[ChangeStops, ...]:
        """Where each change between consecutive ``rides`` happens, with realtime platforms when
        ``overlay`` is given (``ValueError`` when two rides do not meet in one station)."""
        tt = self.timetable(overlay)
        out: list[ChangeStops] = []
        for in_ride, out_ride in itertools.pairwise(rides):
            from_ = int(tt.platform_idx[in_ride.alight_event])
            to = int(tt.platform_idx[out_ride.board_event])
            complex_idx = int(tt.platform_complex[from_])
            if int(tt.platform_complex[to]) != complex_idx:
                raise ValueError("consecutive rides do not meet in one station")
            out.append(
                ChangeStops(complex_idx, in_ride.alight_event, from_, out_ride.board_event, to)
            )
        return tuple(out)

    def unusable_rides(
        self, rides: Sequence[Ride], overlay: Overlay | None = None
    ) -> tuple[bool, ...]:
        """Per ride, whether it cannot be taken on the timetable with ``overlay``, as the search
        sees it: the trip is cancelled, or its boarding or alighting stop is skipped (or does not
        let passengers board or alight)."""
        tt = self.timetable(overlay)
        return tuple(
            bool(
                tt.ev.trip_cancelled[r.trip] == 1
                or tt.pickup[r.board_event] != 0
                or tt.drop_off[r.alight_event] != 0
            )
            for r in rides
        )

    def refine(
        self,
        rides: Sequence[Ride],
        vehicles: Sequence[TransferVehicles | None],
        fallbacks: Sequence[Fallback | None] | None = None,
        *,
        profile: MobilityProfile,
        overlay: Overlay | None,
        asked_at: float,
        stage: Pass = "aggressive",
        reference: float | None = None,
        deadline: Epoch | None = None,
        latest: tuple[float, float | None] | None = None,
        modes: tuple[str, ...] | None = None,
    ) -> Itinerary:
        """An itinerary built again for ``rides`` with the trains' positions at each change
        (``vehicles``, one per change; decision D30), by the search's own code: the same legs,
        slack, risk and (a bet) bet, on the timetable with ``overlay``, realtime data being as
        old as at ``asked_at``. ``stage`` says whether it is a bet or an official itinerary.

        A bet's change keeps its ``fallbacks`` entry (missing it still leads there); a change
        that needs one and has none (it became tight or official-only) gets the conservative
        continuation the search would find (``DEFAULT_MAX_TRIPS`` rides). The bet is measured as
        in the search: leaving after, against the official ``reference`` arrival; arriving by
        ``deadline``, against ``latest`` (the latest official journey's departure and arrival).
        A continuation it searches boards only trips of the search's ``modes`` (None: every
        mode; decision D34).
        A change your estimate no longer fits in the time available keeps that estimate with its
        negative slack, the driver ``estimate-short`` and the slack band 4.

        ``ValueError`` when the lists do not match ``rides``, two rides do not meet, or a ride
        cannot be taken (``unusable_rides``)."""
        validate_profile(profile)
        n = len(rides) - 1
        if n < 0 or len(vehicles) != n or (fallbacks is not None and len(fallbacks) != n):
            raise ValueError("one vehicles and one fallback entry per change")
        self.change_stops(rides, overlay)
        if any(self.unusable_rides(rides, overlay)):
            raise ValueError("a ride of the itinerary cannot be taken")
        tt = self.timetable(overlay)
        live_age_s = _live_age_s(tt, asked_at)
        whistle_on = _whistle_on(profile)
        dep = float(tt.departure[rides[0].board_event])
        arr = float(tt.arrival[rides[-1].alight_event])
        target = int(tt.platform_complex[tt.platform_idx[rides[-1].alight_event]])
        cost_reference = reference if deadline is None else (None if latest is None else latest[1])
        found: dict[tuple[int, int], Journey | None] = {}
        stats = Stats()
        left_out = modes_left_out(tt, modes)

        def fallback_of(i: int) -> Fallback | None:
            given = None if fallbacks is None else fallbacks[i]
            if given is not None:
                return given
            return self._fallback(
                tt,
                rides[i],
                rides[i + 1],
                target,
                DEFAULT_MAX_TRIPS,
                profile,
                arr,
                cost_reference,
                stats,
                found,
                left_out,
            )

        legs: list[Leg] = []
        for i, r in enumerate(rides):
            if i > 0:
                legs.append(
                    self._transfer_leg(
                        tt,
                        rides[i - 1],
                        r,
                        stage,
                        profile,
                        whistle_on,
                        live_age_s,
                        functools.partial(fallback_of, i - 1),
                        vehicles[i - 1],
                        refining=True,
                    )
                )
            legs.append(self._ride_leg(tt, r))
        transfers = [leg for leg in legs if isinstance(leg, TransferLeg)]
        saving: float | None = None
        bet: Bet | None = None
        if stage == "aggressive" and deadline is None:
            saving = None if reference is None else _num(reference - arr)
            bet = bet_of(arr, transfers, reference)
        elif stage == "aggressive":
            assert deadline is not None
            saving = None if latest is None else _num(dep - latest[0])
            bet = _deadline_bet(dep, transfers, latest, deadline)
        return Itinerary(
            kind=stage,
            legs=tuple(legs),
            departure=_num(dep),
            arrival=_num(arr),
            transfers=n,
            worst_slack_band=max((leg_band(leg.slack_s) for leg in transfers), default=0),
            saving_s=saving,
            bet=bet,
            label="sprinter-estimate" if stage == "aggressive" else "baseline",
        )

    def timetable(self, overlay: Overlay | None = None) -> Timetable:
        """The timetable this engine searches (``ValueError`` when its source gives one of
        another snapshot)."""
        tt = self.timetables.timetable(overlay)
        if tt.snapshot is not self.snapshot:
            raise ValueError("the timetable source belongs to another snapshot")
        return tt

    def _complex_of(self, cid: str) -> int:
        idx = self.complex_index.get(cid)
        if idx is None:
            raise KeyError(f"unknown station complex '{cid}'")
        return idx

    def _origin_departures(
        self,
        tt: Timetable,
        from_: int,
        depart_after: float,
        window_s: float,
        left_out: tuple[int, ...] = (),
    ) -> list[float]:
        """Distinct departure times from the origin within the window of the trips whose mode
        is not ``left_out``, latest first; just ``depart_after`` when there are none."""
        a = tt.a
        times: dict[float, None] = {}
        end_time = depart_after + window_s
        for i in range(int(a.complex_plat_start[from_]), int(a.complex_plat_start[from_ + 1])):
            q = int(a.complex_plats[i])
            for j in range(int(a.plat_pat_start[q]), int(a.plat_pat_start[q + 1])):
                pat = int(a.plat_pat_pattern[j])
                if a.pat_start[pat] > end_time:
                    break
                if int(a.trip_mode_idx[a.pat_trips[a.pat_trip_start[pat]]]) in left_out:
                    continue
                pos = int(a.plat_pat_pos[j])
                lo = int(a.pat_trip_start[pat])
                hi = int(a.pat_trip_start[pat + 1])
                end = hi
                while lo < hi:
                    mid = (lo + hi) >> 1
                    if a.departure[a.trip_first[a.pat_trips[mid]] + pos] < depart_after:
                        lo = mid + 1
                    else:
                        hi = mid
                t = lo
                while t < end:
                    ev = int(a.trip_first[a.pat_trips[t]]) + pos
                    dep = float(a.departure[ev])
                    if dep > end_time:
                        break
                    if a.pickup[ev] == 0:
                        times[dep] = None
                    t += 1
        ordered = sorted(times, reverse=True)
        return ordered if ordered else [float(depart_after)]

    def _range(
        self,
        tt: Timetable,
        from_: int,
        departures: list[float],
        *,
        kind: int,
        profile: MobilityProfile,
        use_band: bool,
        max_trips: int,
        window_end: float,
        to: int = -1,
        target_event: int = -1,
        after_window: bool = False,
        keep_trips: tuple[int, ...] = (),
        board_until: float | None = None,
        left_out: tuple[int, ...] = (),
        stats: Stats,
    ) -> list[_Found]:
        """One McRAPTOR range search from ``from_``; destination labels of all runs, in order.
        The window's runs board origin trains only inside it; with ``after_window``, a separate
        run from just after the window finds references for "time saved" (never shown). No
        train leaving after ``board_until`` is boarded (default: ``JOURNEY_HORIZON_S`` after
        the window), nor a trip of a mode ``left_out`` (``modes_left_out``)."""
        start = int(tt.a.complex_plat_start[from_])
        if start == int(tt.a.complex_plat_start[from_ + 1]):
            return []
        seed_platform = int(tt.a.complex_plats[start])
        arrays = self.needed.arrays(kind, profile)
        spec = SearchSpec(
            use_band=use_band,
            max_trips=max_trips,
            target_complex=to,
            target_event=target_event,
            skip_complexes=(from_,),
            keep_trips=keep_trips,
            last_origin_departure=window_end,
            rule_horizon_s=self.rule_horizon_s,
            board_until=window_end + JOURNEY_HORIZON_S if board_until is None else board_until,
            modes_left_out=left_out,
        )
        n_complexes = len(self.snapshot.complexes)
        seeds = [Seed(seed_platform, t, -1, False) for t in departures]
        found: list[_Found] = []
        outcome = search(tt.a, arrays, n_complexes, spec, seeds)
        _add(stats, outcome)
        found.extend(_found(outcome, tt))
        if after_window:
            after = search(
                tt.a,
                arrays,
                n_complexes,
                replace(spec, last_origin_departure=math.inf, single_run=True),
                [Seed(seed_platform, window_end + 1, -1, False)],
            )
            _add(stats, after)
            found.extend(_found(after, tt))
        return found

    def plan(self, query: Query, overlay: Overlay | None = None, now: Epoch | None = None) -> Plan:
        validate_profile(query.profile)
        tt = self.timetable(overlay)
        from_ = self._complex_of(query.from_)
        to = self._complex_of(query.to)
        stats = Stats()
        max_trips = max(1, query.max_transfers + 1)
        deadline = query.arrive_by
        left_out = modes_left_out(tt, query.modes)
        empty: Literal["past", "unreachable"] | None = None
        clipped = False  # arrive by: the caller's clock moved the window's start
        window_start: float
        window_end: float
        asked_at: float
        if deadline is None:
            assert query.depart_after is not None  # Query.__post_init__
            # Decision M17: up to earlier_s before the asked time, but nothing that has left.
            window_start = query.depart_after - query.earlier_s
            if now is not None and now > window_start:
                window_start = min(now, query.depart_after)
            window_end = query.depart_after + query.window_s
            searchable = from_ != to
            # Decision M9: realtime data is as old as at the asked time, or at the caller's clock
            # when that is later; never at the earlier departures M17 adds.
            asked_at = query.depart_after if now is None else max(query.depart_after, now)
        else:
            # Decision D24: nothing leaving after the deadline minus the shortest travel time
            # can arrive in time, and nothing leaving before the caller's clock can be taken.
            # The shortest ride uses only the modes searched (decision D34).
            shortest = shortest_ride_s(tt, from_, to, left_out)
            window_end = deadline - shortest
            window_start = window_end - query.window_s
            if now is not None and now > window_start:
                window_start, clipped = now, True
            if from_ != to and not math.isfinite(shortest):
                empty = "unreachable"
            elif from_ != to and window_start > window_end:
                empty = "past"
            searchable = from_ != to and empty is None
            asked_at = window_start
        departures = (
            self._origin_departures(tt, from_, window_start, window_end - window_start, left_out)
            if searchable
            else []
        )

        def run(kind: int) -> list[Journey]:
            found = self._range(
                tt,
                from_,
                departures,
                kind=kind,
                profile=query.profile,
                use_band=kind == KIND_COMBINED,
                max_trips=max_trips,
                window_end=window_end,
                to=to,
                # Arrive by: the run after the window has no role (nothing leaving after the
                # deadline arrives by it, and the reference leaves inside the window), and no
                # train leaving after the deadline can be part of a journey arriving by it.
                after_window=deadline is None,
                board_until=deadline,
                left_out=left_out,
                stats=stats,
            )
            return [f.journey() for f in found]

        pass1 = pareto(run(KIND_CONSERVATIVE), False, window_end)
        pass2 = pareto(run(KIND_COMBINED), True, window_end)

        def in_window(j: Journey) -> bool:
            return window_start <= j.dep <= window_end

        if deadline is None:
            build = self._builder(tt, query, to, tuple(pass1), stats, asked_at=asked_at)
            baseline = sorted(
                (build.itinerary(j, "baseline") for j in pass1 if in_window(j)),
                key=lambda it: (it.departure, it.arrival, it.transfers),
            )
            # Decision M12: a bet that saves no time against an official option is not shown
            # (and its fallbacks are not searched).
            aggressive = rank(
                [
                    build.itinerary(j, "aggressive")
                    for j in pass2
                    if in_window(j)
                    and self._has_tight_transfer(tt, j, query.profile)
                    and not any(dominates(b, j, False, window_end) for b in pass1)
                    and saves_time(build, j)
                ],
                query.profile.confidence_floor,
            )
        else:
            # Decision D24: per number of transfers the latest departure arriving in time; the
            # latest official one is the reference of every bet.
            def in_time(j: Journey) -> bool:
                return in_window(j) and j.arr <= deadline

            official = deadline_front([j for j in pass1 if in_time(j)], False)
            latest = official[0] if official else None
            build = self._builder(
                tt, query, to, tuple(pass1), stats, latest=latest, asked_at=asked_at
            )
            baseline = sorted(
                (build.itinerary(j, "baseline") for j in official),
                key=lambda it: (it.departure, it.arrival, it.transfers),
            )
            # D24 (M12 mirrored): a bet that does not leave later than the latest official
            # option is not shown. An official journey that beat a bet (leaving no earlier,
            # arriving no later) would leave later than that option, so none does.
            aggressive = rank(
                [
                    build.itinerary(j, "aggressive")
                    for j in deadline_front([j for j in pass2 if in_time(j)], True)
                    if self._has_tight_transfer(tt, j, query.profile)
                    and (latest is None or j.dep > latest.dep)
                ],
                query.profile.confidence_floor,
            )
            if searchable and clipped and not baseline and not aggressive:
                # Nothing leaving from now on arrives in time: the train that would have, left.
                empty = "past"
        diagnostics = SearchDiagnostics(stats.runs, stats.rounds, stats.labels, stats.boardings)
        return Plan(
            tt=tt,
            query=query,
            from_=from_,
            to=to,
            departures=tuple(departures),
            result=SearchResult(
                tuple(baseline),
                tuple(aggressive),
                diagnostics,
                _num(asked_at),
                DepartureWindow(_num(window_start), _num(window_end)) if searchable else None,
                empty,
            ),
            pass1=tuple(pass1),
            pass2=tuple(pass2),
            build=build,
        )

    def _context(
        self, tt: Timetable, in_ride: Ride, out_ride: Ride, profile: MobilityProfile
    ) -> TransferContext:
        from_ = int(tt.platform_idx[in_ride.alight_event])
        return TransferContext(
            complex_idx=int(tt.platform_complex[from_]),
            from_platform_idx=from_,
            to_platform_idx=int(tt.platform_idx[out_ride.board_event]),
            profile=profile,
            at=_num(tt.arrival[in_ride.alight_event]),
            inbound_trip_idx=in_ride.trip,
            onward_trip_idx=out_ride.trip,
        )

    def _has_tight_transfer(self, tt: Timetable, j: Journey, profile: MobilityProfile) -> bool:
        """True when some transfer of the journey is one the official rules would not offer."""
        for i in range(1, len(j.rides)):
            in_ride, out_ride = j.rides[i - 1], j.rides[i]
            official = self.conservative.needed_seconds(
                self._context(tt, in_ride, out_ride, profile)
            )
            available = float(tt.departure[out_ride.board_event]) - float(
                tt.arrival[in_ride.alight_event]
            )
            if official is None or available < official:
                return True
        return False

    def _continuation(
        self,
        tt: Timetable,
        platform: int,
        time: float,
        inbound_trip: int,
        exclude: tuple[int, ...],
        target: int,
        max_trips: int,
        profile: MobilityProfile,
        stats: Stats,
        left_out: tuple[int, ...] = (),
    ) -> Journey | None:
        """Best conservative continuation after arriving at ``platform`` at ``time`` (D9),
        boarding no trip of a mode ``left_out``."""
        spec = SearchSpec(
            use_band=False,
            max_trips=max_trips,
            target_complex=target,
            skip_complexes=(int(tt.platform_complex[platform]),),
            exclude_trips=exclude,
            rule_horizon_s=self.rule_horizon_s,
            board_until=time + JOURNEY_HORIZON_S,
            modes_left_out=left_out,
        )
        outcome = search(
            tt.a,
            self.needed.arrays(KIND_CONSERVATIVE, profile),
            len(self.snapshot.complexes),
            spec,
            [Seed(platform, time, inbound_trip, True)],
        )
        _add(stats, outcome)
        best: Label | None = None
        for lab in outcome.found:
            if (
                best is None
                or lab.arr < best.arr
                or (lab.arr == best.arr and lab.round < best.round)
            ):
                best = lab
        return None if best is None else journey_of(best, outcome.state, tt)

    # -- building itineraries -----------------------------------------------------------------

    def _builder(
        self,
        tt: Timetable,
        query: Query,
        target: int,
        pass1: tuple[Journey, ...],
        stats: Stats,
        latest: Journey | None = None,
        asked_at: float | None = None,
    ) -> Builder:
        """For an arrive-by ``query``, ``latest`` is the latest official journey arriving in
        time (None when there is none), the reference of every bet. Realtime data is as old as
        its ``as_of`` before ``asked_at`` (``SearchResult.asked_at``; default ``depart_after``)."""
        deadline = query.arrive_by
        fallbacks: dict[tuple[int, int], Journey | None] = {}
        left_out = modes_left_out(tt, query.modes)
        if asked_at is None:
            assert query.depart_after is not None  # a depart-after query
            asked_at = query.depart_after
        live_age_s = _live_age_s(tt, asked_at)
        max_trips = max(1, query.max_transfers + 1)
        whistle_on = _whistle_on(query.profile)

        def reference(dep: float) -> Journey | None:
            if deadline is not None:
                return latest
            best: Journey | None = None
            for b in pass1:
                if b.dep >= dep and (best is None or b.arr < best.arr):
                    best = b
            return best

        def baseline_ref(dep: float) -> float | None:
            best = reference(dep)
            return None if best is None else best.arr

        def ride_leg(r: Ride) -> RideLeg:
            return self._ride_leg(tt, r)

        def fallback_for(
            in_ride: Ride, out_ride: Ride, plan_arrival: float, reference: float | None
        ) -> Fallback:
            return self._fallback(
                tt,
                in_ride,
                out_ride,
                target,
                max_trips,
                query.profile,
                plan_arrival,
                reference,
                stats,
                fallbacks,
                left_out,
            )

        def transfer_leg(
            in_ride: Ride, out_ride: Ride, stage: Pass, plan_arrival: float, reference: float | None
        ) -> TransferLeg:
            return self._transfer_leg(
                tt,
                in_ride,
                out_ride,
                stage,
                query.profile,
                whistle_on,
                live_age_s,
                lambda: fallback_for(in_ride, out_ride, plan_arrival, reference),
            )

        def itinerary(j: Journey, stage: Pass) -> Itinerary:
            reference = baseline_ref(j.dep) if stage == "aggressive" else None
            legs: list[Leg] = []
            for i, r in enumerate(j.rides):
                if i > 0:
                    legs.append(transfer_leg(j.rides[i - 1], r, stage, j.arr, reference))
                legs.append(ride_leg(r))
            transfers = [leg for leg in legs if isinstance(leg, TransferLeg)]
            worst = 0
            for leg in transfers:
                worst = max(worst, slack_band(leg.slack_s))
            saving: float | None = None
            bet: Bet | None = None
            if stage == "aggressive" and deadline is None:
                saving = None if reference is None else _num(reference - j.arr)
                bet = bet_of(j.arr, transfers, reference)
            elif stage == "aggressive":
                assert deadline is not None
                saving = None if latest is None else _num(j.dep - latest.dep)
                bet = deadline_bet_of(j.dep, transfers, latest, deadline)
            return Itinerary(
                kind=stage,
                legs=tuple(legs),
                departure=_num(j.dep),
                arrival=_num(j.arr),
                transfers=j.transfers,
                worst_slack_band=worst,
                saving_s=saving,
                bet=bet,
                label="sprinter-estimate" if stage == "aggressive" else "baseline",
            )

        return Builder(itinerary=itinerary, reference=reference)

    def _fallback(
        self,
        tt: Timetable,
        in_ride: Ride,
        out_ride: Ride,
        target: int,
        max_trips: int,
        profile: MobilityProfile,
        plan_arrival: float,
        reference: float | None,
        stats: Stats,
        cache: dict[tuple[int, int], Journey | None],
        left_out: tuple[int, ...] = (),
    ) -> Fallback:
        """Decision D9: the best conservative continuation after missing ``out_ride``, standing
        where ``in_ride`` arrives at its arrival (both trips excluded, and every trip of a mode
        ``left_out``), with its cost against the plan's arrival and the official ``reference``
        arrival; cached in ``cache``."""
        key = (in_ride.alight_event, out_ride.trip)
        if key in cache:
            j = cache[key]
        else:
            j = self._continuation(
                tt,
                int(tt.platform_idx[in_ride.alight_event]),
                float(tt.arrival[in_ride.alight_event]),
                in_ride.trip,
                tuple(dict.fromkeys((in_ride.trip, out_ride.trip))),
                target,
                max_trips,
                profile,
                stats,
                left_out,
            )
            cache[key] = j
        summary = (
            None
            if j is None
            else ItinerarySummary(
                departure=_num(j.dep),
                arrival=_num(j.arr),
                transfers=j.transfers,
                train_numbers=tuple(self.snapshot.trips[r.trip].train_number for r in j.rides),
            )
        )
        return Fallback(
            itinerary=summary,
            arrival=None if j is None else _num(j.arr),
            cost_vs_plan_s=None if j is None else _num(j.arr - plan_arrival),
            cost_vs_baseline_s=None if j is None or reference is None else _num(j.arr - reference),
        )

    def _ride_leg(self, tt: Timetable, r: Ride) -> RideLeg:
        trip = self.snapshot.trips[r.trip]
        return RideLeg(
            trip_idx=r.trip,
            trip_id=trip.id,
            train_number=trip.train_number,
            mode=tt.trip_mode[r.trip],
            from_=_platform_state(tt, r.board_event),
            to=_platform_state(tt, r.alight_event),
            departure=_num(tt.departure[r.board_event]),
            arrival=_num(tt.arrival[r.alight_event]),
        )

    def _transfer_leg(
        self,
        tt: Timetable,
        in_ride: Ride,
        out_ride: Ride,
        stage: Pass,
        profile: MobilityProfile,
        whistle_on: MobilityProfile,
        live_age_s: float,
        fallback: Callable[[], Fallback | None],
        vehicles: TransferVehicles | None = None,
        *,
        refining: bool = False,
    ) -> TransferLeg:
        """One change of an itinerary, as the search builds it: the time needed (pass 2: the
        quicker of your estimate and the official time that fits; pass 1: the official time),
        the slack, whether it is tight, its risk and (for a bet's tight or official-only
        changes) ``fallback()``. ``whistle_on`` is ``profile`` respecting the whistle, which
        judges pass-1 changes. With ``vehicles`` (decision D30, never in a search) your estimate
        uses the trains' positions. When ``refining`` an itinerary, a change that neither your
        estimate nor the official time fits in the time available keeps your estimate with its
        negative slack and the driver ``estimate-short`` (a search never builds such a change)."""
        snapshot = self.snapshot
        events = snapshot.events
        ctx = self._context(tt, in_ride, out_ride, profile)
        if vehicles is not None:
            ctx = replace(ctx, vehicles=vehicles)
        available = _num(float(tt.departure[out_ride.board_event]) - ctx.at)
        personal = self.personal.estimate(ctx)
        judge_ctx = replace(ctx, profile=whistle_on) if stage == "baseline" else ctx
        judged = self.personal.estimate(judge_ctx) if stage == "baseline" else personal
        conservative = self.conservative.estimate(ctx)
        tight = conservative is None or available < conservative.seconds
        candidates = [conservative] if stage == "baseline" else [personal, conservative]
        feasible = _feasible(candidates, available)
        missed = feasible is None and refining and personal is not None
        if feasible is None and not missed:
            raise RuntimeError("internal: a transfer the search accepted has no feasible estimate")
        needed = personal if feasible is None else feasible
        assert needed is not None
        official_only = not missed and (judged is None or judged.seconds > available)
        slack = available - needed.seconds
        from_ = _platform_state(tt, in_ride.alight_event)
        to = _platform_state(tt, out_ride.board_event)
        live = (
            LiveInput(
                inbound_delay_s=_num(ctx.at - int(events.arrival[in_ride.alight_event])),
                age_s=live_age_s,
            )
            if tt.ev.arrival_known[in_ride.alight_event] == 1
            else None
        )
        assessed = self.risk.assess(
            RiskInput(
                slack_s=slack,
                needed=needed,
                complex_idx=ctx.complex_idx,
                inbound_trip_idx=in_ride.trip,
                onward_trip_idx=out_ride.trip,
                at=int(events.arrival[in_ride.alight_event]),
                live=live,
                from_platform_idx=ctx.from_platform_idx,
                to_platform_idx=ctx.to_platform_idx,
                platform_confirmed=None
                if tt.overlay is None
                else (from_.confirmed and to.confirmed),
                unvalidated_positions=self.personal.unvalidated_positions(ctx)
                if needed is personal
                else (),
                onward_timepoint=bool(events.timepoint[out_ride.board_event]),
            )
        )
        # Decision M11 (CLAUDE.md rule 7): say so whenever this change needs boarding after the
        # whistle: a profile that ignores it has less slack than the lead; one that respects it
        # (its estimate holds the lead) has negative slack. Only for changes your estimate made
        # possible; p_make is kept. Seconds into the lead are capped at the lead (departure).
        whistle_s = door_lead_s(snapshot.modes, tt.trip_mode[out_ride.trip])
        lead_used = 0 if profile.respect_door_close_lead else whistle_s
        into_s = min(math.ceil(lead_used - slack), math.ceil(whistle_s))
        extra: list[RiskDriver] = []
        if slack < 0:
            short_s = math.ceil(-slack)
            extra.append(
                RiskDriver(
                    "estimate-short",
                    f"your estimate needs {num_str(short_s)} s more than the "
                    f"{num_str(available)} s available",
                    "estimate-short",
                    {"shortS": short_s},
                )
            )
        if stage == "aggressive" and tight and slack < lead_used:
            extra.append(
                RiskDriver(
                    "boards-after-whistle",
                    f"boarding {num_str(into_s)} s into the last "
                    f"{num_str(whistle_s)} s before departure: the operator does not allow it "
                    "and the doors may already be closing",
                    "boards-after-whistle",
                    {"intoS": into_s, "leadS": whistle_s},
                )
            )
        with_driver = Risk(assessed.p_make, assessed.band, (*extra, *assessed.drivers))
        risk = (
            Risk(
                p_make=None,
                band="unknown",
                drivers=(
                    _official_only(conservative, judged, available),
                    *with_driver.drivers,
                ),
            )
            if official_only
            else with_driver
        )
        return TransferLeg(
            complex_idx=ctx.complex_idx,
            inbound_trip_idx=in_ride.trip,
            onward_trip_idx=out_ride.trip,
            from_=from_,
            to=to,
            available_s=available,
            needed=needed,
            conservative_needed_s=None if conservative is None else conservative.seconds,
            slack_s=slack,
            required_pace_mps=self.personal.required_pace_mps(judge_ctx, available),
            tight=tight,
            risk=risk,
            fallback=fallback() if stage == "aggressive" and (tight or official_only) else None,
            personal_needed=personal,
        )

    # -- diagnosis ----------------------------------------------------------------------------

    def _why_not(self, plan: Plan, cx: int, in_trip: int, out_trip: int) -> TransferDiagnosis:
        tt, query = plan.tt, plan.query
        snapshot = self.snapshot

        def name(t: int) -> str:
            trip = snapshot.trips[t]
            return f"trip {trip.id}" if trip.train_number is None else f"train {trip.train_number}"

        def train(t: int) -> dict[str, TextParam]:
            trip = snapshot.trips[t]
            return {"trainNumber": trip.train_number, "tripId": trip.id}

        station = snapshot.complexes[cx].name
        at_station: dict[str, TextParam] = {
            "complexId": snapshot.complexes[cx].id,
            "stationName": station,
        }
        for t in (in_trip, out_trip):
            if tt.ev.trip_cancelled[t] == 1:
                return _detail(
                    "no-path", "no-path.cancelled", train(t), f"{name(t)} is cancelled (realtime)"
                )
        left_out = modes_left_out(tt, query.modes)
        for t in (in_trip, out_trip):
            mode = tt.trip_mode[t]
            if query.modes is not None and mode not in query.modes:
                return _detail(
                    "no-path",
                    "no-path.mode-not-chosen",
                    train(t) | {"mode": mode},
                    f"{name(t)} is a {mode} trip, and the query leaves {mode} out",
                )
        in_row = snapshot.trips[in_trip]
        out_row = snapshot.trips[out_trip]
        alight = -1
        for ev in range(in_row.first_event + 1, in_row.first_event + in_row.event_count):
            if tt.platform_complex[tt.platform_idx[ev]] == cx:
                alight = ev
        board = -1
        for ev in range(out_row.first_event + out_row.event_count - 2, out_row.first_event - 1, -1):
            if tt.platform_complex[tt.platform_idx[ev]] == cx:
                board = ev
        if alight == -1 or board == -1:
            missing = in_trip if alight == -1 else out_trip
            return _detail(
                "no-path",
                "no-path.does-not-call",
                train(missing) | at_station,
                f"{name(missing)} does not call at {station} (there)",
            )
        if tt.drop_off[alight] != 0:
            return _detail(
                "no-path",
                "no-path.no-alighting",
                train(in_trip) | at_station,
                f"{name(in_trip)} does not let passengers off at {station}",
            )
        if tt.pickup[board] != 0:
            return _detail(
                "no-path",
                "no-path.no-boarding",
                train(out_trip) | at_station,
                f"{name(out_trip)} does not take passengers at {station}",
            )
        in_ride = Ride(in_trip, -1, alight)
        out_ride = Ride(out_trip, board, -1)
        ctx = self._context(tt, in_ride, out_ride, query.profile)
        available = _num(float(tt.departure[board]) - ctx.at)
        personal = self.personal.estimate(ctx)
        conservative = self.conservative.estimate(ctx)
        if personal is None and conservative is None:
            return _detail(
                "no-path",
                "no-path.no-walking-path",
                at_station,
                f"no legal walking path between these platforms at {station}",
            )
        if not any(e is not None and e.seconds <= available for e in (personal, conservative)):
            return TransferDiagnosis(
                "infeasible", available_s=available, needed=personal or conservative
            )

        # Can the inbound train be reached from the origin in the window, and the destination
        # from the onward train? Searched with the same pass-2 model, with a generous ride limit.
        stats = Stats()
        assert query.depart_after is not None  # explain_transfer takes depart-after queries
        searched = plan.result.window
        # The window of the search itself (M17: earlier_s before depart_after, not before now).
        window_start, window_end = (
            (query.depart_after, query.depart_after + query.window_s)
            if searched is None
            else (searched.start, searched.end)
        )
        prefixes = [
            f
            for f in self._range(
                tt,
                plan.from_,
                list(plan.departures),
                kind=KIND_COMBINED,
                profile=query.profile,
                use_band=True,
                max_trips=DIAGNOSIS_MAX_TRIPS,
                window_end=window_end,
                target_event=alight,
                keep_trips=(in_trip,),
                left_out=left_out,
                stats=stats,
            )
            if window_start <= f.label.dep <= window_end
        ]
        window = f"{format_local_time(window_start)}–{format_local_time(window_end)}"
        if not prefixes:
            return _detail(
                "outside-window",
                "outside-window.inbound-unreachable",
                train(in_trip)
                | at_station
                | {"arrival": ctx.at, "windowStart": window_start, "windowEnd": window_end},
                f"{name(in_trip)} (arrives {station} {format_local_time(ctx.at)}) cannot be "
                f"reached leaving between {window}",
            )
        suffix_outcome = search(
            tt.a,
            self.needed.arrays(KIND_COMBINED, query.profile),
            len(snapshot.complexes),
            SearchSpec(
                use_band=True,
                max_trips=DIAGNOSIS_MAX_TRIPS,
                target_complex=plan.to,
                skip_complexes=(cx,),
                first_round_trips=(out_trip,),
                rule_horizon_s=self.rule_horizon_s,
                board_until=window_end + JOURNEY_HORIZON_S,
                modes_left_out=left_out,
            ),
            [Seed(ctx.from_platform_idx, ctx.at, in_trip, True)],
        )
        suffixes = list(suffix_outcome.found)
        if not suffixes:
            return _detail(
                "outside-window",
                "outside-window.destination-unreachable",
                train(out_trip) | {"transfers": DIAGNOSIS_MAX_TRIPS - 1},
                f"the destination cannot be reached after {name(out_trip)} within "
                f"{DIAGNOSIS_MAX_TRIPS - 1} transfers",
            )
        k1 = min(f.label.round for f in prefixes)
        k2 = min(s.round for s in suffixes)
        if k1 + k2 - 1 > query.max_transfers:
            return TransferDiagnosis("max-transfers", needed_transfers=k1 + k2 - 1)
        prefix = prefixes[0].label
        first = True
        for f in prefixes:
            if f.label.round != k1:
                continue
            if first:
                prefix, first = f.label, False
            elif f.label.dep > prefix.dep:
                prefix = f.label
        budget = query.max_transfers + 1 - k1
        suffix: Label | None = None
        for s in suffixes:
            if s.round > budget:
                continue
            if (
                suffix is None
                or s.arr < suffix.arr
                or (s.arr == suffix.arr and s.round < suffix.round)
            ):
                suffix = s
        assert suffix is not None  # k2 ≤ budget, so one suffix qualifies
        through = Journey(
            (), prefix.dep, suffix.arr, k1 + suffix.round - 1, max(prefix.band, suffix.band)
        )

        def as_journey(it: Itinerary) -> Journey:
            return Journey((), it.departure, it.arrival, it.transfers, 0)

        for it in (*plan.result.aggressive, *plan.result.baseline):
            if dominates(as_journey(it), through, False):
                return TransferDiagnosis("dominated-by", itinerary=it)
        raw = next(
            (j for j in plan.pass2 if dominates(j, through, True, window_end)), None
        ) or next((j for j in plan.pass2 if dominates(j, through, False, window_end)), None)
        if raw is not None:
            stage: Pass = (
                "aggressive" if self._has_tight_transfer(tt, raw, query.profile) else "baseline"
            )
            ref = plan.build.reference(raw.dep)
            if stage == "aggressive" and ref is not None and not saves_time(plan.build, raw):
                # Decision M12: the bet through this transfer is not shown because this official
                # itinerary, leaving no earlier, arrives as early.
                return TransferDiagnosis(
                    "saves-no-time", itinerary=plan.build.itinerary(ref, "baseline")
                )
            itinerary = plan.build.itinerary(raw, stage)
            floor = query.profile.confidence_floor
            p_make = _chance_of(itinerary)
            hidden = floor is not None and p_make is not None and p_make < floor
            if stage == "aggressive" and hidden:
                # The bet is not shown because its chance is below the profile's confidence floor.
                return TransferDiagnosis(
                    "below-confidence-floor", itinerary=itinerary, p_make=p_make, floor=floor
                )
            return TransferDiagnosis("dominated-by", itinerary=itinerary)
        return _detail(  # pragma: no cover - pass 2 always holds a journey this good
            "outside-window",
            "outside-window.not-returned",
            {"departure": _num(through.dep)},
            f"a journey through this transfer exists (leaving "
            f"{format_local_time(through.dep)}) but was not returned",
        )


def _detail(
    kind: Literal["no-path", "outside-window"], code: str, params: TextParams, detail: str
) -> TransferDiagnosis:
    return TransferDiagnosis(kind, detail=detail, code=code, params=params)


def _num(x: float) -> Any:
    """An epoch or duration as a plain number: an int when integral, else the float."""
    f = float(x)
    return int(f) if f.is_integer() else f


def _add(stats: Stats, outcome: object) -> None:
    stats.runs += outcome.runs  # type: ignore[attr-defined]
    stats.rounds += outcome.rounds  # type: ignore[attr-defined]
    stats.labels += outcome.labels  # type: ignore[attr-defined]
    stats.boardings += outcome.boardings  # type: ignore[attr-defined]


def _found(outcome: object, tt: Timetable) -> list[_Found]:
    state = outcome.state  # type: ignore[attr-defined]
    return [
        _Found(lab, functools.partial(journey_of, lab, state, tt))
        for lab in outcome.found  # type: ignore[attr-defined]
    ]


def _official_only(
    official: TransferEstimate | None, personal: TransferEstimate | None, available: float
) -> RiskDriver:
    """Why a change only the official rules allow is shown with unknown risk."""
    why = official.assumptions[0].code if official is not None and official.assumptions else ""
    designated = why in ("official.designated", "official.timed")
    params: dict[str, TextParam] = {}
    if designated:
        basis = "allowed by an NS-designated connection"
    else:
        official_s = js_round(official.seconds if official else 0)
        params["officialS"] = official_s
        basis = f"meets NS's change time ({num_str(official_s)} s)"
    if personal is None:
        code = (
            "official-only.designated-no-path"
            if designated
            else "official-only.change-time-no-path"
        )
        return RiskDriver("official-only", f"{basis}; your model has no walking path", code, params)
    needs = js_round(personal.seconds)
    params |= {"personalS": needs, "availableS": available}
    code = "official-only.designated" if designated else "official-only.change-time"
    return RiskDriver(
        "official-only",
        f"{basis}, but your profile needs {num_str(needs)} s for the "
        f"{num_str(available)} s available",
        code,
        params,
    )


def _feasible(
    candidates: list[TransferEstimate | None], available: float
) -> TransferEstimate | None:
    """The estimate that makes the transfer feasible with the least time (None: none does)."""
    best: TransferEstimate | None = None
    for e in candidates:
        if e is not None and e.seconds <= available and (best is None or e.seconds < best.seconds):
            best = e
    return best


def _same(value: Fallback | None) -> Fallback | None:
    return value


def _whistle_on(profile: MobilityProfile) -> MobilityProfile:
    """``profile`` respecting the door-close lead: how pass-1 changes are judged (M11)."""
    return (
        profile
        if profile.respect_door_close_lead
        else replace(profile, respect_door_close_lead=True)
    )


def _live_age_s(tt: Timetable, asked_at: float) -> float:
    """How old the timetable's realtime data is at ``asked_at`` (0 without an overlay)."""
    return 0 if tt.overlay is None else max(0, asked_at - tt.overlay.as_of)


def _platform_state(tt: Timetable, ev: int) -> PlatformState:
    confirmed = tt.ev.trip_realtime[int(tt.snapshot.events.trip_idx[ev])] == 1
    ok = bool(confirmed and tt.ev.platform_unresolved[ev] == 0)
    return PlatformState(
        planned_idx=int(tt.snapshot.events.platform_idx[ev]),
        actual_idx=int(tt.platform_idx[ev]) if ok else None,
        confirmed=ok,
    )


def _in_bet(leg: TransferLeg) -> bool:
    """Transfers the bet depends on: tight ones, and those only an official rule allows."""
    return leg.tight or any(d.kind == "official-only" for d in leg.risk.drivers)


def _product(values: list[float]) -> float:
    p: float = 1
    for v in values:
        p = p * v
    return p


def _bet_terms(
    legs: list[TransferLeg],
) -> tuple[list[TransferLeg], float | None, list[float] | None]:
    """The changes a bet depends on, the chance of making them all (None when one is unknown)
    and their fallbacks' arrivals (None when one is missing)."""
    tight = [leg for leg in legs if _in_bet(leg)]
    ps = [leg.risk.p_make for leg in tight]
    fs = [None if leg.fallback is None else leg.fallback.arrival for leg in tight]
    p_make = _product([p for p in ps if p is not None]) if all(p is not None for p in ps) else None
    fallbacks: list[float] | None = (
        [f for f in fs if f is not None] if all(f is not None for f in fs) else None
    )
    return tight, p_make, fallbacks


def _expected_miss(
    tight: list[TransferLeg], fallbacks: list[float], cost: Callable[[float], float]
) -> tuple[float, float]:
    """Σ_i (Π_{j<i} p_j)(1 − p_i) cost(F_i), and Π p_i: the expected cost of missing a change
    (each fallback's cost weighted by the chance of reaching that change and missing it), and
    the chance of making them all. Every p_i is known."""
    reach: float = 1
    total: float = 0
    for leg, f in zip(tight, fallbacks, strict=True):
        p = leg.risk.p_make
        assert p is not None
        total += reach * (1 - p) * cost(f)
        reach *= p
    return total, reach


def bet_of(arrival: float, legs: list[TransferLeg], reference: float | None) -> Bet | None:
    """The bet of docs/risk-model.md for an aggressive itinerary."""
    if reference is None:
        return None
    tight, p_make, fallbacks = _bet_terms(legs)
    expected: float | None = None
    if p_make is not None and fallbacks is not None:
        # E[arrival] − reference, summed as differences (epochs are large numbers).
        lateness, reach = _expected_miss(tight, fallbacks, lambda f: f - reference)
        lateness += reach * (arrival - reference)
        expected = -lateness
    return Bet(
        p_make=p_make,
        saving_if_made_s=_num(reference - arrival),
        cost_if_missed_vs_baseline_s=None
        if fallbacks is None
        else (max(f - reference for f in fallbacks) if fallbacks else -math.inf),
        expected_saving_s=expected,
        free_bet=fallbacks is not None and all(f <= reference for f in fallbacks),
    )


def deadline_bet_of(
    departure: float, legs: list[TransferLeg], latest: Journey | None, deadline: float
) -> Bet:
    """The bet of an aggressive itinerary in an arrive-by plan (decision D24): it leaves later
    than ``latest``, the latest official journey arriving by ``deadline``, and missing a
    transfer may make you late. The expected saving is the later departure minus the expected
    lateness past the deadline (docs/risk-model.md). Without ``latest`` (no official journey
    arrives in time) there is no saving, so no expected saving and no cost against it; the
    chance and the lateness if missed are there all the same."""
    return _deadline_bet(
        departure,
        legs,
        None if latest is None else (latest.dep, latest.arr),
        deadline,
    )


def _deadline_bet(
    departure: float,
    legs: list[TransferLeg],
    latest: tuple[float, float | None] | None,
    deadline: float,
) -> Bet:
    """``deadline_bet_of`` with the latest official journey as (departure, arrival); an unknown
    arrival leaves the cost against it unknown."""
    tight, p_make, fallbacks = _bet_terms(legs)
    saving = None if latest is None else _num(departure - latest[0])
    expected: float | None = None
    if saving is not None and p_make is not None and fallbacks is not None:
        lateness, _ = _expected_miss(tight, fallbacks, lambda f: max(0, f - deadline))
        expected = saving - lateness
    return Bet(
        p_make=p_make,
        saving_if_made_s=saving,
        cost_if_missed_vs_baseline_s=None
        if fallbacks is None or latest is None or latest[1] is None
        else (_num(max(f - latest[1] for f in fallbacks)) if fallbacks else -math.inf),
        expected_saving_s=expected,
        free_bet=fallbacks is not None and all(f <= deadline for f in fallbacks),
        late_if_missed_s=None
        if fallbacks is None
        else (_num(max(f - deadline for f in fallbacks)) if fallbacks else -math.inf),
    )


def _chance_of(it: Itinerary) -> float | None:
    ps = [leg.risk.p_make for leg in it.legs if isinstance(leg, TransferLeg) and _in_bet(leg)]
    return _product([p for p in ps if p is not None]) if all(p is not None for p in ps) else None


def rank(items: list[Itinerary], floor: float | None) -> list[Itinerary]:
    """Decision M17 (the order of M3): by departure, then arrival, then fewer transfers. A
    profile's confidence floor hides known options below it (M3)."""
    kept: list[Itinerary] = []
    for it in items:
        p = _chance_of(it)
        if floor is None or p is None or p >= floor:
            kept.append(it)
    return sorted(kept, key=lambda it: (it.departure, it.arrival, it.transfers))


def create_engine(
    snapshot: TimetableSnapshot,
    transfer_models: TransferModels,
    risk: RiskModel,
    timetables: TimetableSource | None = None,
) -> SprinterEngine:
    """Calibration is read only by the transfer and risk models. Engines of one snapshot may
    share ``timetables`` (a ``Timetables`` of that snapshot object, or another
    ``TimetableSource`` of it); a source of another snapshot makes every search raise
    ``ValueError``."""
    return SprinterEngine(snapshot, transfer_models, risk, timetables)
