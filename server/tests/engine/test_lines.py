"""Property tests over *lines* (several trains per platform sequence): random line networks with
train-specific rules, calibration that changes at the 09:00 peak boundary, realtime overlays and
both whistle settings, inside the query window and after it, also asked as arrive-by queries
(decision D24, against the reference); trains of one line leaving just
after the window with rules where they meet an onward line; and two trains of one line around
09:00 with time-of-day calibration."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from hypothesis import HealthCheck, assume, example, given, settings
from hypothesis import strategies as st

from sprinter_contracts.realtime import RealtimeOverlay
from sprinter_engine.engine import SprinterEngine
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.realtime.overlay import apply_overlay, planned_events
from sprinter_engine.risk import create_risk_model
from sprinter_engine.testing import network
from sprinter_engine.testing.dsl import Stop
from sprinter_engine.testing.reference import pareto_front, reference_front
from sprinter_engine.transfer import create_transfer_models
from sprinter_engine.types import (
    CalibrationState,
    PairCalibrationEntry,
    PersonalCalibration,
    Query,
    TransferContext,
    TransferLeg,
)

from .helpers import check_arrive_by

STATIONS = 5
# NS standard change times per station (decision D28): none (the mode default), the values in
# NS IFF, and 420 s, above the 300 s between modes, so it sets the rule horizon.
STATION_TIMES = st.lists(
    st.sampled_from([None, 120, 240, 300, 420]), min_size=STATIONS, max_size=STATIONS
)
DAY = 86400
PROFILES = ["relaxed", "brisk", "running", "sprint"]

lines_ = st.fixed_dictionaries(
    {
        "stops": st.lists(
            st.fixed_dictionaries(
                {
                    "st": st.integers(0, STATIONS - 1),
                    "pl": st.integers(0, 2),
                    "travel": st.integers(60, 600),
                    "dwell": st.integers(0, 90),
                }
            ),
            min_size=2,
            max_size=4,
        ),
        "first": st.integers(8 * 3600 + 1800, 9 * 3600 + 300),
        "trips": st.lists(
            st.fixed_dictionaries({"gap": st.integers(0, 200), "slow": st.integers(0, 120)}),
            min_size=1,
            max_size=4,
        ),
    }
)
cases = st.fixed_dictionaries(
    {
        "lines": st.lists(lines_, min_size=4, max_size=9),
        "station_times": STATION_TIMES,
        "rules": st.lists(
            st.fixed_dictionaries(
                {
                    "st": st.integers(0, STATIONS - 1),
                    "from": st.integers(0, 2),
                    "to": st.integers(0, 2),
                    "type": st.sampled_from([0, 1, 2, 3]),
                    "min_s": st.integers(0, 400),
                    "from_trip": st.one_of(st.none(), *[st.integers(0, 30)] * 4),
                    "to_trip": st.one_of(st.none(), *[st.integers(0, 30)] * 3),
                }
            ),
            max_size=10,
        ),
        "walks": st.lists(
            st.fixed_dictionaries(
                {
                    "st": st.integers(0, STATIONS - 1),
                    "from": st.integers(0, 2),
                    "to": st.integers(0, 2),
                    "h": st.integers(5, 300),
                }
            ),
            max_size=8,
        ),
        "calibration": st.one_of(
            st.none(),
            *[
                st.fixed_dictionaries(
                    {
                        "alpha": st.integers(50, 150),
                        "pairs": st.lists(
                            st.fixed_dictionaries(
                                {
                                    "st": st.integers(0, STATIONS - 1),
                                    "from": st.integers(0, 2),
                                    "to": st.integers(0, 2),
                                    "peak": st.integers(-60, 300),
                                    "offpeak": st.integers(-60, 60),
                                }
                            ),
                            max_size=12,
                        ),
                    }
                )
            ]
            * 4,
        ),
        "overlay": st.one_of(
            st.none(),
            st.lists(
                st.fixed_dictionaries(
                    {
                        "trip": st.integers(0, 30),
                        "cancelled": st.integers(0, 9).map(lambda v: v == 0),
                        "stops": st.lists(
                            st.fixed_dictionaries(
                                {
                                    "pos": st.integers(0, 3),
                                    "d": st.one_of(st.none(), st.integers(-60, 600)),
                                    "skipped": st.integers(0, 9).map(lambda v: v < 2),
                                    "pl": st.one_of(st.none(), st.integers(0, 2)),
                                }
                            ),
                            max_size=2,
                        ),
                    }
                ),
                max_size=6,
            ),
        ),
        "profile": st.sampled_from(PROFILES),
        "respect": st.booleans(),
        "from": st.integers(0, STATIONS - 1),
        "to": st.integers(0, STATIONS - 1),
        "start": st.integers(8 * 3600, 9 * 3600),
        "window": st.integers(600, 5400),
        "max_transfers": st.sampled_from([1, 2, 3]),
    }
)


def _hms(s: int) -> str:
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def _needed_fns(models: Any, snap: Any, profile: Any) -> tuple[Any, Any]:
    def ctx(frm: int, to: int, i: int, o: int, at: float) -> TransferContext:
        return TransferContext(snap.platforms[frm].complex_idx, frm, to, profile, at, i, o)  # type: ignore[arg-type]

    def official(frm: int, to: int, i: int, o: int, at: float) -> float | None:
        return models.conservative.needed_seconds(ctx(frm, to, i, o, at))  # type: ignore[no-any-return]

    def personal_or_official(frm: int, to: int, i: int, o: int, at: float) -> float | None:
        c = official(frm, to, i, o, at)
        p = models.aggressive.needed_seconds(ctx(frm, to, i, o, at))
        return c if p is None else p if c is None else min(p, c)

    return official, personal_or_official


# IC 1 and IC 2 leave S1 at 08:30 together and reach S0 at 08:40; only IC 2 has a designated
# connection there (to IC 11, 44 s later), so the journey must take IC 2.
LEAVING_TOGETHER: dict[str, Any] = {
    "lines": [
        {
            "stops": [
                {"st": 1, "pl": 0, "travel": 600, "dwell": 0},
                {"st": 0, "pl": 0, "travel": 60, "dwell": 0},
            ],
            "first": 30600,
            "trips": [{"gap": 0, "slow": 0}, {"gap": 0, "slow": 0}],
        },
        {
            "stops": [
                {"st": 0, "pl": 0, "travel": 600, "dwell": 0},
                {"st": 2, "pl": 0, "travel": 60, "dwell": 0},
            ],
            "first": 31244,
            "trips": [{"gap": 0, "slow": 0}],
        },
    ],
    "rules": [
        {"st": 0, "from": 0, "to": 0, "type": 0, "min_s": 0, "from_trip": 1, "to_trip": None}
    ],
    "walks": [],
    "calibration": None,
    "overlay": None,
    "profile": "relaxed",
    "respect": False,
    "from": 0,
    "to": 0,
    "start": 30000,
    "window": 3369,
    "max_transfers": 1,
}


# The same line with IC 2 leaving 30 s after IC 1, both after the 08:00–08:29:59 window; IC 2's
# designated connection to IC 11 is the earliest official journey leaving after the window.
LEAVING_AFTER: dict[str, Any] = {
    **LEAVING_TOGETHER,
    "lines": [
        {
            **LEAVING_TOGETHER["lines"][0],
            "trips": [{"gap": 0, "slow": 0}, {"gap": 30, "slow": 0}],
        },
        {**LEAVING_TOGETHER["lines"][1], "first": 31260},
    ],
    "start": 28800,
    "window": 1799,
}


@settings(max_examples=1500, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(cases)
@example(LEAVING_TOGETHER)
@example(LEAVING_AFTER)
def test_lines_pass_1_is_the_reference_pass_2_covers_its_reference(c: dict[str, Any]) -> None:
    b = network()
    times = c.get("station_times", [None] * STATIONS)
    for s in range(STATIONS):
        b.station(f"s{s}", f"S{s}", ["1", "2", "3"], standard_change_s=times[s])
    labels: list[str] = []
    firsts: list[int] = []
    lasts: list[int] = []
    for li, line in enumerate(c["lines"]):
        seq: list[dict[str, int]] = []
        for s in line["stops"]:
            if not seq or seq[-1]["st"] != s["st"]:
                seq.append(s)
        if len(seq) < 2:
            continue
        firsts.append(seq[0]["st"])
        lasts.append(seq[-1]["st"])
        t0 = line["first"]
        for ti, tr in enumerate(line["trips"]):
            t0 += tr["gap"]
            t = t0
            stops: list[Stop] = []
            for i, s in enumerate(seq):
                arr = t
                dep = t if i == 0 else t + s["dwell"]
                t = dep + s["travel"] + tr["slow"]
                stops.append((f"s{s['st']}", str(s["pl"] + 1), _hms(arr), _hms(dep)))
            label = f"IC {li * 10 + ti + 1}"
            b.trip(label, stops)
            labels.append(label)
    assume(len(labels) >= 2)
    for r in c["rules"]:
        b.rule(
            f"s{r['st']}",
            str(r["from"] + 1),
            str(r["to"] + 1),
            r["type"],
            min_s=r["min_s"] if r["type"] == 2 else None,
            from_trip=None if r["from_trip"] is None else labels[r["from_trip"] % len(labels)],
            to_trip=None if r["to_trip"] is None else labels[r["to_trip"] % len(labels)],
        )
    for w in c["walks"]:
        b.walk(
            f"s{w['st']}", str(w["from"] + 1), str(w["to"] + 1), horizontal_m=w["h"], geometry="osm"
        )
    net = b.build()
    snap = net.snapshot
    origin = firsts[c["from"] % len(firsts)]
    destination = lasts[(c["to"] + 1) % len(lasts)]
    assume(origin != destination)
    calibration = None
    if c["calibration"] is not None:
        cal = c["calibration"]
        pairs: dict[str, PairCalibrationEntry] = {}
        for p in cal["pairs"]:
            key = f"stoparea:s{p['st']}|s{p['st']}-{p['from'] + 1}|s{p['st']}-{p['to'] + 1}|"
            pairs[f"{key}weekday-peak"] = PairCalibrationEntry(p["peak"], 5, 3)
            pairs[f"{key}weekday-offpeak"] = PairCalibrationEntry(p["offpeak"], 5, 3)
        calibration = CalibrationState(
            personal={pid: PersonalCalibration(cal["alpha"] / 100, 5) for pid in PROFILES},
            pairs=pairs,
        )
    overlay = None
    if c["overlay"] is not None:
        updates = []
        for u in c["overlay"]:
            trip = snap.trips[net.trip_idx(labels[u["trip"] % len(labels)])]
            updates.append(
                {
                    "trip_id": trip.id,
                    "cancelled": u["cancelled"],
                    "stops": [
                        {
                            "seq": s["pos"] % trip.event_count + 1,
                            "arrival_delay_s": s["d"],
                            "departure_delay_s": s["d"],
                            "skipped": s["skipped"],
                            "actual_platform_code": None if s["pl"] is None else str(s["pl"] + 1),
                        }
                        for s in u["stops"]
                    ],
                }
            )
        overlay = RealtimeOverlay.model_validate(
            {"format_version": 1, "as_of": 0, "snapshot_id": "dsl", "sources": [], "trips": updates}
        )
    models = create_transfer_models(snap, net.stations, calibration)
    engine = SprinterEngine(snap, models, create_risk_model(snap, None, calibration))
    profile = replace(DEFAULT_PROFILES[c["profile"]], respect_door_close_lead=c["respect"])
    query = Query(
        from_=f"stoparea:s{origin}",
        to=f"stoparea:s{destination}",
        depart_after=net.time(_hms(c["start"])),
        window_s=c["window"],
        profile=profile,
        max_transfers=c["max_transfers"],
    )
    plan = engine.plan(query, overlay)
    trip_index = {t.id: i for i, t in enumerate(snap.trips)}
    ev = planned_events(snap) if overlay is None else apply_overlay(snap, overlay, trip_index)
    window_end = query.depart_after + query.window_s
    official, personal_or_official = _needed_fns(models, snap, profile)
    rides = c["max_transfers"] + 1
    o = next(i for i, x in enumerate(snap.complexes) if x.id == query.from_)
    d = next(i for i, x in enumerate(snap.complexes) if x.id == query.to)
    reference1 = reference_front(snap, ev, official, o, d, query.depart_after, window_end, rides)
    pass1 = pareto_front(
        [(j.dep, j.arr, j.transfers + 1) for j in plan.pass1 if j.dep <= window_end]
    )
    assert pass1 == reference1
    # The journeys leaving after the window (references for time saved): for each number of
    # rides, the earliest official arrival.
    after1 = reference_front(snap, ev, official, o, d, window_end + 1, window_end + DAY, rides)
    for r in range(1, rides + 1):
        best = min(
            (j.arr for j in plan.pass1 if j.dep > window_end and j.transfers + 1 <= r),
            default=None,
        )
        assert best == min((a for _, a, k in after1 if k <= r), default=None)
    reference2 = reference_front(
        snap, ev, personal_or_official, o, d, query.depart_after, window_end, rides
    )
    for dep, arr, r in reference2:
        assert any(
            j.dep <= window_end and j.dep >= dep and j.arr <= arr and j.transfers + 1 <= r
            for j in plan.pass2
        )
    for it in (*plan.result.baseline, *plan.result.aggressive):
        for leg in it.legs:
            if isinstance(leg, TransferLeg):
                assert leg.needed.seconds <= leg.available_s + 1e-9
    # Arrive by (decision D24), with a deadline at an arrival pass 2 finds in the window, where
    # possible of a journey leaving later than every pass-1 journey arriving by then.
    in_window = [j for j in plan.pass2 if j.dep <= window_end]
    later = [j for j in in_window if not any(b.arr <= j.arr and b.dep >= j.dep for b in plan.pass1)]
    arrivals = sorted({int(j.arr) for j in (later or in_window)})
    if arrivals:
        deadline = arrivals[c["start"] % len(arrivals)]
        by = replace(query, depart_after=None, arrive_by=deadline, window_s=c["window"] + 1800)
        check_arrive_by(engine, models, snap, by, overlay)


@settings(max_examples=1500, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    st.fixed_dictionaries(
        {
            "first": st.integers(1, 300),
            "gaps": st.lists(st.integers(0, 200), min_size=1, max_size=3),
            "slow": st.lists(st.integers(0, 60), min_size=4, max_size=4),
            "onward": st.lists(st.integers(-120, 400), min_size=1, max_size=3),
            "rules": st.lists(
                st.fixed_dictionaries(
                    {
                        "type": st.sampled_from([0, 1, 2, 3]),
                        "min_s": st.integers(0, 400),
                        "from_trip": st.integers(0, 3),
                        "to_trip": st.one_of(st.none(), st.integers(0, 2)),
                    }
                ),
                min_size=1,
                max_size=3,
            ),
        }
    )
)
# Two trains 1 s apart; IC 1 may not change at X, IC 2 changes to the late IC 99.
@example(
    {
        "first": 1,
        "gaps": [1],
        "slow": [0, 0, 0, 0],
        "onward": [0],
        "rules": [{"type": 3, "min_s": 0, "from_trip": 0, "to_trip": None}],
    }
)
def test_a_line_leaving_after_the_window_gives_the_earliest_official_reference(
    c: dict[str, Any],
) -> None:
    """Trains of one line O → X leave after the 07:55–08:05 window; at X they meet an onward
    line X → D under trip-specific rules, with a late onward train as the sure option. The
    earliest official arrival leaving after the window (the reference for time saved) is the
    exhaustive reference's."""
    window_end = 8 * 3600 + 5 * 60
    b = network().station("o", "O", ["1"]).station("x", "X", ["1"]).station("d", "D", ["1"])
    deps = [window_end + c["first"]]
    for gap in c["gaps"]:
        deps.append(deps[-1] + gap)
    inbound: list[str] = []
    for i, dep in enumerate(deps):
        inbound.append(f"IC {i + 1}")
        b.trip(inbound[-1], [("o", "1", _hms(dep)), ("x", "1", _hms(dep + 600 + c["slow"][i]))])
    onward: list[str] = []
    for j, offset in enumerate(c["onward"]):
        onward.append(f"IC {50 + j}")
        dep = deps[0] + 600 + offset + j * 30
        b.trip(onward[-1], [("x", "1", _hms(dep)), ("d", "1", _hms(dep + 600))])
    b.trip("IC 99", [("x", "1", _hms(window_end + 3000)), ("d", "1", _hms(window_end + 3600))])
    for r in c["rules"]:
        b.rule(
            "x",
            "1",
            "1",
            r["type"],
            min_s=r["min_s"] if r["type"] == 2 else None,
            from_trip=inbound[r["from_trip"] % len(inbound)],
            to_trip=None if r["to_trip"] is None else onward[r["to_trip"] % len(onward)],
        )
    net = b.build()
    snap = net.snapshot
    models = create_transfer_models(snap, net.stations)
    engine = SprinterEngine(snap, models, create_risk_model(snap))
    profile = DEFAULT_PROFILES["relaxed"]
    query = Query("stoparea:o", "stoparea:d", net.time(_hms(window_end - 600)), 600, profile, 1)
    plan = engine.plan(query)
    official, _ = _needed_fns(models, snap, profile)
    end = query.depart_after + query.window_s
    o = next(i for i, x in enumerate(snap.complexes) if x.id == "stoparea:o")
    d = next(i for i, x in enumerate(snap.complexes) if x.id == "stoparea:d")
    after = reference_front(snap, planned_events(snap), official, o, d, end + 1, end + DAY, 2)
    best = min((j.arr for j in plan.pass1 if j.dep > end), default=None)
    assert best == min((a for _, a, _ in after), default=None)


@settings(max_examples=1500, deadline=None)
@given(
    st.fixed_dictionaries(
        {
            "arrive": st.integers(8 * 3600 + 57 * 60, 9 * 3600 + 60),
            "gap": st.integers(0, 180),
            "onward": st.integers(0, 300),
            "peak": st.integers(0, 300),
            "offpeak": st.integers(-60, 60),
            "walk": st.integers(5, 200),
            "profile": st.sampled_from(PROFILES),
            "respect": st.booleans(),
        }
    )
)
def test_two_trains_of_one_line_around_09_00_with_time_of_day_calibration(
    c: dict[str, Any],
) -> None:
    """An earlier train of the same line must not hide a journey (time-of-day calibration)."""
    a10 = c["arrive"]
    a20 = a10 + c["gap"]
    net = (
        network()
        .station("o", "O", ["1"])
        .station("x", "X", ["1", "2"])
        .station("b", "B", ["1", "2"])
        .station("d", "D", ["1"])
        .trip("IC 1", [("o", "1", _hms(a10 - 1200)), ("x", "2", _hms(a10 - 600))])
        .trip("IC 10", [("x", "1", _hms(a10 - 540)), ("b", "1", _hms(a10))])
        .trip("IC 20", [("x", "1", _hms(a10 - 540 + c["gap"])), ("b", "1", _hms(a20))])
        .trip(
            "IC 30",
            [("b", "2", _hms(a20 + c["onward"])), ("d", "1", _hms(a20 + c["onward"] + 1200))],
        )
        .walk("b", "1", "2", horizontal_m=c["walk"], geometry="osm")
        .walk("x", "2", "1", horizontal_m=30, geometry="osm")
        .build()
    )
    snap = net.snapshot
    calibration = CalibrationState(
        pairs={
            "stoparea:b|b-1|b-2|weekday-peak": PairCalibrationEntry(c["peak"], 5, 10),
            "stoparea:b|b-1|b-2|weekday-offpeak": PairCalibrationEntry(c["offpeak"], 5, 10),
        }
    )
    models = create_transfer_models(snap, net.stations, calibration)
    engine = SprinterEngine(snap, models, create_risk_model(snap))
    profile = replace(DEFAULT_PROFILES[c["profile"]], respect_door_close_lead=c["respect"])
    query = Query("stoparea:o", "stoparea:d", net.time(_hms(a10 - 1500)), 3600, profile, 3)
    plan = engine.plan(query)
    _, personal_or_official = _needed_fns(models, snap, profile)
    window_end = query.depart_after + query.window_s
    reference2 = reference_front(
        snap, planned_events(snap), personal_or_official, 0, 3, query.depart_after, window_end, 4
    )
    for dep, arr, r in reference2:
        assert any(
            j.dep <= window_end and j.dep >= dep and j.arr <= arr and j.transfers + 1 <= r
            for j in plan.pass2
        )
