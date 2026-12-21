"""Property tests over random DSL networks (hypothesis).

Random networks of rail, metro, tram and bus stops and trips (buses also at tram stops, as at
GTFS-NL stops served by both) with trip-specific official rules, realtime overlays (delays,
skipped stops, cancellations, platform changes), calibration, trips past midnight and on the
next service date, the whistle option (M11), earlier departures (``earlier_s``, M17) and a
choice of modes (decision D34: the reference boards only trips of the chosen modes, and no
journey the search returns rides a mode left out):
- pass 1 finds exactly the official-rule Pareto optima that the exhaustive reference finds over
  the search's window (``earlier_s`` before ``depart_after`` to the window's end);
- pass 2 finds every best journey of the reference under its own rule (personal or official),
  and is never worse than pass 1;
- every emitted transfer fits (needed ≤ available) under the model that justified it, and a
  personal estimate never needs less than alight + gates + door lead (when respected) + reserve;
- no bet is shown that an official journey leaving no earlier beats or equals on arrival, also
  when that journey leaves after the window (M12);
- itineraries are well formed;
- each transfer model's ``needed_seconds`` equals its ``estimate``, whose breakdown sums to the
  total;
- arrive by (decision D24): per number of rides the latest departure arriving in time, and bets
  that leave later with their lateness if missed (``helpers.check_arrive_by``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Any

from hypothesis import HealthCheck, assume, event, given, settings
from hypothesis import strategies as st

from sprinter_contracts.realtime import RealtimeOverlay
from sprinter_engine.engine import JOURNEY_HORIZON_S, SprinterEngine, modes_left_out
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.realtime.overlay import apply_overlay, planned_events
from sprinter_engine.risk import create_risk_model
from sprinter_engine.search.bounds import shortest_ride_s
from sprinter_engine.search.journey import dominates
from sprinter_engine.search.needed import (
    KIND_COMBINED,
    KIND_CONSERVATIVE,
    KIND_PERSONAL,
    NeededTables,
)
from sprinter_engine.search.raptor import SearchSpec, Seed, search
from sprinter_engine.search.timetable import build_timetable
from sprinter_engine.testing import network
from sprinter_engine.testing.dsl import BuiltNetwork, PlatformRef, Stop
from sprinter_engine.testing.reference import pareto_front, reference_front
from sprinter_engine.transfer import create_transfer_models
from sprinter_engine.transfer.conservative import FLOOR_PROFILE, ConservativeModel
from sprinter_engine.transfer.constants import BEST_DOOR_ASSUMPTION
from sprinter_engine.transfer.modes import door_lead_s, trip_mode, uses_station_time
from sprinter_engine.transfer.paths import PathCatalog
from sprinter_engine.transfer.personal import PersonalModel
from sprinter_engine.types import (
    CalibrationState,
    PairCalibrationEntry,
    PersonalCalibration,
    Query,
    RideLeg,
    TransferContext,
    TransferLeg,
)

from .helpers import ALL_MODES, check_arrive_by, close
from .test_search_invariants import PUNCTUAL

STATIONS = 5
# NS standard change times per station (decision D28): none (the mode default), the values in
# NS IFF, and 420 s, above the 300 s between modes, so it sets the rule horizon.
STATION_TIMES = st.lists(
    st.sampled_from([None, 120, 240, 300, 420]), min_size=STATIONS, max_size=STATIONS
)
CODES = ("1", "2", "3")

stops_ = st.fixed_dictionaries(
    {
        "station": st.integers(0, STATIONS - 1),
        "platform": st.integers(0, 3),
        "travel_s": st.integers(60, 1500),
        "dwell_s": st.integers(0, 180),
    }
)
trips_ = st.fixed_dictionaries(
    {
        "start_s": st.one_of(
            st.integers(7 * 3600, 9 * 3600),
            st.integers(7 * 3600, 9 * 3600),
            st.integers(7 * 3600, 9 * 3600),
            st.integers(7 * 3600, 9 * 3600),
            st.integers(23 * 3600 + 1800, 24 * 3600 + 1800),
        ),
        "next_date": st.booleans(),
        "mode": st.sampled_from(["rail", "rail", "metro", "tram", "bus"]),
        "anchor": st.one_of(
            st.none(),
            *[
                st.fixed_dictionaries(
                    {
                        "trip": st.integers(0, 60),
                        "stop": st.integers(0, 4),
                        "offset_s": st.integers(-60, 420),
                    }
                )
            ]
            * 4,
        ),
        "stops": st.lists(stops_, min_size=1, max_size=4),
    }
)
rules_ = st.fixed_dictionaries(
    {
        "station": st.integers(0, STATIONS - 1),
        "from": st.integers(0, 3),
        "to": st.integers(0, 3),
        "type": st.sampled_from([0, 1, 2, 3]),
        "min_s": st.integers(0, 400),
        "from_trip": st.one_of(st.none(), st.integers(0, 40)),
        "to_trip": st.one_of(st.none(), st.integers(0, 40)),
    }
)
walks_ = st.fixed_dictionaries(
    {
        "station": st.integers(0, STATIONS - 1),
        "from": st.integers(0, 3),
        "to": st.integers(0, 3),
        "horizontal": st.integers(5, 400),
        "up": st.integers(0, 12),
        "down": st.integers(0, 12),
        "escalator": st.booleans(),
        "lifts": st.sampled_from([0, 0, 0, 1]),
    }
)
stop_updates_ = st.fixed_dictionaries(
    {
        "pos": st.integers(0, 4),
        "arrival": st.one_of(st.none(), st.integers(-120, 600)),
        "departure": st.one_of(st.none(), st.integers(-120, 600)),
        "skipped": st.integers(0, 9).map(lambda v: v < 2),
        "platform": st.one_of(st.none(), st.integers(0, 3)),
    }
)
trip_updates_ = st.fixed_dictionaries(
    {
        "trip": st.integers(0, 60),
        "cancelled": st.integers(0, 9).map(lambda v: v == 0),
        "stops": st.lists(stop_updates_, max_size=3),
    }
)
calibration_ = st.one_of(
    st.none(),
    st.fixed_dictionaries(
        {
            "alpha": st.integers(50, 150),
            "pairs": st.lists(
                st.fixed_dictionaries(
                    {
                        "station": st.integers(0, STATIONS - 1),
                        "from": st.integers(0, 3),
                        "to": st.integers(0, 3),
                        "beta_s": st.integers(-300, 60),
                        "bucket": st.sampled_from(["weekday-peak", "weekday-offpeak", "weekend"]),
                    }
                ),
                max_size=6,
            ),
        }
    ),
)
capped_calibration_ = st.fixed_dictionaries(
    {
        # Decision M14: α within 0.7–1.4, β from −30 s; +180 s is the fit's data-quality bound.
        "alpha": st.integers(70, 140),
        "pairs": st.lists(
            st.fixed_dictionaries(
                {
                    "station": st.integers(0, STATIONS - 1),
                    "from": st.integers(0, 3),
                    "to": st.integers(0, 3),
                    "beta_s": st.integers(-30, 180),
                    "bucket": st.sampled_from(["weekday-peak", "weekday-offpeak", "weekend"]),
                }
            ),
            min_size=1,
            max_size=8,
        ),
    }
)
cases = st.fixed_dictionaries(
    {
        "platforms": st.lists(st.integers(1, 3), min_size=STATIONS, max_size=STATIONS),
        "metro": st.lists(st.booleans(), min_size=STATIONS, max_size=STATIONS),
        "tram": st.lists(st.booleans(), min_size=STATIONS, max_size=STATIONS),
        "bus": st.lists(st.booleans(), min_size=STATIONS, max_size=STATIONS),
        "station_times": STATION_TIMES,
        "trips": st.lists(trips_, min_size=8, max_size=30),
        "rules": st.lists(rules_, max_size=10),
        "walks": st.lists(walks_, max_size=8),
        "profile": st.sampled_from(["relaxed", "brisk", "running", "sprint"]),
        "from_trip": st.integers(0, 60),
        "to_trip": st.integers(0, 60),
        "lead_s": st.integers(0, 900),
        "window_s": st.integers(600, 7200),
        "earlier_s": st.sampled_from([0, 0, 600, 1800]),
        "max_transfers": st.sampled_from([0, 1, 2, 2, 3, 3]),
        "overlay": st.one_of(st.none(), st.lists(trip_updates_, max_size=8)),
        "calibration": calibration_,
        "respect": st.booleans(),
        "modes": st.one_of(
            st.none(),
            st.none(),
            st.sets(st.sampled_from(["rail", "metro", "tram", "bus"]), min_size=1),
        ),
    }
)


def _hms(s: int) -> str:
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


@dataclass(frozen=True)
class Built:
    net: BuiltNetwork
    query: Query
    overlay: RealtimeOverlay | None
    calibration: CalibrationState | None


def _pair_key(p: dict[str, Any], pick: Any) -> str:
    st_ = p["station"]
    a = pick(st_, p["from"], False) or "m"
    b = pick(st_, p["to"], False) or "m"
    return f"stoparea:s{st_}|s{st_}-{a}|s{st_}-{b}|{p['bucket']}"


def build(c: dict[str, Any]) -> Built | None:
    def codes(s: int) -> list[PlatformRef]:
        tram: list[PlatformRef] = [(None, "tram")] if c.get("tram", [False] * STATIONS)[s] else []
        bus: list[PlatformRef] = [(None, "bus")] if c.get("bus", [False] * STATIONS)[s] else []
        return [*CODES[: c["platforms"][s]], *([None] if c["metro"][s] else []), *tram, *bus]

    def mode_of(ref: PlatformRef) -> str:
        return ref[1] if isinstance(ref, tuple) else "metro" if ref is None else "rail"

    def pick(s: int, i: int, mode: str | bool) -> PlatformRef:
        """A platform of station s for ``mode`` (False: rail; "any": every kind), or any when it
        has none. A bus also calls at tram stops (a GTFS-NL stop served by tram and bus is a
        tram stop)."""
        wanted = "rail" if mode is False else "metro" if mode is True else mode
        kinds = ("bus", "tram") if wanted == "bus" else (wanted,)
        listed = [ref for ref in codes(s) if mode_of(ref) in kinds]
        pool = listed or codes(s)
        return pool[i % len(pool)]

    b = network()
    times = c.get("station_times", [None] * STATIONS)
    for s in range(STATIONS):
        b.station(f"s{s}", f"S{s}", codes(s), standard_change_s=times[s])
    built: list[tuple[str, list[dict[str, int]], set[int]]] = []
    for t, trip in enumerate(c["trips"]):
        stops: list[dict[str, int]] = []
        time = trip["start_s"]
        station = trip["stops"][0]["station"]
        rest = trip["stops"]
        ancestors: set[int] = set()
        anchor = None if trip["anchor"] is None or not built else trip["anchor"]
        if anchor is not None:
            at_idx = anchor["trip"] % len(built)
            at = built[at_idx]
            ancestors = {*at[2], at_idx}
            calls = at[1][1:]
            call = calls[anchor["stop"] % len(calls)]
            station = call["station"]
            time = max(0, call["arrival"] + anchor["offset_s"])
        else:
            rest = trip["stops"][1:]
        stops.append(
            {
                "station": station,
                "platform": trip["stops"][0]["platform"],
                "arrival": time,
                "departure": time,
            }
        )
        time += trip["stops"][0]["travel_s"]
        for s in rest:
            if s["station"] == stops[-1]["station"]:
                continue
            stops.append(
                {
                    "station": s["station"],
                    "platform": s["platform"],
                    "arrival": time,
                    "departure": time + s["dwell_s"],
                }
            )
            time += s["dwell_s"] + s["travel_s"]
        if len(stops) < 2:
            continue
        mode = trip.get("mode", "metro" if trip.get("metro") else "rail")
        label = f"{ {'rail': 'IC', 'metro': 'M', 'tram': 'T', 'bus': 'B'}[mode] } {t + 1}"
        next_date = trip["next_date"] and stops[0]["arrival"] >= 86400
        shift = 86400 if next_date else 0
        dsl: list[Stop] = [
            (
                f"s{s['station']}",
                pick(s["station"], s["platform"], mode),
                _hms(s["arrival"] - shift),
                _hms(s["departure"] - shift),
            )
            for s in stops
        ]
        b.trip(
            label,
            dsl,
            mode=mode,
            service_date="20261212" if next_date else None,
        )
        built.append((label, stops, ancestors))
    if len(built) < 2:
        return None
    for r in c["rules"]:
        b.rule(
            f"s{r['station']}",
            pick(r["station"], r["from"], "any"),
            pick(r["station"], r["to"], "any"),
            r["type"],
            min_s=r["min_s"] if r["type"] == 2 else None,
            from_trip=None if r["from_trip"] is None else built[r["from_trip"] % len(built)][0],
            to_trip=None if r["to_trip"] is None else built[r["to_trip"] % len(built)][0],
        )
    for w in c["walks"]:
        b.walk(
            f"s{w['station']}",
            pick(w["station"], w["from"], "any"),
            pick(w["station"], w["to"], "any"),
            horizontal_m=w["horizontal"],
            stairs_up_rise_m=w["up"],
            stairs_down_rise_m=w["down"],
            escalators=[{"direction": "up", "length_m": 20, "rise_m": 6}] if w["escalator"] else [],
            lifts=w["lifts"],
            geometry="osm",
        )
    origin_idx = c["from_trip"] % len(built)
    origin = built[origin_idx]
    chained = [x for x in built if origin_idx in x[2]]
    pool = chained if chained and c["to_trip"] % 4 != 0 else built
    destination = pool[c["to_trip"] % len(pool)]
    frm = origin[1][0]["station"]
    to = destination[1][-1]["station"]
    if frm == to:
        return None
    net = b.build()
    overlay = None
    if c["overlay"] is not None:
        updates = []
        for u in c["overlay"]:
            target = built[u["trip"] % len(built)]
            trip_id = net.snapshot.trips[net.trip_idx(target[0])].id
            stops_u = []
            for s in u["stops"]:
                pos = s["pos"] % len(target[1])
                at_station = target[1][pos]["station"]
                stops_u.append(
                    {
                        "seq": pos + 1,
                        "arrival_delay_s": s["arrival"],
                        "departure_delay_s": s["departure"],
                        "skipped": s["skipped"],
                        "actual_platform_code": None
                        if s["platform"] is None
                        else pick(at_station, s["platform"], False),
                    }
                )
            updates.append({"trip_id": trip_id, "cancelled": u["cancelled"], "stops": stops_u})
        overlay = RealtimeOverlay.model_validate(
            {"format_version": 1, "as_of": 0, "snapshot_id": "dsl", "sources": [], "trips": updates}
        )
    calibration = None
    if c["calibration"] is not None:
        cal = c["calibration"]
        alpha = PersonalCalibration(cal["alpha"] / 100, 5)
        calibration = CalibrationState(
            personal=dict.fromkeys(("relaxed", "brisk", "running", "sprint"), alpha),
            pairs={
                _pair_key(p, pick): PairCalibrationEntry(p["beta_s"], 5, 3) for p in cal["pairs"]
            },
        )
    profile = replace(DEFAULT_PROFILES[c["profile"]], respect_door_close_lead=c["respect"])
    query = Query(
        from_=f"stoparea:s{frm}",
        to=f"stoparea:s{to}",
        depart_after=net.time(_hms(max(0, origin[1][0]["departure"] - c["lead_s"]))),
        window_s=c["window_s"],
        profile=profile,
        max_transfers=c["max_transfers"],
        earlier_s=c.get("earlier_s", 0),
        modes=None if c.get("modes") is None else tuple(sorted(c["modes"])),
    )
    return Built(net, query, overlay, calibration)


@settings(max_examples=1000, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(cases)
def test_pass_1_is_the_reference_pass_2_never_worse_every_transfer_fits(c: dict[str, Any]) -> None:
    check_invariants(c)


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(cases, capped_calibration_)
def test_invariants_hold_under_any_calibration_within_the_caps(
    c: dict[str, Any], calibration: dict[str, Any]
) -> None:
    """What the learning loop can produce: needed ≤ available for every emitted transfer, pass 2
    never worse than pass 1, and the fixed terms never shortened."""
    check_invariants({**c, "calibration": calibration})


def check_invariants(c: dict[str, Any]) -> None:
    built = build(c)
    assume(built is not None)
    assert built is not None
    net, query, overlay, calibration = built.net, built.query, built.overlay, built.calibration
    snap = net.snapshot
    models = create_transfer_models(snap, net.stations, calibration)
    engine = SprinterEngine(snap, models, create_risk_model(snap, None, calibration))
    profile = query.profile
    plan = engine.plan(query, overlay)
    event(f"baseline: {bool(plan.result.baseline)}, aggressive: {bool(plan.result.aggressive)}")
    trip_index = {t.id: i for i, t in enumerate(snap.trips)}
    ev = planned_events(snap) if overlay is None else apply_overlay(snap, overlay, trip_index)
    window_end = query.depart_after + query.window_s
    # Decision M17: the search's window starts earlier_s before depart_after (no clock here).
    window_start = query.depart_after - query.earlier_s
    assert plan.result.window is None or plan.result.window.start == window_start
    complex_idx = {x.id: i for i, x in enumerate(snap.complexes)}

    def ctx(frm: int, to: int, in_trip: int, out_trip: int, at: float) -> TransferContext:
        return TransferContext(
            snap.platforms[frm].complex_idx, frm, to, profile, at, in_trip, out_trip
        )  # type: ignore[arg-type]

    def official(frm: int, to: int, in_trip: int, out_trip: int, at: float) -> float | None:
        return models.conservative.needed_seconds(ctx(frm, to, in_trip, out_trip, at))  # type: ignore[attr-defined, no-any-return]

    max_rides = max(1, query.max_transfers + 1)
    modes = query.modes
    reference = reference_front(
        snap, ev, official, complex_idx[query.from_], complex_idx[query.to],
        window_start, window_end, max_rides, modes=modes,
    )  # fmt: skip
    pass1 = pareto_front(
        [(j.dep, j.arr, j.transfers + 1) for j in plan.pass1 if j.dep <= window_end]
    )
    assert pass1 == reference

    def personal_or_official(
        frm: int, to: int, in_trip: int, out_trip: int, at: float
    ) -> float | None:
        cons = official(frm, to, in_trip, out_trip, at)
        pers = models.aggressive.needed_seconds(ctx(frm, to, in_trip, out_trip, at))  # type: ignore[attr-defined]
        return cons if pers is None else pers if cons is None else min(pers, cons)

    reference2 = reference_front(
        snap, ev, personal_or_official, complex_idx[query.from_], complex_idx[query.to],
        window_start, window_end, max_rides, modes=modes,
    )  # fmt: skip
    # Decision D34: no journey of either pass rides a mode left out.
    tt = engine.timetable(overlay)
    if modes is not None:
        for j in (*plan.pass1, *plan.pass2):
            assert all(tt.trip_mode[r.trip] in modes for r in j.rides)
        event(f"modes chosen: {len(modes)}")
    for dep, arr, rides in reference2:
        assert any(
            j.dep <= window_end and j.dep >= dep and j.arr <= arr and j.transfers + 1 <= rides
            for j in plan.pass2
        )
    for j1 in (j for j in plan.pass1 if j.dep <= window_end):
        assert any(dominates(j2, j1, False, window_end) for j2 in plan.pass2)
    in1 = [j.arr for j in plan.pass1 if j.dep <= window_end]
    in2 = [j.arr for j in plan.pass2 if j.dep <= window_end]
    if in1:
        assert min(in2) <= min(in1)

    # Decision M12: no bet that an official journey leaving no earlier arrives no later than,
    # also one leaving after the window (the search's run after it, boarding for a day more).
    official_later = reference_front(
        snap, ev, official, complex_idx[query.from_], complex_idx[query.to],
        window_start, window_end + JOURNEY_HORIZON_S, max_rides, window_end + JOURNEY_HORIZON_S,
        modes=modes,
    )  # fmt: skip
    for it in plan.result.aggressive:
        assert not any(
            dep >= it.departure and arr <= it.arrival for dep, arr, _ in official_later
        ), (it.departure, it.arrival)

    for it in (*plan.result.baseline, *plan.result.aggressive):
        assert isinstance(it.legs[0], RideLeg) and isinstance(it.legs[-1], RideLeg)
        assert it.transfers <= c["max_transfers"]
        assert window_start <= it.departure <= window_end
        tight = 0
        for i, leg in enumerate(it.legs):
            if isinstance(leg, RideLeg):
                assert i % 2 == 0
                assert modes is None or leg.mode in modes
                trip = snap.trips[leg.trip_idx]
                events = range(trip.first_event, trip.first_event + trip.event_count)

                def alight_after(b: int, leg: RideLeg = leg, events: range = events) -> int | None:
                    return next(
                        (
                            e
                            for e in events
                            if e > b
                            and ev.arrival[e] == leg.arrival
                            and snap.events.platform_idx[e] == leg.to.planned_idx
                            and ev.drop_off[e] == 0
                        ),
                        None,
                    )

                board = next(
                    (
                        e
                        for e in events
                        if ev.departure[e] == leg.departure
                        and snap.events.platform_idx[e] == leg.from_.planned_idx
                        and ev.pickup[e] == 0
                        and alight_after(e) is not None
                    ),
                    None,
                )
                assert board is not None
                alight = alight_after(board)
                assert alight is not None and alight > board
                continue
            assert i % 2 == 1
            before, after = it.legs[i - 1], it.legs[i + 1]
            assert isinstance(before, RideLeg) and isinstance(after, RideLeg)
            assert isinstance(leg, TransferLeg)
            assert leg.inbound_trip_idx == before.trip_idx
            assert leg.onward_trip_idx == after.trip_idx
            assert leg.inbound_trip_idx != leg.onward_trip_idx
            assert leg.available_s == after.departure - before.arrival
            assert snap.platforms[leg.from_.planned_idx].complex_idx == leg.complex_idx
            assert snap.platforms[leg.to.planned_idx].complex_idx == leg.complex_idx
            assert leg.needed.seconds <= leg.available_s + 1e-9
            assert leg.slack_s >= -1e-9
            frm = (
                leg.from_.actual_idx if leg.from_.actual_idx is not None else leg.from_.planned_idx
            )
            to = leg.to.actual_idx if leg.to.actual_idx is not None else leg.to.planned_idx
            leg_ctx = TransferContext(
                leg.complex_idx,
                frm,
                to,
                profile,
                before.arrival,
                leg.inbound_trip_idx,
                leg.onward_trip_idx,
            )
            conservative = models.conservative.estimate(leg_ctx)
            personal = models.aggressive.estimate(leg_ctx)
            assert leg.conservative_needed_s == (
                None if conservative is None else conservative.seconds
            )
            if leg.needed.assumptions[0] == BEST_DOOR_ASSUMPTION:
                b = leg.needed.breakdown
                lead = door_lead_s(snap.modes, after.mode) if c["respect"] else 0
                assert b.door_lead == lead
                assert b.alight == profile.alight_s
                assert b.reserve == profile.personal_reserve_s
                assert (
                    leg.needed.seconds
                    >= profile.alight_s + b.gates + lead + profile.personal_reserve_s - 1e-9
                )
            if it.kind == "baseline":
                assert conservative is not None and conservative.seconds <= leg.available_s
                assert not leg.tight
            if leg.tight:
                tight += 1
                assert personal is not None and personal.seconds <= leg.available_s + 1e-9
                assert conservative is None or conservative.seconds > leg.available_s
                assert leg.fallback is not None
            assert leg.risk.drivers
            assert after.departure >= before.arrival
        if it.kind == "aggressive":
            assert tight > 0
            assert it.label == "sprinter-estimate"


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(cases, st.integers(0, 50), st.integers(0, 50), st.integers(0, 30), st.integers(0, 30))
def test_the_fast_path_equals_the_full_estimate(
    c: dict[str, Any], a: int, b: int, t1: int, t2: int
) -> None:
    built = build(c)
    assume(built is not None)
    assert built is not None
    net = built.net
    snap = net.snapshot
    models = create_transfer_models(snap, net.stations)
    frm = a % len(snap.platforms)
    to = b % len(snap.platforms)
    ctx = TransferContext(
        snap.platforms[frm].complex_idx,
        frm,
        to,
        DEFAULT_PROFILES[c["profile"]],
        net.time("08:00"),
        t1 % len(snap.trips),
        t2 % len(snap.trips),
    )
    for model in (models.aggressive, models.conservative):
        e = model.estimate(ctx)
        assert model.needed_seconds(ctx) == (None if e is None else e.seconds)  # type: ignore[attr-defined]
        if e is not None:
            bd = e.breakdown
            total = (
                bd.alight + bd.on_platform + bd.horizontal + bd.vertical + bd.gates
                + bd.door_lead + bd.reserve + bd.calibration
            )  # fmt: skip
            assert close(e.seconds, total, 9)
            assert e.sigma_s > 0
    # Decision M18: where no rule and no NS station time applies, the official-style time is at
    # least what the default relaxed profile (whistle counted, no calibration) needs.
    conservative = models.conservative
    assert isinstance(conservative, ConservativeModel)
    if snap.platforms[frm].complex_idx == snap.platforms[to].complex_idx:
        in_mode = trip_mode(snap, ctx.inbound_trip_idx, frm)
        out_mode = trip_mode(snap, ctx.onward_trip_idx, to)
        rule = conservative.rules.lookup(frm, to, ctx.inbound_trip_idx, ctx.onward_trip_idx)
        complex_ = snap.complexes[snap.platforms[frm].complex_idx]
        if rule.kind == "none" and not uses_station_time(complex_, in_mode, out_mode):
            relaxed = PersonalModel(snap, PathCatalog(snap, net.stations))
            floor = relaxed.needed_seconds(replace(ctx, profile=FLOOR_PROFILE))
            official = conservative.needed_seconds(ctx)
            assert floor is not None and official is not None and official >= floor


PAIR_MODES = st.sampled_from(["rail", "metro", "tram", "bus"])
pairs_ = st.fixed_dictionaries(
    {
        "in": PAIR_MODES,
        "out": PAIR_MODES,
        "one_platform": st.integers(0, 4).map(lambda v: v == 0),
        "apart_m": st.integers(0, 1500),
        "walk": st.one_of(
            st.none(),
            st.fixed_dictionaries(
                {
                    "horizontal": st.integers(0, 800),
                    "up": st.integers(0, 12),
                    "down": st.integers(0, 12),
                    "escalator": st.booleans(),
                    "lifts": st.sampled_from([0, 0, 1]),
                }
            ),
        ),
        "station_time": st.sampled_from([None, None, 120, 240]),
        "rule": st.one_of(
            st.none(),
            st.fixed_dictionaries(
                {
                    "type": st.sampled_from([0, 1, 2, 3]),
                    "min_s": st.integers(0, 400),
                    "named": st.booleans(),
                }
            ),
        ),
        "profile": st.sampled_from(["relaxed", "brisk", "running", "sprint"]),
        "respect": st.booleans(),
        "kind": st.sampled_from([KIND_CONSERVATIVE, KIND_COMBINED, KIND_PERSONAL]),
    }
)


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(pairs_)
def test_the_kernel_needs_as_long_as_the_models_for_any_pair(p: dict[str, Any]) -> None:
    """For any pair of platforms and of modes, walk, station time, official rule, profile and
    pass, the compiled search boards an onward trip exactly when the Python models (pass 1: the
    conservative model with the M18 floor; pass 2: the quicker of the two; personal) say the
    change fits: the trip leaving after the time needed, not the one a second before."""
    arrival = 8 * 3600 + 10 * 60
    in_ref: PlatformRef = ("1", p["in"])
    out_ref: PlatformRef = in_ref if p["one_platform"] else ("2", p["out"])
    profile = replace(DEFAULT_PROFILES[p["profile"]], respect_door_close_lead=p["respect"])

    def build_pair(departure: int) -> BuiltNetwork:
        b = (
            network(modes=ALL_MODES)
            .station("o", "Origin", [("1", p["in"])])
            .station(
                "hub",
                "Hub",
                [in_ref] if p["one_platform"] else [in_ref, out_ref],
                standard_change_s=p["station_time"],
            )
            .station("d", "Destination", [("1", p["out"])])
            .trip("IN 1", [("o", "1", "08:00"), ("hub", in_ref, _hms(arrival))], mode=p["in"])
            .trip(
                "OUT 1",
                [("hub", out_ref, _hms(departure - 1)), ("d", "1", _hms(departure + 1200))],
                mode=p["out"],
            )
            .trip(
                "OUT 2",
                [("hub", out_ref, _hms(departure)), ("d", "1", _hms(departure + 1260))],
                mode=p["out"],
            )
        )
        w = p["walk"]
        if w is not None and not p["one_platform"]:
            b = b.walk(
                "hub", in_ref, out_ref, horizontal_m=w["horizontal"], stairs_up_rise_m=w["up"],
                stairs_down_rise_m=w["down"], lifts=w["lifts"], geometry="osm",
                escalators=[{"direction": "up", "length_m": 20, "rise_m": 6}]
                if w["escalator"]
                else [],
            )  # fmt: skip
        r = p["rule"]
        if r is not None:
            b = b.rule(
                "hub", in_ref, out_ref, r["type"],
                min_s=r["min_s"] if r["type"] == 2 else None,
                from_trip="IN 1" if r["named"] else None,
            )  # fmt: skip
        net = b.build()
        if p["one_platform"]:
            return net
        # The second platform lies apart_m north of the first (the heuristic's straight line).
        platforms = list(net.snapshot.platforms)
        i = net.platform_idx("hub", out_ref)
        platforms[i] = replace(platforms[i], lat=platforms[i].lat + p["apart_m"] / 111_195)
        return replace(net, snapshot=replace(net.snapshot, platforms=tuple(platforms)))

    def needed(net: BuiltNetwork, onward: str) -> float | None:
        snap = net.snapshot
        models = create_transfer_models(snap, net.stations)
        frm, to = net.platform_idx("hub", in_ref), net.platform_idx("hub", out_ref)
        ctx = TransferContext(
            snap.platforms[frm].complex_idx, frm, to, profile, net.time(_hms(arrival)),
            net.trip_idx("IN 1"), net.trip_idx(onward),
        )  # fmt: skip
        cons = models.conservative.needed_seconds(ctx)  # type: ignore[attr-defined]
        pers = models.aggressive.needed_seconds(ctx)  # type: ignore[attr-defined]
        if p["kind"] == KIND_CONSERVATIVE:
            return cons  # type: ignore[no-any-return]
        if p["kind"] == KIND_PERSONAL or cons is None:
            return pers  # type: ignore[no-any-return]
        return cons if pers is None else min(pers, cons)  # type: ignore[no-any-return]

    probe = needed(build_pair(arrival + 3600), "OUT 2")
    departure = arrival + (3000 if probe is None else max(1, math.ceil(probe)))
    net = build_pair(departure)
    snap = net.snapshot
    models = create_transfer_models(snap, net.stations)
    assert isinstance(models.aggressive, PersonalModel)
    assert isinstance(models.conservative, ConservativeModel)
    arrays = NeededTables(snap, models.aggressive, models.conservative).arrays(p["kind"], profile)
    tt = build_timetable(snap, {t.id: i for i, t in enumerate(snap.trips)})
    out = search(
        tt.a,
        arrays,
        len(snap.complexes),
        SearchSpec(use_band=False, max_trips=1, target_complex=2),
        [
            Seed(
                net.platform_idx("hub", in_ref), net.time(_hms(arrival)), net.trip_idx("IN 1"), True
            )
        ],
    )
    boarded = [snap.trips[int(out.state.lab_trip[f.idx])].gtfs_trip_id for f in out.found]
    fits = {
        label: (n := needed(net, label)) is not None and gap >= n
        for label, gap in (("OUT 1", departure - 1 - arrival), ("OUT 2", departure - arrival))
    }
    expected = ["OUT 1"] if fits["OUT 1"] else ["OUT 2"] if fits["OUT 2"] else []
    assert boarded == expected, (fits, probe)


@settings(max_examples=1000, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    cases,
    st.integers(1800, 4 * 3600),
    st.integers(0, 60),
    st.integers(-60, 300),
    st.one_of(st.none(), st.none(), st.integers(-4 * 3600, 600)),
)
def test_arrive_by_keeps_the_latest_departures_in_time_and_bets_that_leave_later(
    c: dict[str, Any], horizon_s: int, pick: int, shift_s: int, asked: int | None
) -> None:
    """Decision D24 against the exhaustive reference (``check_arrive_by``), with a deadline
    shortly before or after the arrival of a journey the depart-after query finds, mostly one
    that leaves later than every official journey arriving by then (so that bets come up), with
    the caller's clock somewhere before or after the departures (or none), and a delay model
    with one logged outcome for every platform pair (for the risk model only), so the chance of
    a rail change is known."""
    built = build(c)
    assume(built is not None)
    assert built is not None
    net, overlay, calibration = built.net, built.overlay, built.calibration
    snap = net.snapshot
    models = create_transfer_models(snap, net.stations, calibration)
    logged = CalibrationState(
        pairs={
            f"{snap.complexes[a.complex_idx].id}|{a.id}|{b.id}|{bucket}": PairCalibrationEntry(
                0, 10, 1
            )
            for a in snap.platforms
            for b in snap.platforms
            if a.complex_idx == b.complex_idx
            for bucket in ("weekday-peak", "weekday-offpeak", "weekend")
        }
    )
    engine = SprinterEngine(snap, models, create_risk_model(snap, PUNCTUAL, logged))
    around = engine.plan(built.query, overlay)
    # Arrivals of pass-2 journeys that leave later than every pass-1 journey arriving by then:
    # with the deadline there, the latest departure in time is a bet.
    bets = sorted(
        {
            int(j.arr)
            for j in around.pass2
            if not any(b.arr <= j.arr and b.dep >= j.dep for b in around.pass1)
        }
    )
    arrivals = (bets if bets and pick % 4 else sorted({int(j.arr) for j in around.pass1})) or bets
    assume(bool(arrivals))
    deadline = arrivals[pick % len(arrivals)] + shift_s
    query = replace(built.query, depart_after=None, arrive_by=deadline, window_s=horizon_s)
    now = None if asked is None else deadline + asked
    result = check_arrive_by(engine, models, net.snapshot, query, overlay, now)
    known = any(it.bet is not None and it.bet.p_make is not None for it in result.aggressive)
    event(f"baseline: {bool(result.baseline)}, aggressive: {bool(result.aggressive)}")
    event(f"a bet with a known chance: {known}")
    event(f"empty because: {result.arrive_by_empty}")


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(cases)
def test_the_shortest_ride_never_exceeds_a_journey(c: dict[str, Any]) -> None:
    """Decision D24: ``shortest_ride_s`` is a lower bound on every journey from the origin to
    the destination, on planned and realtime times and with changes of any length (0 s here):
    every point of the exhaustive reference takes at least that long; with modes left out
    (decision D34), every journey on the other modes, and never less than over every mode."""
    built = build(c)
    assume(built is not None)
    assert built is not None
    snap, overlay = built.net.snapshot, built.overlay
    engine = SprinterEngine(snap, create_transfer_models(snap, built.net.stations), None)  # type: ignore[arg-type]
    tt = engine.timetable(overlay)
    complex_idx = {x.id: i for i, x in enumerate(snap.complexes)}
    o, d = complex_idx[built.query.from_], complex_idx[built.query.to]
    modes = built.query.modes
    bound = shortest_ride_s(tt, o, d, modes_left_out(tt, modes))
    assert bound >= shortest_ride_s(tt, o, d)
    points = reference_front(snap, tt.ev, lambda *_: 0, o, d, 0, 10**10, 5, modes=modes)
    event(f"journeys: {bool(points)}, bound finite: {bound != float('inf')}")
    for dep, arr, _ in points:
        assert arr - dep >= bound
    if points and overlay is None:
        assert bound > 0  # every planned ride takes time (realtime delays can make one 0 s)
