"""Choosing the modes of transport (decision D34): a query's ``modes``.

- A search boards only trips of the chosen modes: the official options, the bets, their
  fallbacks and the departures from the origin alike. All modes chosen gives exactly the result
  of a query without a choice.
- Arriving by, the shortest ride that ends the departure window uses only the chosen modes, so a
  slow train is still found when a fast bus is left out; with no ride of a chosen mode between
  the stations the answer is ``unreachable``.
- ``fallback_from``, ``refine`` and ``explain_transfer`` keep to the modes they are given.
"""

from __future__ import annotations

import math
from dataclasses import replace

import pytest

from sprinter_engine.engine import RideCall, SprinterEngine, modes_left_out
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.risk import create_risk_model
from sprinter_engine.search.bounds import shortest_ride_s
from sprinter_engine.serialize import to_json
from sprinter_engine.testing import network
from sprinter_engine.testing.dsl import BuiltNetwork
from sprinter_engine.transfer import create_transfer_models
from sprinter_engine.types import (
    ExpectedTransfer,
    Itinerary,
    Query,
    RideLeg,
    RiskInput,
    SearchResult,
    TransferLeg,
)

from .helpers import ALL_MODES

RUNNING = DEFAULT_PROFILES["running"]
EVERY_MODE = ("bus", "metro", "rail", "tram")
BUS = (None, "bus")


def hub() -> BuiltNetwork:
    """a ─IC 1 07:59─▶ hub 5 08:03     hub 14 08:05 ─IC 2─▶ b 08:40 (tight: 2 min, the bet)
    hub bus 08:10 ─BUS 7─▶ b 08:50 (the fallback when buses are chosen)
    hub 14 08:20 ─IC 3─▶ b 08:55 (the fallback by train)
    a ─IC 4 08:10─▶ hub 5 08:14 (then IC 3: the official option by train)
    a bus 08:00 ─BUS 8─▶ b 08:45 (a direct bus from the origin)"""
    return (
        network(modes=ALL_MODES)
        .station("a", "A", ["1", BUS])
        .station("hub", "Hub", ["5", "5a", "14", BUS], standard_change_s=180)
        .station("b", "B", ["1", BUS])
        .trip("IC 1", [("a", "1", "07:59"), ("hub", "5", "08:03")])
        .trip("IC 2", [("hub", "14", "08:05"), ("b", "1", "08:40")])
        .trip("IC 3", [("hub", "14", "08:20"), ("b", "1", "08:55")])
        .trip("IC 4", [("a", "1", "08:10"), ("hub", "5", "08:14")])
        .trip("BUS 7", [("hub", BUS, "08:10"), ("b", BUS, "08:50")], mode="bus")
        .trip("BUS 8", [("a", BUS, "08:00"), ("b", BUS, "08:45")], mode="bus")
        .build()
    )


NET = hub()


def engine_for(net: BuiltNetwork) -> SprinterEngine:
    snap = net.snapshot
    return SprinterEngine(
        snap, create_transfer_models(snap, net.stations), create_risk_model(snap, None)
    )


ENGINE = engine_for(NET)


def query(modes: tuple[str, ...] | None, **over: object) -> Query:
    q = Query(
        from_="stoparea:a",
        to="stoparea:b",
        depart_after=NET.time("07:55"),
        window_s=3600,
        profile=RUNNING,
        max_transfers=3,
        modes=modes,
    )
    return replace(q, **over)  # type: ignore[arg-type]


def rides(it: Itinerary) -> list[str]:
    return [
        NET.snapshot.trips[leg.trip_idx].gtfs_trip_id for leg in it.legs if isinstance(leg, RideLeg)
    ]


def summary(result: SearchResult) -> tuple[list[list[str]], list[list[str]]]:
    return [rides(it) for it in result.baseline], [rides(it) for it in result.aggressive]


def fallback_arrival(it: Itinerary) -> float | None:
    legs = [leg for leg in it.legs if isinstance(leg, TransferLeg) and leg.tight]
    assert len(legs) == 1 and legs[0].fallback is not None
    return legs[0].fallback.arrival


def test_every_mode_finds_the_buses_for_the_options_and_the_fallback() -> None:
    result = ENGINE.search(query(None))
    assert summary(result) == ([["BUS 8"], ["IC 4", "IC 3"]], [["IC 1", "IC 2"]])
    bet = result.aggressive[0]
    assert bet.saving_s == 300  # against the direct bus (08:45)
    assert fallback_arrival(bet) == NET.time("08:50")  # BUS 7


def test_a_mode_left_out_is_never_boarded() -> None:
    result = ENGINE.search(query(("rail",)))
    assert summary(result) == ([["IC 4", "IC 3"]], [["IC 1", "IC 2"]])
    bet = result.aggressive[0]
    assert bet.saving_s == 900  # against IC 4 and IC 3 (08:55)
    assert fallback_arrival(bet) == NET.time("08:55")  # IC 3, not BUS 7
    assert all(
        leg.mode == "rail"
        for it in (*result.baseline, *result.aggressive)
        for leg in it.legs
        if isinstance(leg, RideLeg)
    )
    plan = ENGINE.plan(query(("rail",)))
    assert all(
        ENGINE.timetable().trip_mode[r.trip] == "rail"
        for j in (*plan.pass1, *plan.pass2)
        for r in j.rides
    )
    # The bus leaving the origin at 08:00 gives no run of its own.
    assert NET.time("08:00") not in plan.departures


def test_only_buses_chosen_gives_the_direct_bus_and_no_bet() -> None:
    result = ENGINE.search(query(("bus",)))
    assert summary(result) == ([["BUS 8"]], [])


def test_every_mode_chosen_equals_no_choice_exactly() -> None:
    for over in ({}, {"earlier_s": 600}, {"depart_after": None, "arrive_by": NET.time("09:00")}):
        plain = ENGINE.search(query(None, **over))
        chosen = ENGINE.search(query(EVERY_MODE, **over))
        assert to_json(chosen) == to_json(plain)
        assert to_json(ENGINE.search(query(("bus", "ferry", "metro", "rail", "tram"), **over))) == (
            to_json(plain)
        )


def test_a_query_names_its_modes_once_each_sorted_and_at_least_one() -> None:
    for bad in ((), ("rail", "bus"), ("bus", "bus")):
        with pytest.raises(ValueError, match="modes"):
            query(bad)
    assert query(("bus", "rail")).modes == ("bus", "rail")
    assert to_json(query(("rail",)))["modes"] == ["rail"]
    assert to_json(query(None))["modes"] is None


def test_modes_left_out_names_the_timetable_mode_indices() -> None:
    tt = ENGINE.timetable()
    assert set(tt.mode_names) == {"rail", "bus"}
    assert modes_left_out(tt, None) == ()
    assert modes_left_out(tt, EVERY_MODE) == ()
    assert [tt.mode_names[i] for i in modes_left_out(tt, ("rail",))] == ["bus"]
    assert [tt.mode_names[i] for i in modes_left_out(tt, ("tram",))] == list(tt.mode_names)


# -- arrive by: the window's shortest ride -----------------------------------------------------


def line() -> BuiltNetwork:
    """x ─BUS 1 08:00─▶ y 08:10 (10 min) and x ─IC 1 06:00─▶ y 07:30 (90 min)."""
    return (
        network(modes=ALL_MODES)
        .station("x", "X", ["1", BUS])
        .station("y", "Y", ["1", BUS])
        .trip("BUS 1", [("x", BUS, "08:00"), ("y", BUS, "08:10")], mode="bus")
        .trip("IC 1", [("x", "1", "06:00"), ("y", "1", "07:30")])
        .build()
    )


def test_arriving_by_the_window_ends_at_the_shortest_ride_of_the_chosen_modes() -> None:
    net = line()
    engine = engine_for(net)
    q = Query(
        from_="stoparea:x",
        to="stoparea:y",
        depart_after=None,
        arrive_by=net.time("08:30"),
        window_s=3600,
        profile=RUNNING,
        max_transfers=2,
    )
    tt = engine.timetable()
    x, y = engine.complex_index["stoparea:x"], engine.complex_index["stoparea:y"]
    assert shortest_ride_s(tt, x, y) == 600
    assert shortest_ride_s(tt, x, y, modes_left_out(tt, ("rail",))) == 5400
    assert shortest_ride_s(tt, x, y, modes_left_out(tt, ("tram",))) == math.inf

    every = engine.search(q)
    assert every.window is not None and every.window.end == net.time("08:20")
    assert [it.departure for it in every.baseline] == [net.time("08:00")]

    # Without buses the window ends 90 min before the deadline, so the train is found: a bound
    # over every mode (10 min) would have searched 07:20–08:20 and found nothing.
    trains = engine.search(replace(q, modes=("rail",)))
    assert trains.window is not None
    assert (trains.window.start, trains.window.end) == (net.time("06:00"), net.time("07:00"))
    assert [it.departure for it in trains.baseline] == [net.time("06:00")]
    assert trains.arrive_by_empty is None

    trams = engine.search(replace(q, modes=("tram",)))
    assert (trams.window, trams.arrive_by_empty) == (None, "unreachable")
    assert (trams.baseline, trams.aggressive) == ((), ())


# -- fallback_from, refine and explain_transfer -------------------------------------------------


def test_fallback_from_boards_only_the_modes_given() -> None:
    snap = NET.snapshot
    missed = snap.trips[NET.trip_idx("IC 2")].id
    platform = snap.platforms[NET.platform_idx("hub", "5")].id

    def fallback(modes: tuple[str, ...] | None) -> Itinerary | None:
        return ENGINE.fallback_from(
            "stoparea:hub", platform, NET.time("08:03"), "stoparea:b", [missed], modes=modes
        )

    every = fallback(None)
    assert every is not None and rides(every) == ["BUS 7"]
    trains = fallback(("rail",))
    assert trains is not None and rides(trains) == ["IC 3"]
    assert fallback(("tram",)) is None


def test_refine_searches_a_missing_fallback_on_the_modes_given() -> None:
    bet = ENGINE.search(query(None)).aggressive[0]
    calls = [
        RideCall(
            leg.trip_idx, leg.from_.planned_idx, leg.to.planned_idx, leg.departure, leg.arrival
        )
        for leg in bet.legs
        if isinstance(leg, RideLeg)
    ]
    found = ENGINE.rides_of(calls)

    def refined(modes: tuple[str, ...] | None) -> Itinerary:
        return ENGINE.refine(
            found,
            [None],
            None,
            profile=RUNNING,
            overlay=None,
            asked_at=NET.time("07:55"),
            reference=NET.time("08:45"),
            modes=modes,
        )

    assert fallback_arrival(refined(None)) == NET.time("08:50")
    assert fallback_arrival(refined(("rail",))) == NET.time("08:55")


def test_explain_transfer_says_a_trip_of_a_mode_left_out_is_not_planned() -> None:
    snap = NET.snapshot
    expected = ExpectedTransfer(
        "stoparea:hub", snap.trips[NET.trip_idx("IC 1")].id, snap.trips[NET.trip_idx("BUS 7")].id
    )
    diagnosis = ENGINE.explain_transfer(query(("rail",)), expected)
    assert (diagnosis.kind, diagnosis.code) == ("no-path", "no-path.mode-not-chosen")
    assert diagnosis.params is not None and diagnosis.params["mode"] == "bus"
    # A change between two trains of the chosen mode is still found.
    by_train = ExpectedTransfer(
        "stoparea:hub", snap.trips[NET.trip_idx("IC 1")].id, snap.trips[NET.trip_idx("IC 2")].id
    )
    assert ENGINE.explain_transfer(query(("rail",)), by_train).kind == "found"


# -- the risk input names the onward stop's timing point (decision D32) -------------------------


def test_a_risk_input_cannot_leave_out_the_onward_timing_point() -> None:
    bet = ENGINE.search(query(None)).aggressive[0]
    leg = next(leg for leg in bet.legs if isinstance(leg, TransferLeg))
    with pytest.raises(TypeError, match="onward_timepoint"):
        RiskInput(  # type: ignore[call-arg]
            slack_s=leg.slack_s,
            needed=leg.needed,
            complex_idx=leg.complex_idx,
            inbound_trip_idx=leg.inbound_trip_idx,
            onward_trip_idx=leg.onward_trip_idx,
            at=NET.time("08:03"),
        )
