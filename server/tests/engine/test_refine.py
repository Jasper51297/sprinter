"""Refining an opened itinerary with the trains' positions (decision D30): the same legs, risk
and bet as the search, with the coach-to-door walk."""

from __future__ import annotations

from dataclasses import replace

import pytest

from sprinter_contracts.station import StationArtefact
from sprinter_engine.engine import SprinterEngine, create_engine
from sprinter_engine.risk import create_risk_model
from sprinter_engine.testing import network
from sprinter_engine.testing.dsl import BuiltNetwork
from sprinter_engine.transfer import create_transfer_models
from sprinter_engine.transfer.vehicle import train_doors
from sprinter_engine.types import (
    Composition,
    Fallback,
    Itinerary,
    Query,
    RideLeg,
    TrainAtPlatform,
    TrainUnit,
    TransferLeg,
    TransferVehicles,
)

from .helpers import RUNNING
from .test_engine import PUNCTUAL
from .test_vehicle import LAT, LON, station


def tight_line() -> BuiltNetwork:
    """W → B (platform 1, 08:00), a tight change to B platform 2 (08:02) or the official one
    (08:10), on to E; and W 08:00 → B 08:10 with only a tight change (08:12)."""
    return (
        network()
        .station("w", "W", ["1"], lat=LAT, lon=LON - 0.1)
        .station("b", "B", ["1", "2"], lat=LAT, lon=LON)
        .station("e", "E", ["1"], lat=LAT, lon=LON + 0.1)
        .trip("IC 1001", [("w", "1", "07:50"), ("b", "1", "08:00")])
        .trip("IC 2002", [("b", "2", "08:02"), ("e", "1", "08:12")])
        .trip("IC 2004", [("b", "2", "08:10"), ("e", "1", "08:20")])
        .trip("IC 1003", [("w", "1", "08:00"), ("b", "1", "08:10")])
        .trip("IC 2006", [("b", "2", "08:12"), ("e", "1", "08:22")])
        .build()
    )


def engine_for(net: BuiltNetwork, art: StationArtefact | None = None) -> SprinterEngine:
    snap = net.snapshot
    models = create_transfer_models(snap, {"stoparea:b": art or station()})
    return create_engine(snap, models, create_risk_model(snap, PUNCTUAL))


def train(front: float) -> TrainAtPlatform:
    comp = Composition((TrainUnit(2, 50, "a"), TrainUnit(2, 50, "b")), 100, "LINKS")
    return train_doors(front, 1, comp, "stop-board")


def rides_and_fallbacks(engine: SprinterEngine, it: Itinerary) -> tuple[tuple, list]:  # type: ignore[type-arg]
    rides = engine.rides_of(
        [
            (leg.trip_idx, leg.from_.planned_idx, leg.to.planned_idx)
            for leg in it.legs
            if isinstance(leg, RideLeg)
        ]
    )
    fallbacks: list[Fallback | None] = [
        leg.fallback for leg in it.legs if isinstance(leg, TransferLeg)
    ]
    return rides, fallbacks


def depart_after(net: BuiltNetwork) -> Query:
    return Query("stoparea:w", "stoparea:e", net.time("07:45"), 3600, RUNNING, 3)


def test_refine_without_positions_is_the_search_itinerary() -> None:
    net = tight_line()
    engine = engine_for(net)
    q = depart_after(net)
    it = engine.search(q).aggressive[0]
    assert it.saving_s is not None and it.bet is not None and it.bet.p_make is not None
    rides, fallbacks = rides_and_fallbacks(engine, it)
    again = engine.refine(
        rides,
        [None],
        fallbacks,
        profile=RUNNING,
        overlay=None,
        asked_at=q.depart_after,  # type: ignore[arg-type]
        reference=it.arrival + it.saving_s,
    )
    assert again == it


def test_refine_without_positions_is_the_arrive_by_search_itinerary() -> None:
    net = tight_line()
    engine = engine_for(net)
    deadline = net.time("08:30")
    q = Query("stoparea:w", "stoparea:e", None, 3 * 3600, RUNNING, 3, arrive_by=deadline)
    result = engine.search(q, None, net.time("05:00"))
    it = next(it for it in result.aggressive if it.departure == net.time("08:00"))
    latest = max(result.baseline, key=lambda b: b.departure)
    assert it.saving_s is not None and result.window is not None
    rides, fallbacks = rides_and_fallbacks(engine, it)
    again = engine.refine(
        rides,
        [None],
        fallbacks,
        profile=RUNNING,
        overlay=None,
        asked_at=result.window.start,
        deadline=deadline,
        latest=(it.departure - it.saving_s, latest.arrival),
    )
    assert again == it


def test_refined_deadline_bet_without_the_official_arrival() -> None:
    net = tight_line()
    engine = engine_for(net)
    q = depart_after(net)
    it = engine.search(q).aggressive[0]
    rides, fallbacks = rides_and_fallbacks(engine, it)
    assert fallbacks[0] is not None and fallbacks[0].arrival is not None
    refined = engine.refine(
        rides,
        [None],
        fallbacks,
        profile=RUNNING,
        overlay=None,
        asked_at=q.depart_after,  # type: ignore[arg-type]
        deadline=net.time("08:30"),
        latest=(net.time("07:40"), None),
    )
    assert refined.bet is not None
    assert refined.bet.cost_if_missed_vs_baseline_s is None
    assert refined.bet.late_if_missed_s == fallbacks[0].arrival - net.time("08:30")
    assert refined.saving_s == net.time("07:50") - net.time("07:40")


def test_refine_with_positions() -> None:
    net = tight_line()
    engine = engine_for(net)
    q = depart_after(net)
    it = engine.search(q).aggressive[0]
    rides, fallbacks = rides_and_fallbacks(engine, it)
    reference = it.arrival + (it.saving_s or 0)
    # Far from the paths: the walk along the platforms grows, the chance falls.
    far = TransferVehicles(train(240), train(240))
    refined = engine.refine(
        rides,
        [far],
        fallbacks,
        profile=RUNNING,
        overlay=None,
        asked_at=q.depart_after,  # type: ignore[arg-type]
        reference=reference,
    )
    before = next(leg for leg in it.legs if isinstance(leg, TransferLeg))
    after = next(leg for leg in refined.legs if isinstance(leg, TransferLeg))
    assert after.needed.seconds > before.needed.seconds
    assert after.slack_s == pytest.approx(after.available_s - after.needed.seconds)
    assert after.personal_needed is not None
    assert after.personal_needed.assumptions[0].code == "coach"
    assert after.fallback == before.fallback
    assert before.risk.p_make is not None and after.risk.p_make is not None
    assert after.risk.p_make < before.risk.p_make
    assert refined.bet is not None and refined.bet.p_make == after.risk.p_make
    assert refined.saving_s == it.saving_s
    assert (refined.departure, refined.arrival) == (it.departure, it.arrival)


def test_refine_a_change_that_no_longer_fits() -> None:
    net = tight_line()
    engine = engine_for(net)
    q = depart_after(net)
    it = engine.search(q).aggressive[0]
    rides, fallbacks = rides_and_fallbacks(engine, it)
    # The inbound train stands some 500 m from both paths: minutes more on the platforms.
    hopeless = TransferVehicles(train(600), None)
    refined = engine.refine(
        rides,
        [hopeless],
        fallbacks,
        profile=RUNNING,
        overlay=None,
        asked_at=q.depart_after,  # type: ignore[arg-type]
        reference=it.arrival + (it.saving_s or 0),
    )
    leg = next(leg for leg in refined.legs if isinstance(leg, TransferLeg))
    assert leg.slack_s < 0 and leg.needed is leg.personal_needed
    assert leg.tight
    assert all(d.kind not in ("boards-after-whistle", "official-only") for d in leg.risk.drivers)
    before = next(leg for leg in it.legs if isinstance(leg, TransferLeg))
    assert leg.risk.p_make is not None and before.risk.p_make is not None
    assert leg.risk.p_make < before.risk.p_make
    assert refined.worst_slack_band == 3


def test_a_search_never_builds_a_change_that_does_not_fit() -> None:
    net = tight_line()
    engine = engine_for(net)
    it = engine.search(depart_after(net)).aggressive[0]
    rides, _ = rides_and_fallbacks(engine, it)
    tt = engine.timetable()
    with pytest.raises(RuntimeError):
        engine._transfer_leg(
            tt,
            rides[0],
            rides[1],
            "aggressive",
            RUNNING,
            RUNNING,
            0,
            lambda: None,
            TransferVehicles(train(600), None),
        )


def test_personal_estimates_for_an_official_itinerary() -> None:
    net = tight_line()
    engine = engine_for(net)
    it = engine.search(depart_after(net)).baseline[0]
    rides, _ = rides_and_fallbacks(engine, it)
    plain = engine.personal_estimates(rides, [None], profile=RUNNING, overlay=None)
    leg = next(leg for leg in it.legs if isinstance(leg, TransferLeg))
    assert plain == (leg.personal_needed,)
    near = engine.personal_estimates(
        rides, [TransferVehicles(train(100), None)], profile=RUNNING, overlay=None
    )
    assert near[0] is not None and near[0].assumptions[0].code == "coach"
    with pytest.raises(ValueError, match="one vehicles entry"):
        engine.personal_estimates(rides, [], profile=RUNNING, overlay=None)


def test_rides_and_changes_must_belong_to_the_snapshot() -> None:
    net = tight_line()
    engine = engine_for(net)
    b1, b2 = net.platform_idx("b", "1"), net.platform_idx("b", "2")
    w1, e1 = net.platform_idx("w", "1"), net.platform_idx("e", "1")
    with pytest.raises(ValueError, match="unknown trip"):
        engine.rides_of([(99, w1, b1)])
    with pytest.raises(ValueError, match="does not call"):
        engine.rides_of([(net.trip_idx("IC 1001"), w1, e1)])
    with pytest.raises(ValueError, match="does not call"):
        engine.rides_of([(net.trip_idx("IC 1001"), e1, b1)])
    rides = engine.rides_of([(net.trip_idx("IC 1001"), w1, b1), (net.trip_idx("IC 2002"), b2, e1)])
    stops = engine.change_stops(rides)
    assert [(s.from_platform_idx, s.to_platform_idx) for s in stops] == [(b1, b2)]
    apart = engine.rides_of([rides_tuple for rides_tuple in [(net.trip_idx("IC 2002"), b2, e1)]])
    with pytest.raises(ValueError, match="do not meet"):
        engine.change_stops((rides[0], replace(apart[0], board_event=apart[0].alight_event)))
    with pytest.raises(ValueError, match="one vehicles and one fallback"):
        engine.refine(rides, [], [], profile=RUNNING, overlay=None, asked_at=0)
