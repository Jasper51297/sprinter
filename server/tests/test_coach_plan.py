"""Coach advice, request by request (decision D30): why a change has no advice, the unit a later
change needs, an arrive-by bet, an official option, and positions for a re-estimate. A synthetic
network (``engine/test_vehicle.py``'s station B, twice) without the app."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from engine.helpers import ALL_MODES
from engine.test_engine import PUNCTUAL
from engine.test_vehicle import LAT, LON, station
from ns_samples import virtual_train
from sprinter_api.coach import TrainKey, answer, plan, reestimate_vehicles
from sprinter_api.errors import ApiProblem
from sprinter_contracts.coach import CoachRequest
from sprinter_contracts.realtime import RealtimeOverlay
from sprinter_contracts.search import ReestimateRequest
from sprinter_contracts.station import StationArtefact
from sprinter_data.ns.virtual_train import VirtualTrain, parse_virtual_train
from sprinter_engine.engine import SprinterEngine, create_engine
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.risk import create_risk_model
from sprinter_engine.serialize import to_json
from sprinter_engine.testing import network
from sprinter_engine.testing.dsl import BuiltNetwork
from sprinter_engine.transfer import create_transfer_models
from sprinter_engine.types import Itinerary, Query

RUNNING = DEFAULT_PROFILES["running"]


def two_changes() -> BuiltNetwork:
    """W → B (change 1→2) → C (change 1→2) → E along one line, with official options later."""
    return (
        network()
        .station("w", "W", ["1"], lat=LAT, lon=LON - 0.1)
        .station("b", "B", ["1", "2"], lat=LAT, lon=LON)
        .station("c", "C", ["1", "2"], lat=LAT, lon=LON + 0.1)
        .station("e", "E", ["1"], lat=LAT, lon=LON + 0.2)
        .trip("IC 1001", [("w", "1", "07:50"), ("b", "1", "08:00")])
        .trip("IC 2002", [("b", "2", "08:02"), ("c", "1", "08:10")])
        .trip("IC 3003", [("c", "2", "08:12"), ("e", "1", "08:20")])
        .trip("IC 2004", [("b", "2", "08:10"), ("c", "1", "08:18")])
        .trip("IC 3005", [("c", "2", "08:30"), ("e", "1", "08:40")])
        .build()
    )


def map_of(key: str, **over: Any) -> StationArtefact:
    """``engine/test_vehicle.py``'s station B as station ``key`` (C lies 0.1° east of B)."""
    base = station(**over).model_dump(mode="json")
    base["complex_id"] = f"stoparea:{key}"
    shift = 0.1 if key == "c" else 0.0
    for p in base["platforms"]:
        p["platform_id"] = p["platform_id"].replace("b-", f"{key}-")
        for end in ("axis_start", "axis_end"):
            p[end]["lon"] += shift
    for pair in base["pairs"]:
        pair["from_platform_id"] = pair["from_platform_id"].replace("b-", f"{key}-")
        pair["to_platform_id"] = pair["to_platform_id"].replace("b-", f"{key}-")
    return StationArtefact.model_validate(base)


BOARDS = {
    "1": {"stop_boards": [{"position_m": 120, "carriages": [4], "direction": "increasing"}]},
    "2": {"stop_boards": [{"position_m": 120, "carriages": [4], "direction": "increasing"}]},
}


def maps() -> dict[str, StationArtefact]:
    return {"stoparea:b": map_of("b", **BOARDS), "stoparea:c": map_of("c", **BOARDS)}


def engine_of(net: BuiltNetwork, stations: dict[str, StationArtefact]) -> SprinterEngine:
    snap = net.snapshot
    return create_engine(
        snap, create_transfer_models(snap, stations), create_risk_model(snap, PUNCTUAL)
    )


def bet(engine: SprinterEngine, net: BuiltNetwork) -> tuple[Itinerary, int]:
    q = Query("stoparea:w", "stoparea:e", net.time("07:45"), 3600, RUNNING, 3)
    it = next(it for it in engine.search(q).aggressive if it.transfers == 2)
    return it, q.depart_after  # type: ignore[return-value]


def request(it: Itinerary, asked_at: int, deadline: int | None = None) -> CoachRequest:
    return CoachRequest.model_validate(
        {
            "snapshotId": "dsl",
            "profileId": "running",
            "itinerary": to_json(it),
            "deadline": deadline,
            "askedAt": asked_at,
        }
    )


def two_units(rijrichting: Any = "LINKS", **over: Any) -> VirtualTrain:
    """A train of two 2-coach units ('a' then 'b' in the drawing), travelling left."""
    vt = parse_virtual_train(
        virtual_train(
            ((2, 50, "a"), (2, 50, "b")),
            length_m=100,
            pixels=100,
            rijrichting=rijrichting,
            items=(),
            **over,
        )
    )
    assert vt is not None
    return vt


def everyone(net: BuiltNetwork) -> dict[TrainKey, VirtualTrain | None]:
    keys = [("1001", "b"), ("2002", "b"), ("2002", "c"), ("3003", "c")]
    return {TrainKey("20261211", n, s): two_units() for n, s in keys}


def test_advice_at_both_changes_and_the_unit_the_second_needs() -> None:
    net = two_changes()
    engine = engine_of(net, maps())
    it, start = bet(engine, net)
    p = plan(engine, maps(), request(it, start), None, net.time("07:00"))
    assert [c.leg for c in p.changes] == [1, 3]
    assert len(p.keys) == 4
    out = answer(p, everyone(net), RUNNING)
    assert out["updated"] is True
    first, second = (c["advice"] for c in out["changes"])
    assert first is not None and second is not None
    assert first["source"] == second["source"] == "stop-board"
    # Boarding IC 2002 at B counts the walk to a door of the unit the change at C needs.
    leg = out["itinerary"]["legs"][1]
    onward = next(a for a in leg["personalNeeded"]["assumptions"] if a["code"] == "onward-door")
    assert onward["params"]["unit"] == second["unit"]
    # Stop-board positions are not validated yet: the chance is unknown, the advice stays.
    leg_risk = out["itinerary"]["legs"][1]["risk"]
    assert leg_risk["pMake"] is None and leg_risk["band"] == "unknown"
    assert {"kind": "position-unvalidated", "code": "position-unvalidated"}.items() <= next(
        d for d in leg_risk["drivers"] if d["code"] == "position-unvalidated"
    ).items()
    assert out["itinerary"]["bet"]["pMake"] is None


def test_arrive_by_bet_is_measured_against_the_latest_official_journey() -> None:
    net = two_changes()
    engine = engine_of(net, maps())
    it, start = bet(engine, net)
    deadline = net.time("09:00")
    # The search's own arrive-by answer is not needed: the request names the deadline.
    p = plan(engine, maps(), request(it, start, deadline), None, net.time("07:00"))
    out = answer(p, everyone(net), RUNNING)
    b = out["itinerary"]["bet"]
    assert b["lateIfMissedS"] is not None and b["savingIfMadeS"] == it.saving_s


def test_reasons_without_advice() -> None:
    net = two_changes()
    snap = net.snapshot
    # C has no map; IC 1001 has no train number; B has no NS code: one reason each.
    no_number = replace(
        snap,
        trips=tuple(
            replace(t, train_number=None) if t.id.startswith("IC 1001") else t for t in snap.trips
        ),
    )
    stations = {"stoparea:b": map_of("b", **BOARDS)}
    engine = engine_of(replace(net, snapshot=no_number), stations)
    it, start = bet(engine, net)
    p = plan(engine, stations, request(it, start), None, net.time("07:00"))
    out = answer(p, {}, RUNNING)
    assert [c["unavailable"] for c in out["changes"]] == ["no-train-number", "no-station-map"]
    assert out["updated"] is False and out["itinerary"] == to_json(it)

    no_code = replace(
        snap,
        complexes=tuple(
            replace(c, iff_code=None) if c.id == "stoparea:b" else c for c in snap.complexes
        ),
    )
    engine = engine_of(replace(net, snapshot=no_code), maps())
    p = plan(engine, maps(), request(it, start), None, net.time("07:00"))
    assert p.changes[0].inbound.unavailable == "no-composition"

    # A composition, but no stop board for the direction: no position.
    westward = {
        k: {"stop_boards": [{"position_m": 120, "carriages": [4], "direction": "decreasing"}]}
        for k in ("1", "2")
    }
    stations = {"stoparea:b": map_of("b", **westward), "stoparea:c": map_of("c", **westward)}
    engine = engine_of(net, stations)
    p = plan(engine, stations, request(it, start), None, net.time("07:00"))
    out = answer(p, everyone(net), RUNNING)
    assert [c["unavailable"] for c in out["changes"]] == ["no-position", "no-position"]


@pytest.mark.parametrize("mode", ["tram", "bus"])
def test_a_tram_or_bus_has_no_train_number_so_its_side_has_no_advice(mode: str) -> None:
    """Trams and buses carry no NS train number, so NS is never asked about them and their side
    of a change has no advice (``no-train-number``); the train on the other side still gets its
    own."""
    label = f"{mode.upper()} 1001"
    net = (
        network(modes=ALL_MODES)
        .station("w", "W", [("1", mode)], lat=LAT, lon=LON - 0.1)
        .station("b", "B", ["1", "2"], lat=LAT, lon=LON)
        .station("c", "C", ["1", "2"], lat=LAT, lon=LON + 0.1)
        .station("e", "E", ["1"], lat=LAT, lon=LON + 0.2)
        .trip(label, [("w", ("1", mode), "07:50"), ("b", "1", "08:00")], mode=mode)
        .trip("IC 2002", [("b", "2", "08:02"), ("c", "1", "08:10")])
        .trip("IC 3003", [("c", "2", "08:12"), ("e", "1", "08:20")])
        .trip("IC 2004", [("b", "2", "08:10"), ("c", "1", "08:18")])
        .trip("IC 3005", [("c", "2", "08:30"), ("e", "1", "08:40")])
        .build()
    )
    assert net.snapshot.trips[net.trip_idx(label)].train_number is None
    engine = engine_of(net, maps())
    it, start = bet(engine, net)
    p = plan(engine, maps(), request(it, start), None, net.time("07:00"))
    first = p.changes[0]
    assert (first.inbound.unavailable, first.onward.unavailable) == ("no-train-number", None)
    assert {k.number for k in p.keys} == {"2002", "3003"}


def test_path_without_positions() -> None:
    net = two_changes()
    stations = maps()
    flat = stations["stoparea:b"].model_dump(mode="json")
    for pair in flat["pairs"]:
        for path in pair["paths"]:
            path["from_position_m"] = path["to_position_m"] = None
    stations["stoparea:b"] = StationArtefact.model_validate(flat)
    engine = engine_of(net, stations)
    it, start = bet(engine, net)
    p = plan(engine, stations, request(it, start), None, net.time("07:00"))
    out = answer(p, everyone(net), RUNNING)
    assert out["changes"][0]["unavailable"] == "no-path-position"
    assert out["changes"][1]["advice"] is not None


def test_official_option_keeps_all_but_your_estimate() -> None:
    net = two_changes()
    stations = maps()
    engine = engine_of(net, stations)
    q = Query("stoparea:w", "stoparea:e", net.time("07:45"), 3600, RUNNING, 3)
    official = next(it for it in engine.search(q).baseline if it.transfers == 2)
    p = plan(engine, stations, request(official, q.depart_after), None, net.time("07:00"))  # type: ignore[arg-type]
    trains = everyone(net)
    trains = {k: v for k, v in trains.items() if k.station == "b"}  # nothing known at C
    out = answer(p, trains, RUNNING)
    sent = to_json(official)
    legs = out["itinerary"]["legs"]
    assert legs[3] == sent["legs"][3]  # no position at C: the leg as sent
    assert legs[1]["personalNeeded"] != sent["legs"][1]["personalNeeded"]
    # Your estimate, and what follows from it: the pace you would need.
    mine = ("personalNeeded", "requiredPaceMps")
    assert legs[1]["requiredPaceMps"] != sent["legs"][1]["requiredPaceMps"]
    assert {k: v for k, v in legs[1].items() if k not in mine} == {
        k: v for k, v in sent["legs"][1].items() if k not in mine
    }
    assert out["itinerary"]["bet"] is None and out["itinerary"]["kind"] == "baseline"


def test_plan_refuses_an_itinerary_of_another_timetable() -> None:
    net = two_changes()
    engine = engine_of(net, maps())
    it, start = bet(engine, net)
    body = to_json(it)
    body["legs"][2]["tripIdx"] = 0  # a ride that does not continue from the change
    req = CoachRequest.model_validate(
        {
            "snapshotId": "dsl",
            "profileId": "running",
            "itinerary": body,
            "deadline": None,
            "askedAt": start,
        }
    )
    with pytest.raises(ApiProblem) as err:
        plan(engine, maps(), req, None, net.time("07:00"))
    assert err.value.status == 422


def _re(net: BuiltNetwork, **over: Any) -> ReestimateRequest:
    base = {
        "complexIdx": 1,
        "fromPlatformIdx": net.platform_idx("b", "1"),
        "toPlatformCode": "2",
        "inboundTripIdx": net.trip_idx("IC 1001"),
        "onwardTripIdx": net.trip_idx("IC 2002"),
        "at": net.time("08:00"),
        "profileId": "running",
        "snapshotId": "dsl",
        "trainNumbers": ["1001", "2002"],
        "serviceDate": "20261211",
    }
    base.update(over)
    return ReestimateRequest.model_validate(base)


def test_reestimate_positions_from_held_compositions() -> None:
    net = two_changes()
    snap = net.snapshot
    to_idx = net.platform_idx("b", "2")
    held = everyone(net)
    v = reestimate_vehicles(snap, maps(), _re(net), to_idx, held.get)
    assert v is not None and v.inbound is not None and v.onward is not None
    assert reestimate_vehicles(snap, maps(), _re(net), to_idx, lambda key: None) is None
    plain = _re(net, trainNumbers=None, serviceDate=None)
    assert reestimate_vehicles(snap, maps(), plain, to_idx, held.get) is None
    assert reestimate_vehicles(snap, {}, _re(net), to_idx, held.get) is None
    with pytest.raises(ApiProblem):
        reestimate_vehicles(snap, maps(), _re(net, serviceDate="20261212"), to_idx, held.get)
    no_code = replace(snap, complexes=tuple(replace(c, iff_code=None) for c in snap.complexes))
    assert reestimate_vehicles(no_code, maps(), _re(net), to_idx, held.get) is None
    # A trip that does not call at the station on that side.
    elsewhere = _re(net, onwardTripIdx=net.trip_idx("IC 3003"), trainNumbers=["1001", "3003"])
    v = reestimate_vehicles(snap, maps(), elsewhere, to_idx, held.get)
    assert v is not None and v.onward is None


def overlay_of(trips: list[dict[str, Any]]) -> RealtimeOverlay:
    return RealtimeOverlay.model_validate(
        {"format_version": 1, "as_of": 0, "snapshot_id": "dsl", "sources": [], "trips": trips}
    )


@pytest.mark.parametrize(
    ("update", "reasons"),
    [
        ({"trip_id": "IC 3003@20261211", "cancelled": True}, [None, "cancelled"]),
        (
            {"trip_id": "IC 2002@20261211", "stops": [{"seq": 2, "skipped": True}]},
            ["cancelled", "cancelled"],
        ),
    ],
)
def test_a_cancelled_ride_echoes_the_itinerary(update: dict[str, Any], reasons: list[Any]) -> None:
    net = two_changes()
    engine = engine_of(net, maps())
    it, start = bet(engine, net)
    cancelled = overlay_of([update])
    p = plan(engine, maps(), request(it, start), cancelled, net.time("07:00"))
    assert p.blocked
    # Nothing is asked of NS for the changes next to the cancelled ride.
    assert all(c.inbound.key is None and c.onward.key is None for c in p.changes if c.cancelled)
    out = answer(p, everyone(net), RUNNING)
    assert out["updated"] is False and out["itinerary"] == to_json(it)
    got = [c["unavailable"] for c in out["changes"]]
    assert [g if g == "cancelled" else None for g in got] == reasons
    if reasons[0] is None:
        assert out["changes"][0]["advice"] is not None


def test_several_units_of_unknown_order_board_the_advised_coach() -> None:
    net = two_changes()
    engine = engine_of(net, maps())
    it, start = bet(engine, net)
    p = plan(engine, maps(), request(it, start), None, net.time("07:00"))
    trains: dict[TrainKey, VirtualTrain | None] = {
        k: two_units(rijrichting=None) for k in everyone(net)
    }
    out = answer(p, trains, RUNNING)
    first, second = (c["advice"] for c in out["changes"])
    assert first is not None and second is not None
    assert second["unit"] is None and second["units"] == 2
    leg = out["itinerary"]["legs"][1]
    onward = next(a for a in leg["personalNeeded"]["assumptions"] if a["code"] == "onward-door")
    assert onward["params"]["coach"] == second["coach"] and onward["params"]["unit"] is None
