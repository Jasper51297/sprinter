"""Refining an opened itinerary with the trains' positions (decision D30): the same legs, risk
and bet as the search, with the coach-to-door walk."""

from __future__ import annotations

import math
from dataclasses import replace
from typing import Any

import pytest

from sprinter_contracts.realtime import RealtimeOverlay
from sprinter_contracts.station import StationArtefact
from sprinter_engine.engine import RideCall, SprinterEngine, create_engine, leg_band
from sprinter_engine.risk import create_risk_model
from sprinter_engine.testing import network
from sprinter_engine.testing.dsl import BuiltNetwork
from sprinter_engine.transfer import create_transfer_models
from sprinter_engine.transfer.vehicle import train_doors
from sprinter_engine.types import (
    CalibrationState,
    Composition,
    Fallback,
    Itinerary,
    PairCalibrationEntry,
    PersonalCalibration,
    Query,
    RideLeg,
    TrainAtPlatform,
    TrainUnit,
    TransferLeg,
    TransferVehicles,
)

from .helpers import RUNNING, RUNNING_WITH_WHISTLE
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


def ns_train(front: float, agreeing: int = 5) -> TrainAtPlatform:
    """The same train placed by NS's items, ``agreeing`` of them matching the map."""
    comp = Composition((TrainUnit(2, 50, "a"), TrainUnit(2, 50, "b")), 100, "LINKS")
    return train_doors(front, 1, comp, "ns", agreeing)


def calls(it: Itinerary) -> list[RideCall]:
    return [
        RideCall(
            leg.trip_idx, leg.from_.planned_idx, leg.to.planned_idx, leg.departure, leg.arrival
        )
        for leg in it.legs
        if isinstance(leg, RideLeg)
    ]


def rides_and_fallbacks(engine: SprinterEngine, it: Itinerary) -> tuple[tuple, list]:  # type: ignore[type-arg]
    rides = engine.rides_of(calls(it))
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
    # Far from the paths: the walk along the platforms grows, the chance falls (positions NS
    # published with enough items agreeing give a known chance).
    far = TransferVehicles(ns_train(240), ns_train(240))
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
    hopeless = TransferVehicles(ns_train(600), None)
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
    codes = [d.code for d in leg.risk.drivers]
    # Your estimate is short of the time available, and you would board after the whistle,
    # at the departure at the latest.
    assert codes[:2] == ["estimate-short", "boards-after-whistle"]
    assert dict(leg.risk.drivers[0].params) == {"shortS": math.ceil(-leg.slack_s)}
    assert dict(leg.risk.drivers[1].params) == {"intoS": 20, "leadS": 20}
    assert "official-only" not in codes
    before = next(leg for leg in it.legs if isinstance(leg, TransferLeg))
    assert leg.risk.p_make is not None and before.risk.p_make is not None
    assert leg.risk.p_make < before.risk.p_make
    assert refined.worst_slack_band == 4 and leg_band(leg.slack_s) == 4


def test_a_profile_respecting_the_whistle() -> None:
    net = tight_line()
    engine = engine_for(net)
    q = replace(depart_after(net), profile=RUNNING_WITH_WHISTLE)
    it = engine.search(q).aggressive[0]
    rides, fallbacks = rides_and_fallbacks(engine, it)

    def refine(v: TransferVehicles | None) -> Itinerary:
        return engine.refine(
            rides,
            [v],
            fallbacks,
            profile=RUNNING_WITH_WHISTLE,
            overlay=None,
            asked_at=q.depart_after,  # type: ignore[arg-type]
            reference=it.arrival + (it.saving_s or 0),
        )

    assert refine(None) == it
    leg = next(leg for leg in it.legs if isinstance(leg, TransferLeg))
    assert all(d.code != "boards-after-whistle" for d in leg.risk.drivers)
    # Its estimate holds the lead: negative slack means boarding after the whistle.
    far = next(
        leg
        for leg in refine(TransferVehicles(train(400), None)).legs
        if isinstance(leg, TransferLeg)
    )
    assert -20 < far.slack_s < 0
    whistle = next(d for d in far.risk.drivers if d.code == "boards-after-whistle")
    assert dict(whistle.params) == {"intoS": math.ceil(-far.slack_s), "leadS": 20}


def test_refine_with_calibration_is_the_search_itinerary() -> None:
    net = tight_line()
    snap = net.snapshot
    state = CalibrationState(
        personal={"running": PersonalCalibration(1.2, 8)},
        pairs={"stoparea:b|b-1|b-2|weekday-peak": PairCalibrationEntry(5, 6, 4)},
    )
    stations = {"stoparea:b": station()}
    models = create_transfer_models(snap, stations, state)
    engine = create_engine(snap, models, create_risk_model(snap, PUNCTUAL, state))
    q = depart_after(net)
    it = engine.search(q).aggressive[0]
    rides, fallbacks = rides_and_fallbacks(engine, it)
    kwargs: dict[str, Any] = {
        "profile": RUNNING,
        "overlay": None,
        "asked_at": q.depart_after,
        "reference": it.arrival + (it.saving_s or 0),
    }
    assert engine.refine(rides, [None], fallbacks, **kwargs) == it
    near = engine.refine(rides, [TransferVehicles(train(120), None)], fallbacks, **kwargs)
    leg = next(leg for leg in near.legs if isinstance(leg, TransferLeg))
    assert leg.needed.learned is not None
    codes = [a.code for a in leg.needed.assumptions]
    assert "coach" in codes and "learned.speed-and-pair" in codes


def overlay_of(trips: list[dict[str, Any]], as_of: int) -> RealtimeOverlay:
    return RealtimeOverlay.model_validate(
        {"format_version": 1, "as_of": as_of, "snapshot_id": "dsl", "sources": [], "trips": trips}
    )


def test_refine_with_realtime_data() -> None:
    net = tight_line()
    engine = engine_for(net)
    q = depart_after(net)
    # IC 1001 runs 20 s late: the change has 100 s instead of 120.
    late = overlay_of(
        [{"trip_id": "IC 1001@20261211", "stops": [{"seq": 2, "arrival_delay_s": 20}]}],
        q.depart_after - 10,  # type: ignore[operator]
    )
    it = next(it for it in engine.search(q, late).aggressive if it.departure == net.time("07:50"))
    leg = next(leg for leg in it.legs if isinstance(leg, TransferLeg))
    assert leg.available_s == 100
    rides, fallbacks = rides_and_fallbacks(engine, it)
    again = engine.refine(
        rides,
        [None],
        fallbacks,
        profile=RUNNING,
        overlay=late,
        asked_at=q.depart_after,  # type: ignore[arg-type]
        reference=it.arrival + (it.saving_s or 0),
    )
    assert again == it
    assert engine.unusable_rides(rides, late) == (False, False)


@pytest.mark.parametrize(
    "update",
    [
        {"trip_id": "IC 2002@20261211", "cancelled": True},
        {"trip_id": "IC 2002@20261211", "stops": [{"seq": 1, "skipped": True}]},
        {"trip_id": "IC 1001@20261211", "stops": [{"seq": 2, "skipped": True}]},
    ],
)
def test_refine_refuses_rides_realtime_data_cancels(update: dict[str, Any]) -> None:
    net = tight_line()
    engine = engine_for(net)
    q = depart_after(net)
    it = engine.search(q).aggressive[0]
    rides, fallbacks = rides_and_fallbacks(engine, it)
    cancelled = overlay_of([update], q.depart_after)  # type: ignore[arg-type]
    assert any(engine.unusable_rides(rides, cancelled))
    with pytest.raises(ValueError, match="cannot be taken"):
        engine.refine(
            rides,
            [None],
            fallbacks,
            profile=RUNNING,
            overlay=cancelled,
            asked_at=q.depart_after,  # type: ignore[arg-type]
        )


def two_changes() -> BuiltNetwork:
    """W → B (a tight change, 120 s) → C (an ordinary one, 300 s) → E, with a later train on
    from C."""
    return (
        network()
        .station("w", "W", ["1"], lat=LAT, lon=LON - 0.1)
        .station("b", "B", ["1", "2"], lat=LAT, lon=LON)
        .station("c", "C", ["1", "2"], lat=LAT, lon=LON + 0.1)
        .station("e", "E", ["1"], lat=LAT, lon=LON + 0.2)
        .trip("IC 1001", [("w", "1", "07:50"), ("b", "1", "08:00")])
        .trip("IC 2002", [("b", "2", "08:02"), ("c", "1", "08:10")])
        .trip("IC 3003", [("c", "2", "08:15"), ("e", "1", "08:25")])
        .trip("IC 2004", [("b", "2", "08:10"), ("c", "1", "08:18")])
        .trip("IC 3005", [("c", "2", "08:30"), ("e", "1", "08:40")])
        .trip("IC 3007", [("c", "2", "08:50"), ("e", "1", "09:00")])
        .build()
    )


def station_c() -> StationArtefact:
    base = station().model_dump(mode="json")
    base["complex_id"] = "stoparea:c"
    for p in base["platforms"]:
        p["platform_id"] = p["platform_id"].replace("b-", "c-")
        for end in ("axis_start", "axis_end"):
            p[end]["lon"] += 0.1
    for pair in base["pairs"]:
        for key in ("from_platform_id", "to_platform_id"):
            pair[key] = pair[key].replace("b-", "c-")
    return StationArtefact.model_validate(base)


def test_a_change_that_becomes_official_only_gets_its_fallback() -> None:
    net = two_changes()
    snap = net.snapshot
    stations = {"stoparea:b": station(), "stoparea:c": station_c()}
    engine = create_engine(
        snap, create_transfer_models(snap, stations), create_risk_model(snap, PUNCTUAL)
    )
    q = Query("stoparea:w", "stoparea:e", net.time("07:45"), 3600, RUNNING, 3)
    it = next(it for it in engine.search(q).aggressive if it.transfers == 2)
    before = [leg for leg in it.legs if isinstance(leg, TransferLeg)]
    assert before[0].tight and not before[1].tight and before[1].fallback is None
    rides, fallbacks = rides_and_fallbacks(engine, it)
    # At C the inbound train stands far from the paths: your estimate no longer fits in the
    # 300 s, the official 180 s still does.
    refined = engine.refine(
        rides,
        [None, TransferVehicles(train(1200), None)],
        fallbacks,
        profile=RUNNING,
        overlay=None,
        asked_at=q.depart_after,  # type: ignore[arg-type]
        reference=it.arrival + (it.saving_s or 0),
    )
    after = [leg for leg in refined.legs if isinstance(leg, TransferLeg)]
    assert after[1].risk.drivers[0].kind == "official-only"
    fallback = after[1].fallback
    assert fallback is not None and fallback.arrival == net.time("08:40")  # IC 3005
    assert fallback.cost_vs_plan_s == net.time("08:40") - refined.arrival
    assert refined.bet is not None
    assert refined.bet.p_make is None  # an official-only change has no known chance
    assert refined.bet.cost_if_missed_vs_baseline_s is not None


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


def test_refine_an_official_itinerary() -> None:
    net = tight_line()
    engine = engine_for(net)
    q = depart_after(net)
    it = engine.search(q).baseline[0]
    assert it.transfers == 1
    rides, _ = rides_and_fallbacks(engine, it)

    def refine(v: TransferVehicles | None) -> Itinerary:
        return engine.refine(
            rides,
            [v],
            profile=RUNNING,
            overlay=None,
            asked_at=q.depart_after,  # type: ignore[arg-type]
            stage="baseline",
        )

    assert refine(None) == it
    plain = next(leg for leg in it.legs if isinstance(leg, TransferLeg))
    near = next(
        leg
        for leg in refine(TransferVehicles(train(100), None)).legs
        if isinstance(leg, TransferLeg)
    )
    assert near.personal_needed is not None
    assert near.personal_needed.assumptions[0].code == "coach"
    assert near.needed == plain.needed and near.slack_s == plain.slack_s
    assert near.required_pace_mps != plain.required_pace_mps
    # Far from the paths your estimate (whistle respected) no longer fits the 10 minutes:
    # official only, its driver naming that estimate.
    far = next(
        leg
        for leg in refine(TransferVehicles(train(2400), None)).legs
        if isinstance(leg, TransferLeg)
    )
    driver = far.risk.drivers[0]
    assert driver.kind == "official-only" and far.risk.p_make is None
    assert far.personal_needed is not None
    assert dict(driver.params)["personalS"] > far.available_s


def test_rides_and_changes_must_belong_to_the_snapshot() -> None:
    net = tight_line()
    engine = engine_for(net)
    b1, b2 = net.platform_idx("b", "1"), net.platform_idx("b", "2")
    w1, e1 = net.platform_idx("w", "1"), net.platform_idx("e", "1")
    t = net.time
    one, two = net.trip_idx("IC 1001"), net.trip_idx("IC 2002")
    with pytest.raises(ValueError, match="unknown trip"):
        engine.rides_of([RideCall(99, w1, b1, t("07:50"), t("08:00"))])
    with pytest.raises(ValueError, match="does not call"):
        engine.rides_of([RideCall(one, w1, e1, t("07:50"), t("08:00"))])
    with pytest.raises(ValueError, match="does not call"):
        engine.rides_of([RideCall(one, e1, b1, t("07:50"), t("08:00"))])
    # Boarding where the trip lets nobody on (its last stop), or hours away from its call.
    with pytest.raises(ValueError, match="does not call"):
        engine.rides_of([RideCall(one, b1, b1, t("08:00"), t("08:00"))])
    with pytest.raises(ValueError, match="does not call"):
        engine.rides_of([RideCall(one, w1, b1, t("17:50"), t("18:00"))])
    rides = engine.rides_of(
        [
            RideCall(one, w1, b1, t("07:50"), t("08:00")),
            RideCall(two, b2, e1, t("08:02"), t("08:12")),
        ]
    )
    stops = engine.change_stops(rides)
    assert [(s.from_platform_idx, s.to_platform_idx) for s in stops] == [(b1, b2)]
    apart = engine.rides_of([RideCall(two, b2, e1, t("08:02"), t("08:12"))])
    wrong = (rides[0], replace(apart[0], board_event=apart[0].alight_event))
    with pytest.raises(ValueError, match="do not meet"):
        engine.change_stops(wrong)
    with pytest.raises(ValueError, match="do not meet"):
        engine.refine(wrong, [None], profile=RUNNING, overlay=None, asked_at=0)
    with pytest.raises(ValueError, match="one vehicles and one fallback"):
        engine.refine(rides, [], [], profile=RUNNING, overlay=None, asked_at=0)


def test_rides_of_finds_the_call_by_its_times() -> None:
    # A trip calling at W twice: the ride is the one whose times it carries.
    net = (
        network()
        .station("w", "W", ["1"], lat=LAT, lon=LON - 0.1)
        .station("b", "B", ["1"], lat=LAT, lon=LON)
        .trip(
            "IC 9001",
            [
                ("w", "1", "07:00"),
                ("b", "1", "07:10", "07:12"),
                ("w", "1", "07:22", "07:24"),
                ("b", "1", "07:34"),
            ],
        )
        .build()
    )
    engine = engine_for(net)
    w1, b1 = net.platform_idx("w", "1"), net.platform_idx("b", "1")
    trip = net.trip_idx("IC 9001")
    first = net.snapshot.trips[trip].first_event
    early = engine.rides_of([RideCall(trip, w1, b1, net.time("07:00"), net.time("07:10"))])[0]
    late = engine.rides_of([RideCall(trip, w1, b1, net.time("07:25"), net.time("07:36"))])[0]
    assert (early.board_event, early.alight_event) == (first, first + 1)
    assert (late.board_event, late.alight_event) == (first + 2, first + 3)


@pytest.mark.parametrize(
    ("vehicles", "unvalidated"),
    [
        (TransferVehicles(train(120), None), ["stop-board"]),
        (TransferVehicles(ns_train(120, agreeing=3), None), ["ns"]),
        (TransferVehicles(ns_train(120, agreeing=3), train(120)), ["ns", "stop-board"]),
        (TransferVehicles(ns_train(120, agreeing=4), None), []),
        (TransferVehicles(None, ns_train(120, agreeing=4)), []),
    ],
)
def test_positions_not_validated_leave_the_risk_unknown(
    vehicles: TransferVehicles, unvalidated: list[str]
) -> None:
    net = tight_line()
    engine = engine_for(net)
    q = depart_after(net)
    it = engine.search(q).aggressive[0]
    rides, fallbacks = rides_and_fallbacks(engine, it)
    refined = engine.refine(
        rides,
        [vehicles],
        fallbacks,
        profile=RUNNING,
        overlay=None,
        asked_at=q.depart_after,  # type: ignore[arg-type]
        reference=it.arrival + (it.saving_s or 0),
    )
    leg = next(leg for leg in refined.legs if isinstance(leg, TransferLeg))
    # The walk and the coach still come from the position.
    assert leg.personal_needed is not None
    assert {a.code for a in leg.personal_needed.assumptions} & {"coach", "onward-door"}
    drivers = [d for d in leg.risk.drivers if d.code == "position-unvalidated"]
    assert [d.params["source"] for d in drivers] == unvalidated
    if unvalidated:
        assert (leg.risk.p_make, leg.risk.band) == (None, "unknown")
        assert refined.bet is not None and refined.bet.p_make is None
    else:
        assert leg.risk.p_make is not None and refined.bet is not None
        assert refined.bet.p_make == leg.risk.p_make
