"""Properties the search keeps: fixed transfer terms under calibration, trip-specific official
rules and dominance, FIFO with realtime and boarding restrictions, ticket gates, official-only
changes, the query window, and realtime freshness and platform resolution."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from sprinter_contracts.delay_model import DelayModel
from sprinter_contracts.realtime import RealtimeOverlay
from sprinter_engine.engine import SprinterEngine
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.risk import create_risk_model
from sprinter_engine.testing import network
from sprinter_engine.testing.dsl import BuiltNetwork
from sprinter_engine.transfer import TransferInputError, create_transfer_models
from sprinter_engine.types import (
    CalibrationState,
    ExpectedTransfer,
    Itinerary,
    PairCalibrationEntry,
    PersonalCalibration,
    PlatformState,
    Query,
    SearchResult,
    TransferContext,
    TransferLeg,
)

from .helpers import ALL_MODES, close

SPRINT = DEFAULT_PROFILES["sprint"]
RELAXED = DEFAULT_PROFILES["relaxed"]


def engine_for(
    net: BuiltNetwork, delay: DelayModel | None = None, cal: CalibrationState | None = None
) -> SprinterEngine:
    snap = net.snapshot
    return SprinterEngine(
        snap, create_transfer_models(snap, net.stations, cal), create_risk_model(snap, delay, cal)
    )


def q(net: BuiltNetwork, frm: str, to: str, time: str, **over: Any) -> Query:
    return replace(
        Query(
            f"stoparea:{frm}",
            f"stoparea:{to}",
            net.time(time),
            3600,
            DEFAULT_PROFILES["running"],
            3,
        ),
        **over,
    )


def trip_id(net: BuiltNetwork, label: str) -> str:
    return net.snapshot.trips[net.trip_idx(label)].id


def trains(it: Itinerary) -> list[str | None]:
    return [leg.train_number for leg in it.legs if not isinstance(leg, TransferLeg)]


def transfers(it: Itinerary) -> list[TransferLeg]:
    return [leg for leg in it.legs if isinstance(leg, TransferLeg)]


def stop(seq: int, **over: Any) -> dict[str, Any]:
    return {
        "seq": seq,
        "arrival_delay_s": None,
        "departure_delay_s": None,
        "actual_platform_code": None,
        "skipped": False,
        **over,
    }


def overlay_of(trips: list[dict[str, Any]], as_of: int) -> RealtimeOverlay:
    return RealtimeOverlay.model_validate(
        {"format_version": 1, "as_of": as_of, "snapshot_id": "dsl", "sources": [], "trips": trips}
    )


PUNCTUAL = DelayModel.model_validate(
    {
        "format_version": 1,
        "built_at": 0,
        "source": "test",
        "months": [],
        "bin_edges_s": [0, 60, 120, 7200],
        "entries": [{"level": "global", "n": 100, "arrival_delay_counts": [90, 10, 0]}],
    }
)

# -- calibration and profiles never undercut alight + door lead + reserve ----------

# A cross-platform change (1a → 1b) with 15 s available.
CROSS = (
    network()
    .station("o", "O", ["1"])
    .station("s", "S", ["1a", "1b"])
    .station("d", "D", ["1"])
    .trip("SPR 1", [("o", "1", "08:00"), ("s", "1a", "08:10")])
    .trip("SPR 2", [("s", "1b", "08:10:15"), ("d", "1", "08:30")])
    .build()
)
CROSS_QUERY = q(CROSS, "o", "d", "07:55", window_s=600, profile=SPRINT)


def test_a_strongly_negative_calibration_cannot_plan_boarding_after_the_whistle() -> None:
    with_whistle = replace(CROSS_QUERY, profile=replace(SPRINT, respect_door_close_lead=True))
    cal = CalibrationState(
        personal={"sprint": PersonalCalibration(1, 12)},
        pairs={"stoparea:s|s-1a|s-1b|weekday-peak": PairCalibrationEntry(-25, 5, 12)},
    )
    r = engine_for(CROSS, None, cal).search(with_whistle)
    assert (*r.baseline, *r.aggressive) == ()
    d = engine_for(CROSS, None, cal).explain_transfer(
        with_whistle,
        ExpectedTransfer("stoparea:s", trip_id(CROSS, "SPR 1"), trip_id(CROSS, "SPR 2")),
    )
    assert d.kind == "infeasible" and d.needed is not None
    assert close(d.needed.seconds, 5 + 20 + 0, 9)
    assert d.needed.breakdown.door_lead == 20


def test_a_negative_reserve_is_refused_loudly() -> None:
    with pytest.raises(TransferInputError):
        engine_for(CROSS).search(
            replace(CROSS_QUERY, profile=replace(SPRINT, personal_reserve_s=-20))
        )


# -- an earlier arrival does not hide a trip-specific official rule ----------------


def test_keeps_a_designated_connection_on_a_later_arriving_train() -> None:
    net = (
        network()
        .station("a", "A", ["1"])
        .station("b", "B", ["1", "2"])
        .station("c", "C", ["1"])
        .trip("SPR 4001", [("a", "1", "08:00"), ("b", "1", "08:22")])
        .trip("IC 3001", [("a", "1", "08:02"), ("b", "1", "08:20")])
        .trip("IC 2001", [("b", "2", "08:22:30"), ("c", "1", "08:40")])
        .rule("b", "1", "2", 0, from_trip="SPR 4001", to_trip="IC 2001")
        .build()
    )
    for profile in (RELAXED, SPRINT):
        query = q(net, "a", "c", "07:55", profile=profile, max_transfers=2)
        engine = engine_for(net)
        assert [trains(b) for b in engine.search(query).baseline] == [["4001", "2001"]]
        expected = ExpectedTransfer("stoparea:b", trip_id(net, "SPR 4001"), trip_id(net, "IC 2001"))
        assert engine.explain_transfer(query, expected).kind == "found"


def test_keeps_pass_2_at_least_as_good_as_pass_1_with_designated_connections() -> None:
    net = (
        network()
        .station("o", "O", ["1"])
        .station("m", "M", ["1", "2"])
        .station("b", "B", ["1", "2"])
        .station("c", "C", ["1"])
        .trip("SPR 1", [("o", "1", "08:00"), ("m", "1", "08:10")])
        .trip("IC 2", [("m", "2", "08:11:40"), ("b", "1", "08:20")])
        .trip("SPR 3", [("m", "2", "08:10:20"), ("b", "1", "08:22")])
        .trip("IC 4", [("b", "2", "08:22:30"), ("c", "1", "08:40")])
        .walk("m", "1", "2", horizontal_m=10, geometry="osm")
        .rule("m", "1", "2", 0, from_trip="SPR 1", to_trip="SPR 3")
        .rule("b", "1", "2", 0, from_trip="SPR 3", to_trip="IC 4")
        .build()
    )
    plan = engine_for(net).plan(
        q(net, "o", "c", "07:55", window_s=600, profile=RELAXED, max_transfers=2)
    )
    assert [(j.dep, j.arr) for j in plan.pass1] == [(net.time("08:00"), net.time("08:40"))]
    assert min(j.arr for j in plan.pass2) <= net.time("08:40")


def _later_train_line(*extra: tuple[str, str, str], rules: list[str]) -> BuiltNetwork:
    b = (
        network()
        .station("o", "O", ["1"])
        .station("p", "P", ["1", "2"])
        .station("s", "S", ["1", "2"])
        .station("d", "D", ["1"])
        .trip("IC 1", [("o", "1", "07:50"), ("p", "1", "08:00")])
    )
    for label, dep, arr in extra:
        b.trip(label, [("p", "2", dep), ("s", "1", arr)])
    b.trip("IC 4", [("s", "2", "08:30"), ("d", "1", "08:50")])
    for r in rules:
        kind, frm = r.split(":")
        b.rule("s", "1", "2", int(kind), from_trip=frm, to_trip="IC 4")  # type: ignore[arg-type]
    return b.build()


def test_boards_a_later_train_of_the_same_line_for_its_designated_connection() -> None:
    net = _later_train_line(
        ("SPR 2", "08:05", "08:28"), ("SPR 3", "08:06", "08:29"), rules=["0:SPR 3"]
    )
    r = engine_for(net).search(q(net, "o", "d", "07:50", window_s=0, profile=RELAXED))
    assert [trains(b) for b in r.baseline] == [["1", "3", "4"]]


def test_tries_every_later_train_whose_designated_connection_could_still_matter() -> None:
    net = _later_train_line(
        ("SPR 2", "08:05", "08:28"),
        ("SPR 3", "08:06", "08:29"),
        ("SPR 5", "08:06:30", "08:29:30"),
        rules=["0:SPR 3", "0:SPR 5"],
    )
    r = engine_for(net).search(q(net, "o", "d", "07:50", window_s=0, profile=RELAXED))
    assert [b.arrival for b in r.baseline] == [net.time("08:50")]


def test_a_train_whose_change_is_forbidden_does_not_hide_a_later_one() -> None:
    net = _later_train_line(
        ("SPR 2", "08:05", "08:25"), ("SPR 3", "08:06", "08:26"), rules=["3:SPR 2"]
    )
    r = engine_for(net).search(q(net, "o", "d", "07:50", window_s=0, profile=RELAXED))
    assert [trains(b) for b in r.baseline] == [["1", "3", "4"]]


@pytest.mark.parametrize(
    ("type_", "from_trip", "min_s", "onward", "expected"),
    [
        # A designated connection from IC 2 makes the 44 s change official; IC 1 needs 180 s.
        (0, "IC 2", None, "08:10:44", ["2", "3"]),
        (0, "IC 1", None, "08:10:44", ["1", "3"]),
        # IC 1 may not change, or needs 400 s; IC 2 makes it in 200 s with the 180 s default.
        (3, "IC 1", None, "08:13:20", ["2", "3"]),
        (2, "IC 1", 400, "08:13:20", ["2", "3"]),
    ],
)
def test_tries_every_train_of_a_line_that_leaves_the_origin_at_the_same_moment(
    type_: Any, from_trip: str, min_s: int | None, onward: str, expected: list[str]
) -> None:
    """IC 1 and IC 2 run at the same times on the same platforms, so they share the range run
    of their departure; a rule naming either one decides which train the journey takes."""
    net = (
        network()
        .station("o", "O", ["1"])
        .station("x", "X", ["1"])
        .station("d", "D", ["1"])
        .trip("IC 1", [("o", "1", "08:00"), ("x", "1", "08:10")])
        .trip("IC 2", [("o", "1", "08:00"), ("x", "1", "08:10")])
        .trip("IC 3", [("x", "1", onward), ("d", "1", "08:20")])
        .rule("x", "1", "1", type_, min_s=min_s, from_trip=from_trip)
        .build()
    )
    query = q(net, "o", "d", "07:55", window_s=600, profile=RELAXED, max_transfers=1)
    assert [trains(b) for b in engine_for(net).search(query).baseline] == [expected]


# -- realtime skipped stops and boarding restrictions keep FIFO --------------------


def test_a_skipped_stop_on_an_earlier_train_does_not_hide_the_next_one() -> None:
    net = (
        network()
        .station("o", "O", ["1"])
        .station("t", "T", ["1", "2"])
        .station("d", "D", ["1"])
        .station("e", "E", ["1"])
        .trip("SPR 10", [("o", "1", "08:00"), ("t", "1", "08:10")])
        .trip("SPR 20", [("t", "2", "08:15"), ("d", "1", "08:25", "08:26"), ("e", "1", "08:35")])
        .trip("SPR 30", [("t", "2", "08:30"), ("d", "1", "08:40", "08:41"), ("e", "1", "08:50")])
        .build()
    )
    overlay = overlay_of(
        [{"trip_id": trip_id(net, "SPR 20"), "cancelled": False, "stops": [stop(2, skipped=True)]}],
        net.time("07:50"),
    )
    query = q(net, "o", "d", "07:55", window_s=600, profile=RELAXED)
    engine = engine_for(net)
    assert [it.arrival for it in engine.search(query).baseline] == [net.time("08:25")]
    assert [(trains(it), it.arrival) for it in engine.search(query, overlay).baseline] == [
        (["10", "30"], net.time("08:40"))
    ]


def test_a_pick_up_only_stop_in_the_plan_does_the_same() -> None:
    """At d, SPR 20 has drop-off type 1: passengers cannot alight there, so the journey to d
    uses the next train, SPR 30."""
    net = (
        network()
        .station("o", "O", ["1"])
        .station("p", "P", ["1", "2"])
        .station("d", "D", ["1"])
        .station("e", "E", ["1"])
        .trip("IC 1", [("o", "1", "07:50"), ("p", "1", "08:00")])
        .trip("SPR 20", [("p", "2", "08:15"), ("d", "1", "08:25", "08:26"), ("e", "1", "08:35")])
        .trip("SPR 30", [("p", "2", "08:30"), ("d", "1", "08:40", "08:41"), ("e", "1", "08:50")])
        .build()
    )
    at = net.snapshot.trips[net.trip_idx("SPR 20")].first_event + 1
    ev = net.snapshot.events
    drop = ev.drop_off.copy()
    drop[at] = 1
    snapshot = replace(net.snapshot, events=replace(ev, drop_off=drop))
    engine = SprinterEngine(snapshot, create_transfer_models(snapshot), create_risk_model(snapshot))
    r = engine.search(q(net, "o", "d", "07:50", window_s=0))
    assert [trains(b) for b in r.baseline] == [["1", "30"]]


# -- ticket gates between train and metro (decision M7) ----------------------------


def test_adds_10_s_for_the_gates_on_a_train_to_metro_transfer() -> None:
    net = (
        network()
        .station("a", "A", ["1"])
        .station("hub", "Hub", ["5", None])
        .station("m", "M", [None], mode="metro")
        .trip("IC 1", [("a", "1", "07:59"), ("hub", "5", "08:03")])
        .trip("MET 2", [("hub", None, "08:06"), ("m", None, "08:20")], mode="metro")
        .build()
    )
    leg = transfers(engine_for(net).search(q(net, "a", "m", "07:59")).aggressive[0])[0]
    assert leg.needed.breakdown.gates == 10
    assert close(leg.needed.seconds, 8 + 220 / 3.2 + 8 / 0.6 + 8 / 0.55 + 10 + 3, 9)


# -- the rule horizon covers the relaxed floor (decision M18) -------------------------------


def test_the_rule_horizon_keeps_a_designated_connection_beyond_the_old_300_s() -> None:
    """Hub with two metro platforms 400 m apart: the floored default is about 373 s. M A 1 and
    M B 1 leave the origin together; A reaches hub/1 at 08:00:00, B at 08:05:30 (330 s later:
    more than 300 s, less than the floor). A designated connection (type 0) lets B's riders take
    M C 1 at 08:06; A's riders, needing the floor, cannot, and wait for M D 1 at 08:10. A rule
    horizon of 300 s would drop B's arrival for A's and lose the 08:20 arrival."""
    m1, m2 = ("1", "metro"), ("2", "metro")
    net = (
        network()
        .station("o", "Origin", [m1], mode="metro")
        .station("x", "X", [m1], mode="metro")
        .station("hub", "Hub", [m1, m2], mode="metro")
        .station("d", "Destination", [m1], mode="metro")
        .trip("M A 1", [("o", m1, "07:50"), ("hub", m1, "08:00:00")], mode="metro")
        .trip(
            "M B 1", [("o", m1, "07:50"), ("x", m1, "07:58"), ("hub", m1, "08:05:30")], mode="metro"
        )
        .trip("M C 1", [("hub", m2, "08:06:00"), ("d", m1, "08:20")], mode="metro")
        .trip("M D 1", [("hub", m2, "08:10:00"), ("d", m1, "08:24")], mode="metro")
        .walk("hub", m1, m2, horizontal_m=400, geometry="osm")
        .rule("hub", m1, m2, 0, from_trip="M B 1", to_trip="M C 1")
        .build()
    )
    snap = net.snapshot
    models = create_transfer_models(snap, net.stations)
    engine = SprinterEngine(snap, models, create_risk_model(snap))
    hub1, hub2 = net.platform_idx("hub", m1), net.platform_idx("hub", m2)
    floored = models.conservative.needed_seconds(  # type: ignore[attr-defined]
        TransferContext(
            snap.platforms[hub1].complex_idx, hub1, hub2, SPRINT, net.time("08:00"),
            net.trip_idx("M A 1"), net.trip_idx("M D 1"),
        )
    )  # fmt: skip
    assert 330 < floored < 600 and close(engine.rule_horizon_s, floored, 9)
    query = q(net, "o", "d", "07:50", window_s=0, profile=RELAXED, max_transfers=2)
    pass1 = engine.plan(query).pass1
    assert [(j.arr, [snap.trips[r.trip].gtfs_trip_id for r in j.rides]) for j in pass1] == [
        (net.time("08:20"), ["M B 1", "M C 1"])
    ]
    old = SprinterEngine(snap, models, create_risk_model(snap))
    old.rule_horizon_s = 300  # the horizon without the floor loses it
    assert [j.arr for j in old.plan(query).pass1] == [net.time("08:24")]


# -- trams: ticket gates, the street heuristic and unknown risk (decisions M16, D31) --------

TRAMS = (
    network(modes=ALL_MODES)
    .station("a", "A", ["1"])
    .station("hub", "Hub", ["5", (None, "tram")])
    .station("t", "T", [(None, "tram"), ("B", "tram")])
    .station("u", "U", [(None, "tram")])
    .trip("IC 1", [("a", "1", "07:59"), ("hub", "5", "08:03")])
    .trip("IC 2", [("a", "1", "08:59"), ("hub", "5", "09:03")])
    .trip("TRAM 2", [("hub", None, "08:06"), ("t", None, "08:20")], mode="tram")
    .trip("TRAM 3", [("hub", None, "09:30"), ("t", None, "09:44")], mode="tram")
    .trip("TRAM 4", [("t", None, "08:30"), ("hub", None, "08:44")], mode="tram")
    .trip("IC 5", [("hub", "5", "08:47"), ("a", "1", "09:00")])
    .trip("IC 6", [("hub", "5", "09:47"), ("a", "1", "10:00")])
    .trip("TRAM 7", [("t", ("B", "tram"), "08:21"), ("u", None, "08:30")], mode="tram")
    .trip("TRAM 8", [("t", ("B", "tram"), "08:52"), ("u", None, "09:00")], mode="tram")
    .walk("hub", "5", (None, "tram"), horizontal_m=150, geometry="osm")
    .walk("hub", (None, "tram"), "5", horizontal_m=150, geometry="osm")
    .build()
)


def test_adds_the_gates_between_train_and_tram_and_keeps_rail_inbound_risk() -> None:
    r = engine_for(TRAMS, PUNCTUAL).search(q(TRAMS, "a", "t", "07:59", window_s=0))
    assert [len(transfers(b)) for b in r.baseline] == [1]
    leg = transfers(r.aggressive[0])[0]
    assert leg.tight and leg.needed.breakdown.gates == 10
    assert leg.needed.breakdown.door_lead == 0
    assert close(leg.needed.seconds, 8 + (20 + 150) / 3.2 + 10 + 3, 9)
    # The inbound train is rail: its delay history gives the chance.
    assert leg.risk.p_make is not None


def test_a_change_from_a_tram_has_unknown_risk_with_the_tram_driver() -> None:
    r = engine_for(TRAMS, PUNCTUAL).search(q(TRAMS, "t", "a", "08:30", window_s=0))
    assert r.baseline and r.aggressive
    leg = transfers(r.aggressive[0])[0]
    assert leg.tight and leg.needed.breakdown.gates == 10
    assert (leg.risk.p_make, leg.risk.band) == (None, "unknown")
    assert leg.risk.drivers[0].code == "no-delay-history.tram"


def test_a_change_between_tram_stops_walks_at_street_level_without_gates() -> None:
    r = engine_for(TRAMS, PUNCTUAL).search(q(TRAMS, "hub", "u", "08:06", window_s=0))
    leg = transfers(r.aggressive[0])[0]
    assert leg.needed.breakdown.gates == 0
    assert leg.needed.geometry == "heuristic"
    assert (leg.needed.path.horizontal_m, leg.needed.path.stairs_up_rise_m) == (30, 0)
    assert leg.needed.path.stairs_down_rise_m == 0
    assert close(leg.needed.seconds, 8 + (20 + 30) / 3.2 + 3, 9)
    assert (leg.risk.p_make, leg.risk.drivers[0].code) == (None, "no-delay-history.tram")


# -- a change only the official rules allow has unknown risk -----------------------

TWO_HUBS = (
    network()
    .station("a", "A", ["1"])
    .station("h1", "H1", ["5", "14"])
    .station("h2", "H2", ["1", "2"])
    .station("b", "B", ["1"])
    .trip("IC 1", [("a", "1", "07:59"), ("h1", "5", "08:03")])
    .trip("IC 2", [("h1", "14", "08:05"), ("h2", "1", "08:20")])
    .trip("IC 3", [("h2", "2", "08:21"), ("b", "1", "08:40")])
    .trip("IC 7", [("a", "1", "08:10"), ("h1", "5", "08:14")])
    .trip("IC 5", [("h1", "14", "08:20"), ("h2", "1", "08:35")])
    .trip("IC 6", [("h2", "2", "08:40"), ("b", "1", "09:00")])
    .walk(
        "h1", "5", "14", horizontal_m=150, stairs_down_rise_m=6, stairs_up_rise_m=6, geometry="osm"
    )
    .walk(
        "h2", "1", "2", horizontal_m=150, stairs_down_rise_m=6, stairs_up_rise_m=6, geometry="osm"
    )
    .rule("h2", "1", "2", 0, from_trip="IC 2", to_trip="IC 3")
    .build()
)


def test_marks_the_official_only_change_unknown_and_makes_the_bet_unknown() -> None:
    r = engine_for(TWO_HUBS, PUNCTUAL).search(q(TWO_HUBS, "a", "b", "07:59"))
    it = next(x for x in r.aggressive if trains(x) == ["1", "2", "3"])
    tight, official = transfers(it)
    assert tight.tight and tight.risk.p_make is not None
    assert not official.tight
    assert (official.risk.p_make, official.risk.band) == (None, "unknown")
    assert official.risk.drivers[0].kind == "official-only"
    assert official.fallback is not None
    assert it.bet is not None and (it.bet.p_make, it.bet.expected_saving_s) == (None, None)


def test_flags_a_baseline_change_that_only_the_official_rules_allow_for_this_profile() -> None:
    hub = (
        network()
        .station("a", "A", ["1"])
        .station("hub", "Hub", ["5", "14"])
        .station("b", "B", ["1"])
        .trip("IC 1", [("a", "1", "07:59"), ("hub", "5", "08:03")])
        .trip("IC 2", [("hub", "14", "08:05"), ("b", "1", "08:40")])
        .rule("hub", "5", "14", 0, from_trip="IC 1", to_trip="IC 2")
        .build()
    )
    r = engine_for(hub, PUNCTUAL).search(q(hub, "a", "b", "07:59", profile=RELAXED))
    leg = transfers(r.baseline[0])[0]
    assert (leg.tight, leg.conservative_needed_s) == (False, 0)
    assert (leg.risk.p_make, leg.risk.band) == (None, "unknown")
    assert leg.risk.drivers[0].kind == "official-only"
    assert (
        "allowed by an NS-designated connection, but your profile needs 225 s for the 120 s "
        "available" in leg.risk.drivers[0].detail
    )
    assert (leg.risk.drivers[0].code, leg.risk.drivers[0].params) == (
        "official-only.designated",
        {"personalS": 225, "availableS": 120},
    )


# -- a journey leaving inside the window is never lost to one leaving after it -----


def test_keeps_a_journey_inside_the_window_although_a_later_one_arrives_as_early() -> None:
    net = (
        network()
        .station("o", "O", ["1"])
        .station("d", "D", ["1", "2"])
        .trip("IC 2", [("o", "1", "09:10"), ("d", "2", "10:00")])
        .trip("SPR 1", [("o", "1", "08:50"), ("d", "1", "10:00")])
        .build()
    )
    r = engine_for(net).search(q(net, "o", "d", "08:00", profile=RELAXED))
    assert [(trains(it), it.departure, it.arrival) for it in r.baseline] == [
        (["1"], net.time("08:50"), net.time("10:00"))
    ]


# -- the run after the window finds the official reference for time saved ---------


@pytest.mark.parametrize(
    ("ic2", "ic3", "spr9", "rule", "expected"),
    [
        # IC 2 → IC 3 is a designated connection: leaving after the window, the official
        # reference arrives with the bet SPR 9 → IC 3 at 08:30, so the bet is not shown.
        (("08:06:30", "08:16:30"), "08:17", "08:15", (0, "IC 2", "IC 3"), []),
        # IC 1 → IC 3 is forbidden; IC 2 makes it with the 180 s default (08:30 again).
        (("08:07", "08:17"), "08:20:30", "08:18:30", (3, "IC 1", "IC 3"), []),
        # IC 2 → IC 4 is a designated connection: the reference arrives 08:40, so the bet
        # SPR 9 → IC 3 saves 10 minutes and SPR 9 → IC 4 saves nothing.
        (("08:06:30", "08:16:30"), "08:17", "08:15", (0, "IC 2", "IC 4"), [(["9", "3"], 600)]),
    ],
)
def test_the_reference_after_the_window_takes_a_later_train_a_rule_makes_better(
    ic2: tuple[str, str],
    ic3: str,
    spr9: str,
    rule: tuple[Any, str, str],
    expected: list[tuple[list[str], int]],
) -> None:
    """IC 1 and IC 2 (one line) leave O after the 07:55–08:05 window, 30 or 60 s apart. Only a
    rule makes IC 2 the better train; the run after the window must find it."""
    type_, from_trip, to_trip = rule
    net = (
        network()
        .station("o", "O", ["1", "2"])
        .station("x", "X", ["1", "2"])
        .station("d", "D", ["1"])
        .trip("SPR 9", [("o", "2", "08:00"), ("x", "2", spr9)])
        .trip("IC 1", [("o", "1", "08:06"), ("x", "1", "08:16")])
        .trip("IC 2", [("o", "1", ic2[0]), ("x", "1", ic2[1])])
        .trip("IC 3", [("x", "1", ic3), ("d", "1", "08:30")])
        .trip("IC 4", [("x", "1", "08:16:50"), ("d", "1", "08:40")])
        .trip("IC 5", [("x", "1", "08:35"), ("d", "1", "08:50")])
        .walk("x", "2", "1", horizontal_m=10, geometry="osm")
        .rule("x", "1", "1", type_, from_trip=from_trip, to_trip=to_trip)
        .build()
    )
    r = engine_for(net).search(q(net, "o", "d", "07:55", window_s=600, max_transfers=1))
    assert [trains(it) for it in r.baseline] == [["9", "5"]]
    assert [(trains(it), it.saving_s) for it in r.aggressive] == expected


# -- realtime is "known" only when it covers the arrival and is fresh --------------

HUB = (
    network()
    .station("a", "A", ["1"])
    .station("hub", "Hub", ["5", "5a", "14"])
    .station("b", "B", ["1"])
    .trip("IC 1", [("a", "1", "07:59"), ("hub", "5", "08:03"), ("b", "1", "08:50")])
    .trip("IC 2", [("hub", "14", "08:05"), ("b", "1", "08:40")])
    .walk(
        "hub", "5", "14", horizontal_m=150, stairs_down_rise_m=6, stairs_up_rise_m=6, geometry="osm"
    )
    .build()
)
HUB_QUERY = q(HUB, "a", "b", "07:59", window_s=0)


def _tight_leg(overlay: RealtimeOverlay | None = None) -> TransferLeg:
    return transfers(engine_for(HUB, PUNCTUAL).search(HUB_QUERY, overlay).aggressive[0])[0]


def test_uses_history_when_the_update_only_covers_later_stops() -> None:
    later = overlay_of(
        [
            {
                "trip_id": trip_id(HUB, "IC 1"),
                "cancelled": False,
                "stops": [stop(3, arrival_delay_s=0)],
            }
        ],
        HUB.time("07:59"),
    )
    a, b = _tight_leg(later).risk.p_make, _tight_leg().risk.p_make
    assert a is not None and b is not None and close(a, b, 12)


def test_uses_the_realtime_delay_when_covered_and_history_when_stale() -> None:
    def covering(as_of: int) -> RealtimeOverlay:
        return overlay_of(
            [
                {
                    "trip_id": trip_id(HUB, "IC 1"),
                    "cancelled": False,
                    "stops": [stop(1, departure_delay_s=0)],
                }
            ],
            as_of,
        )

    history = _tight_leg().risk.p_make
    assert history is not None
    fresh = _tight_leg(covering(HUB.time("07:59") - 30)).risk
    assert fresh.drivers[0].kind == "model-uncertainty"
    assert fresh.p_make is not None and abs(fresh.p_make - history) > 1e-6
    stale = _tight_leg(covering(HUB.time("07:59") - 61)).risk
    assert close(stale.p_make, history, 12)
    assert "realtime-stale" in [d.kind for d in stale.drivers]


def test_measures_the_realtime_age_against_depart_after_or_a_later_clock() -> None:
    """Decision M9 with M17: the earlier departures ``earlier_s`` adds do not make data fresher
    (the same bet has the same chance whatever ``earlier_s``), and once the asked time has
    passed the age counts from the caller's clock (``SearchResult.asked_at``)."""

    def data(as_of: int) -> RealtimeOverlay:
        return overlay_of(
            [
                {
                    "trip_id": trip_id(HUB, "IC 1"),
                    "cancelled": False,
                    "stops": [stop(1, departure_delay_s=0)],
                }
            ],
            as_of,
        )

    def kinds(result: SearchResult) -> list[str]:
        return [d.kind for d in transfers(result.aggressive[0])[0].risk.drivers]

    engine = engine_for(HUB, PUNCTUAL)
    asked = q(HUB, "a", "b", "07:59", window_s=0)
    # Searched at 07:29 with data from 07:28:30, for 07:59: the data is half an hour old then.
    now, old = HUB.time("07:29"), data(HUB.time("07:29") - 30)
    plain = engine.search(asked, old, now)
    earlier = engine.search(replace(asked, earlier_s=1800), old, now)
    assert earlier.window is not None and earlier.window.start == now
    assert plain.asked_at == earlier.asked_at == HUB.time("07:59")
    assert transfers(plain.aggressive[0])[0].risk == transfers(earlier.aggressive[0])[0].risk
    assert "realtime-stale" in kinds(earlier)
    # Asked for 07:59 at 07:59:20 with data from 07:58:30: fresh; at 08:01: stale.
    recent = data(HUB.time("07:59") - 30)
    fresh = engine.search(asked, recent, HUB.time("07:59") + 20)
    assert fresh.asked_at == HUB.time("07:59") + 20
    assert "realtime-stale" not in kinds(fresh)
    late = engine.search(asked, recent, HUB.time("08:01"))
    assert late.asked_at == HUB.time("08:01")
    assert "realtime-stale" in kinds(late)


def test_keeps_platform_not_confirmed_when_the_code_cannot_be_resolved() -> None:
    unknown = overlay_of(
        [
            {
                "trip_id": trip_id(HUB, "IC 1"),
                "cancelled": False,
                "stops": [stop(2, arrival_delay_s=0)],
            },
            {
                "trip_id": trip_id(HUB, "IC 2"),
                "cancelled": False,
                "stops": [stop(1, actual_platform_code="99")],
            },
        ],
        HUB.time("07:59"),
    )
    leg = _tight_leg(unknown)
    assert leg.to.confirmed is False
    assert "platform-not-confirmed" in [d.kind for d in leg.risk.drivers]


def test_never_silently_picks_one_of_two_platforms_with_the_same_code() -> None:
    twins = (
        network()
        .station("a", "A", ["1"])
        .station("hub", "Hub", ["5", "14", "7"])
        .station("b", "B", ["1"])
        .trip("IC 1", [("a", "1", "07:59"), ("hub", "5", "08:03")])
        .trip("IC 2", [("hub", "14", "08:05"), ("b", "1", "08:40")])
        .build()
    )
    platforms = twins.snapshot.platforms
    snapshot = replace(
        twins.snapshot, platforms=(*platforms, replace(platforms[3], id="hub-7-bis"))
    )
    engine = SprinterEngine(snapshot, create_transfer_models(snapshot), create_risk_model(snapshot))
    overlay = overlay_of(
        [
            {
                "trip_id": trip_id(twins, "IC 2"),
                "cancelled": False,
                "stops": [stop(1, actual_platform_code="7")],
            },
            {
                "trip_id": trip_id(twins, "IC 1"),
                "cancelled": False,
                "stops": [stop(2, actual_platform_code="5")],
            },
        ],
        twins.time("07:59"),
    )
    leg = transfers(engine.search(q(twins, "a", "b", "07:59"), overlay).aggressive[0])[0]
    assert leg.to == PlatformState(twins.platform_idx("hub", "14"), None, False)
    assert leg.from_ == PlatformState(
        twins.platform_idx("hub", "5"), twins.platform_idx("hub", "5"), True
    )
