"""A snapshot with more days costs a search nothing extra: a port of days.test.ts. The same
network is replicated on several service dates: results for one day are identical whatever the
other days, and the deterministic work counters do not grow with the extra days."""

from __future__ import annotations

import json
from typing import Any

from sprinter_engine.engine import JOURNEY_HORIZON_S, SprinterEngine
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.risk import create_risk_model
from sprinter_engine.serialize import to_json
from sprinter_engine.testing import network
from sprinter_engine.testing.dsl import BuiltNetwork
from sprinter_engine.transfer import create_transfer_models
from sprinter_engine.types import ExpectedTransfer, Query, RideLeg, SearchResult

DATES = ("20261214", "20261215", "20261216", "20261217", "20261218")


def at(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def replicated(days: list[int]) -> BuiltNetwork:
    n = (
        network(DATES[0])
        .station("a", "Alpha", ["1"])
        .station("b", "Bravo", ["1", "2"])
        .station("c", "Charlie", ["1", "2"])
        .station("d", "Delta", ["1"])
        .walk("b", "1", "2", horizontal_m=60, geometry="osm")
        .walk("c", "1", "2", horizontal_m=80, geometry="osm")
    )
    for d in days:
        date = DATES[d]

        def lab(product: str, k: int, d: int = d) -> str:
            return f"{product} x{d} {k}"

        for k in range(36):
            t = 6 * 60 + 30 * k
            n.trip(
                lab("SPR", k),
                [("a", "1", at(t)), ("b", "1", at(t + 12), at(t + 13)), ("c", "1", at(t + 30))],
                service_date=date,
            )
            n.trip(
                lab("IC", k), [("b", "2", at(t + 14)), ("d", "1", at(t + 39))], service_date=date
            )
        for k in range(18):
            t = 6 * 60 + 45 + 60 * k
            n.trip(lab("ST", k), [("c", "2", at(t)), ("d", "1", at(t + 20))], service_date=date)
        n.trip(
            lab("SPR", 99),
            [("a", "1", "23:55"), ("b", "1", "24:07", "24:08"), ("c", "1", "24:25")],
            service_date=date,
        )
        n.trip(lab("IC", 99), [("b", "2", "24:30"), ("d", "1", "24:55")], service_date=date)
        n.rule("b", "1", "2", 0, from_trip=lab("SPR", 4), to_trip=lab("IC", 4))
        n.rule("b", "1", "2", 3, from_trip=lab("SPR", 5), to_trip=lab("IC", 6))
    return n.build()


def engine_for(net: BuiltNetwork) -> SprinterEngine:
    snap = net.snapshot
    return SprinterEngine(snap, create_transfer_models(snap, net.stations), create_risk_model(snap))


def query(net: BuiltNetwork, frm: str, to: str, time: str, day: int) -> Query:
    return Query(
        f"stoparea:{frm}",
        f"stoparea:{to}",
        net.time(time, DATES[day]),
        3600,
        DEFAULT_PROFILES["running"],
        3,
    )


def canonical(net: BuiltNetwork, result: SearchResult) -> str:
    """The result with trip indices replaced by trip ids (indices differ between snapshots)."""
    keys = {"tripIdx", "inboundTripIdx", "onwardTripIdx"}

    def walk(v: Any, key: str = "") -> Any:
        if isinstance(v, dict):
            return {k: walk(x, k) for k, x in v.items()}
        if isinstance(v, list):
            return [walk(x) for x in v]
        if key in keys and isinstance(v, int):
            return net.snapshot.trips[v].id
        return v

    return json.dumps(walk(to_json({"baseline": result.baseline, "aggressive": result.aggressive})))


def run(
    days: list[int], frm: str, to: str, time: str, day: int
) -> tuple[BuiltNetwork, SearchResult, str]:
    net = replicated(days)
    result = engine_for(net).search(query(net, frm, to, time, day))
    return net, result, canonical(net, result)


def test_same_monday_results_and_work_with_2_3_or_5_days() -> None:
    _, _, one = run([0], "a", "d", "08:00", 0)
    _, two_r, two = run([0, 1], "a", "d", "08:00", 0)
    _, three_r, three = run([0, 1, 2], "a", "d", "08:00", 0)
    _, five_r, five = run([0, 1, 2, 3, 4], "a", "d", "08:00", 0)
    assert len(five_r.baseline) > 1 and five_r.aggressive
    assert two == one and three == one and five == one
    assert five_r.diagnostics.boardings > 0
    assert three_r.diagnostics == two_r.diagnostics
    assert five_r.diagnostics == two_r.diagnostics


def test_a_query_on_the_last_day_is_answered_like_a_snapshot_of_that_day_alone() -> None:
    _, alone_r, alone = run([4], "a", "d", "08:00", 4)
    _, last_r, last = run([0, 1, 2, 3, 4], "a", "d", "08:00", 4)
    assert len(last_r.baseline) > 1
    assert last == alone
    assert last_r.diagnostics == alone_r.diagnostics


def test_uses_a_train_of_the_previous_service_date_just_after_midnight() -> None:
    net2, two_r, two = run([0, 1], "b", "c", "00:00", 1)
    _, five_r, five = run([0, 1, 2, 3, 4], "b", "c", "00:00", 1)
    first = two_r.baseline[0]
    ride = first.legs[0]
    assert isinstance(ride, RideLeg) and ride.trip_id == "SPR x0 99@20261214"
    assert first.departure == net2.time("24:08", DATES[0])
    assert five == two
    assert five_r.diagnostics == two_r.diagnostics


def _horizon_net(onward_date: str, onward: str) -> BuiltNetwork:
    hh, mm = int(onward[:2]), int(onward[3:])
    return (
        network(DATES[0])
        .station("p", "Papa", ["1"])
        .station("q", "Quebec", ["1"])
        .station("r", "Romeo", ["1"])
        .trip("SPR 1", [("p", "1", "11:30"), ("q", "1", "11:50")])
        .trip(
            "SPR 2",
            [("q", "1", onward), ("r", "1", at(hh * 60 + mm + 30))],
            service_date=onward_date,
        )
        .build()
    )


def _plan(n: BuiltNetwork) -> SearchResult:
    return engine_for(n).search(
        Query("stoparea:p", "stoparea:r", n.time("11:00"), 3600, DEFAULT_PROFILES["running"], 2)
    )


def test_the_journey_horizon_is_24_hours_after_the_window() -> None:
    assert JOURNEY_HORIZON_S == 24 * 3600
    assert [i.transfers for i in _plan(_horizon_net(DATES[1], "11:59")).baseline] == [1]
    assert _plan(_horizon_net(DATES[1], "12:01")).baseline == ()
    assert _plan(_horizon_net(DATES[2], "09:00")).baseline == ()


def test_stops_at_the_horizon_also_for_later_trains_with_a_designated_connection() -> None:
    tue = DATES[1]
    n = (
        network(DATES[0])
        .station("p", "Papa", ["1"])
        .station("o", "Oscar", ["1"])
        .station("q", "Quebec", ["1"])
        .station("s", "Sierra", ["1", "2"])
        .station("r", "Romeo", ["1"])
        .trip("SPR 1", [("p", "1", "11:30"), ("q", "1", "11:50")])
        .trip(
            "IC 1",
            [
                ("o", "1", "11:51"),
                ("q", "1", "11:56", "11:57"),
                ("s", "1", "12:10", "12:11"),
                ("r", "1", "12:30"),
            ],
            service_date=tue,
        )
        .trip(
            "IC 2",
            [
                ("o", "1", "11:55"),
                ("q", "1", "12:00", "12:01"),
                ("s", "1", "12:12", "12:13"),
                ("r", "1", "12:32"),
            ],
            service_date=tue,
        )
        .trip("ST 1", [("s", "2", "12:14"), ("r", "1", "12:40")], service_date=tue)
        .rule("s", "1", "2", 0, from_trip="IC 2", to_trip="ST 1")
        .build()
    )
    engine = engine_for(n)
    q = Query("stoparea:p", "stoparea:r", n.time("11:00"), 3600, DEFAULT_PROFILES["running"], 2)
    result = engine.search(q)
    rides = [
        [leg.trip_id.split("@")[0] for leg in it.legs if isinstance(leg, RideLeg)]
        for it in result.baseline
    ]
    assert rides == [["SPR 1", "IC 1"]]
    trips = n.snapshot.trips
    d = engine.explain_transfer(
        q,
        ExpectedTransfer("stoparea:s", trips[n.trip_idx("IC 2")].id, trips[n.trip_idx("ST 1")].id),
    )
    assert d.kind == "outside-window"
