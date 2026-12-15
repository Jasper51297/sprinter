"""Trains on the platform (decision D30): direction, stop boards, NS alignment, doors, coach
choice, and the personal estimate with the trains' positions."""

from __future__ import annotations

import math
from dataclasses import replace
from typing import Any

import pytest

from sprinter_contracts.station import AccessPoint, StationArtefact, StationPlatform
from sprinter_engine.testing import network
from sprinter_engine.testing.dsl import BuiltNetwork
from sprinter_engine.transfer import create_transfer_models
from sprinter_engine.transfer.constants import (
    BEST_DOOR_ASSUMPTION,
    SIGMA_BY_GEOMETRY_S,
    STOP_BOARD_RISK_KNOWN,
    STOP_BOARD_SIGMA_M,
    TRUSTED_ALIGN_ITEMS,
)
from sprinter_engine.transfer.paths import PathCatalog
from sprinter_engine.transfer.vehicle import (
    AlignmentFit,
    align_published,
    fit_published,
    nearest_door,
    position_trusted,
    stop_board_front,
    train_at_platform,
    train_doors,
    travel_direction,
    unit_by_id,
)
from sprinter_engine.types import (
    Composition,
    PlatformItem,
    TrainAtPlatform,
    TrainUnit,
    TransferContext,
    TransferVehicles,
)

from .helpers import RUNNING

LAT = 52.0
LON = 5.0
DLON = 0.001  # about 68.6 m at 52° N


def _platform(code: str, **over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "platform_id": f"b-{code}",
        "code": code,
        "mode": "rail",
        "length_m": 137.3,
        "access_points": [],
        "axis_start": {"lat": LAT, "lon": LON - DLON},
        "axis_end": {"lat": LAT, "lon": LON + DLON},
        "stop_boards": [],
    }
    base.update(over)
    return base


def _path(from_m: float | None, to_m: float | None, horizontal: float) -> dict[str, Any]:
    return {
        "horizontal_m": horizontal,
        "stairs_up_rise_m": 4,
        "stairs_down_rise_m": 4,
        "geometry": "osm",
        "from_position_m": from_m,
        "to_position_m": to_m,
    }


def station(**platform_over: dict[str, Any]) -> StationArtefact:
    """Station B: platforms 1 and 2 along a west → east axis, two paths from 1 to 2 (one at
    each end) and a path without positions from 2 to 1."""
    return StationArtefact.model_validate(
        {
            "complex_id": "stoparea:b",
            "name": "B",
            "coverage": "osm-routed",
            "builder_version": "test",
            "on_platform_default_m": 20,
            "platforms": [
                _platform("1", **platform_over.get("1", {})),
                _platform("2", **platform_over.get("2", {})),
            ],
            "pairs": [
                {
                    "from_platform_id": "b-1",
                    "to_platform_id": "b-2",
                    "paths": [_path(20, 20, 60), _path(110, 110, 70)],
                },
                {
                    "from_platform_id": "b-2",
                    "to_platform_id": "b-1",
                    "paths": [_path(None, None, 60)],
                },
            ],
        }
    )


def line() -> BuiltNetwork:
    """W (west) - B (the change station) - E (east), with N north of B."""
    return (
        network()
        .station("w", "W", ["1"], lat=LAT, lon=LON - 0.1)
        .station("b", "B", ["1", "2"], lat=LAT, lon=LON)
        .station("e", "E", ["1"], lat=LAT, lon=LON + 0.1)
        .station("n", "N", ["1"], lat=LAT + 0.1, lon=LON)
        .station("near", "Near", ["1"], lat=LAT + 0.0001, lon=LON + 0.0003)
        .trip("IC 1001", [("w", "1", "07:50"), ("b", "1", "08:00", "08:01"), ("e", "1", "08:10")])
        .trip("IC 2002", [("b", "2", "08:05"), ("e", "1", "08:15")])
        .trip("IC 3003", [("e", "1", "07:50"), ("b", "1", "08:00", "08:01"), ("w", "1", "08:10")])
        .trip("IC 4004", [("w", "1", "07:50"), ("b", "1", "08:00", "08:01"), ("w", "1", "08:10")])
        .trip("IC 5005", [("w", "1", "07:50"), ("b", "1", "08:00")])
        .trip("IC 6006", [("n", "1", "07:50"), ("b", "1", "08:00", "08:01"), ("n", "1", "08:20")])
        .trip("IC 7007", [("near", "1", "07:58"), ("b", "1", "08:00")])
        .build()
    )


def stop_of(net: BuiltNetwork, trip: str, code: str) -> int:
    snap = net.snapshot
    t = snap.trips[net.trip_idx(trip)]
    platform = net.platform_idx("b", code)
    return next(
        e
        for e in range(t.first_event, t.first_event + t.event_count)
        if snap.events.platform_idx[e] == platform
    )


def board(position: float, carriages: list[int], direction: str = "increasing") -> dict[str, Any]:
    return {"position_m": position, "carriages": carriages, "direction": direction}


def composition(
    units: tuple[tuple[int, float, str | None], ...] = ((2, 50, "a"), (2, 50, "b")),
    rijrichting: Any = None,
) -> Composition:
    return Composition(
        units=tuple(TrainUnit(c, m, i) for c, m, i in units),
        length_m=sum(m for _, m, _ in units),
        rijrichting=rijrichting,
    )


# -- direction ----------------------------------------------------------------------------------


def test_travel_direction_from_the_neighbouring_stops() -> None:
    net = line()
    p = station().platforms[0]
    assert travel_direction(net.snapshot, stop_of(net, "IC 1001", "1"), p) == 1
    assert travel_direction(net.snapshot, stop_of(net, "IC 3003", "1"), p) == -1
    # First and last stops use their one neighbour.
    assert travel_direction(net.snapshot, stop_of(net, "IC 2002", "2"), p) == 1
    assert travel_direction(net.snapshot, stop_of(net, "IC 5005", "1"), p) == 1


def test_travel_direction_unknown() -> None:
    net = line()
    p = station().platforms[0]
    # Turns back here: previous and next stop on the same side.
    assert travel_direction(net.snapshot, stop_of(net, "IC 4004", "1"), p) is None
    # Neighbours across the axis, not along it.
    assert travel_direction(net.snapshot, stop_of(net, "IC 6006", "1"), p) is None
    # A neighbour too close along the axis.
    assert travel_direction(net.snapshot, stop_of(net, "IC 7007", "1"), p) is None
    # No axis, a degenerate axis, an event outside the snapshot.
    no_axis = p.model_copy(update={"axis_start": None})
    assert travel_direction(net.snapshot, stop_of(net, "IC 1001", "1"), no_axis) is None
    flat = p.model_copy(update={"axis_end": p.axis_start})
    assert travel_direction(net.snapshot, stop_of(net, "IC 1001", "1"), flat) is None
    assert travel_direction(net.snapshot, -1, p) is None


def test_single_stop_trip_has_no_direction() -> None:
    net = line()
    snap = net.snapshot
    e = stop_of(net, "IC 2002", "2")
    trip = snap.trips[net.trip_idx("IC 2002")]
    lonely = replace(snap, trips=(*snap.trips[:1], replace(trip, event_count=1)))
    lonely = replace(
        lonely,
        events=replace(
            snap.events,
            trip_idx=snap.events.trip_idx.copy(),
        ),
    )
    lonely.events.trip_idx[e] = 0
    first = replace(trip, first_event=e, event_count=1)
    lonely = replace(lonely, trips=(first,))
    assert travel_direction(lonely, e, station().platforms[1]) is None


# -- stop boards ------------------------------------------------------------------------------


def test_stop_board_rule() -> None:
    p = StationPlatform.model_validate(
        _platform(
            "1",
            stop_boards=[
                board(40, [4]),
                board(80, [6, 8]),
                board(120, [12]),
                board(30, [6], "decreasing"),
            ],
        )
    )
    assert stop_board_front(p, 1, 4) == 40  # exactly N
    assert stop_board_front(p, 1, 5) == 80  # the next larger count
    assert stop_board_front(p, 1, 8) == 80
    assert stop_board_front(p, 1, 10) == 120
    assert stop_board_front(p, 1, 13) == 120  # none large enough: the largest
    assert stop_board_front(p, -1, 4) == 30  # boards for the other direction are ignored
    assert stop_board_front(p, -1, 0) is None


def test_stop_board_rule_unknown() -> None:
    none = StationPlatform.model_validate(_platform("1"))
    assert stop_board_front(none, 1, 4) is None
    other = StationPlatform.model_validate(_platform("1", stop_boards=[board(40, [4])]))
    assert stop_board_front(other, -1, 4) is None
    near = StationPlatform.model_validate(
        _platform("1", stop_boards=[board(40, [4]), board(48, [4])])
    )
    assert stop_board_front(near, 1, 4) == 44  # boards that agree: their mean
    apart = StationPlatform.model_validate(
        _platform("1", stop_boards=[board(40, [4]), board(60, [4])])
    )
    assert stop_board_front(apart, 1, 4) is None


# -- NS's published position ---------------------------------------------------------------------

M_PER_PX = 130 / 2600
"""An invented train: one 5-coach unit of 130 m drawn as 2600 px (0.05 m per px)."""
SAMPLE_ITEMS = (
    ("stairs", 300),
    ("escalator", 760),
    ("lift", 1150),
    ("stairs", 1720),
    ("escalator", 2050),
    ("stairs", 2480),
)
WIDTH_PX = 40


def _items() -> list[PlatformItem]:
    return [PlatformItem(kind, (px + WIDTH_PX / 2) * M_PER_PX) for kind, px in SAMPLE_ITEMS]  # type: ignore[arg-type]


def _access_points(offset: float, sign: int, jitter: float = 1.5) -> list[AccessPoint]:
    points = [
        AccessPoint(
            id=f"node/{i}",
            position_m=offset + sign * item.x_m + (jitter if i % 2 else -jitter),
            lat=LAT,
            lon=LON,
            kind=item.kind,  # type: ignore[arg-type]
        )
        for i, item in enumerate(_items())
    ]
    points.append(AccessPoint(id="node/x", position_m=5, lat=LAT, lon=LON, kind=None))
    points.append(AccessPoint(id="node/y", position_m=9, lat=LAT, lon=LON, kind="walk"))  # type: ignore[arg-type]
    return points


TRAIN5 = composition(((5, 130, "4321"),), "RECHTS")


def test_align_published() -> None:
    # Travelling toward decreasing positions with the front at the drawing's right end: an item
    # at x lies at 250 − x, and the front (x = 130) at 120.
    fit = fit_published(_items(), TRAIN5, -1, _access_points(250.0, -1))
    assert fit.front_m is not None and abs(fit.front_m - 120) < 1.6
    assert (fit.agreeing, fit.ambiguous) == (6, False)


def test_align_published_flip_follows_the_direction() -> None:
    left = replace(TRAIN5, rijrichting="LINKS")
    # LINKS: the front is the drawing's left end; travelling toward increasing positions an
    # item at x lies at offset − x.
    front = align_published(_items(), left, 1, _access_points(400.0, -1, jitter=0))
    assert front == pytest.approx(400.0)
    # RECHTS travelling toward increasing positions: offset + x, front at offset + 130.
    front = align_published(_items(), TRAIN5, 1, _access_points(50.0, 1, jitter=0))
    assert front == pytest.approx(180.0)
    # LINKS travelling toward decreasing positions: offset + x, front at x = 0.
    front = align_published(_items(), left, -1, _access_points(50.0, 1, jitter=0))
    assert front == pytest.approx(50.0)


def test_align_published_refuses() -> None:
    points = _access_points(250.0, -1)
    assert align_published(_items(), replace(TRAIN5, rijrichting=None), -1, points) is None
    # One item agreeing is not enough.
    assert align_published(_items()[:1], TRAIN5, -1, points) is None
    # No access point of a matching kind.
    walk = [p.model_copy(update={"kind": "walk"}) for p in points]
    assert align_published(_items(), TRAIN5, -1, walk) is None
    assert fit_published([], TRAIN5, -1, points) == AlignmentFit(None, 0, False)


def _stairs(*positions: float) -> list[AccessPoint]:
    return [
        AccessPoint(id=f"s{i}", position_m=p, lat=LAT, lon=LON, kind="stairs")  # type: ignore[arg-type]
        for i, p in enumerate(positions)
    ]


def test_align_published_refuses_an_ambiguous_fit() -> None:
    # Two stairs 50 m apart in the drawing, beside four stairs 50 m apart on the platform: the
    # train fits at three offsets equally well.
    items = [PlatformItem("stairs", 10.0), PlatformItem("stairs", 60.0)]
    fit = fit_published(items, TRAIN5, 1, _stairs(100, 150, 200, 250))
    assert (fit.front_m, fit.agreeing, fit.ambiguous) == (None, 2, True)
    # A third item only one offset explains settles it.
    items.append(PlatformItem("stairs", 125.0))
    fit = fit_published(items, TRAIN5, 1, _stairs(100, 150, 200, 250, 315))
    assert fit.front_m == pytest.approx(190 + 130) and fit.agreeing == 3


def test_align_published_matches_one_to_one() -> None:
    # Two items 2 m apart cannot both use the one staircase: only one agrees, too few.
    items = [PlatformItem("stairs", 10.0), PlatformItem("stairs", 12.0)]
    assert fit_published(items, TRAIN5, 1, _stairs(100)).agreeing == 1
    assert align_published(items, TRAIN5, 1, _stairs(100)) is None
    # With a second staircase each item has its own.
    fit = fit_published(items, TRAIN5, 1, _stairs(100, 102))
    assert fit.agreeing == 2 and fit.front_m == pytest.approx(90 + 130)


# -- doors ----------------------------------------------------------------------------------------


def test_doors_with_the_drawing_direction() -> None:
    # Units drawn left to right: a 2-coach unit (40 m) then a 3-coach unit (90 m). RECHTS: the
    # front is the right end, so the 3-coach unit leads.
    comp = composition(((2, 40, "left"), (3, 90, "right")), "RECHTS")
    t = train_doors(200, 1, comp, "ns")
    assert (t.coaches, t.units, t.unit_ids) == (5, 2, ("right", "left"))
    first = [d for d in t.doors if d.coach == 1]
    assert [d.position_m for d in first] == [192.5, 177.5]  # 30 m coaches, doors at ¼ and ¾
    assert {d.unit for d in t.doors if d.coach <= 3} == {1}
    fifth = [d for d in t.doors if d.coach == 5]
    assert [d.position_m for d in fifth] == [85.0, 75.0]  # 20 m coaches of the rear unit
    assert fifth[0].unit == 2
    left = train_doors(0, -1, replace(comp, rijrichting="LINKS"), "ns")
    assert left.unit_ids == ("left", "right")
    assert [d.position_m for d in left.doors if d.coach == 1] == [5.0, 15.0]


def test_doors_without_the_drawing_direction() -> None:
    # Without the drawing direction the units' order is unknown: no coach has a unit.
    same = train_doors(100, 1, composition(), "stop-board")
    assert same.unit_ids == ()
    assert [(d.coach, d.unit) for d in same.doors[::2]] == [
        (1, None),
        (2, None),
        (3, None),
        (4, None),
    ]
    assert [d.position_m for d in same.doors[:2]] == [93.75, 81.25]
    single = train_doors(100, 1, composition(((4, 100, "a"),)), "stop-board")
    assert {d.unit for d in single.doors} == {1}
    mixed = train_doors(100, -1, composition(((2, 50, None), (4, 100, None))), "stop-board")
    assert {d.unit for d in mixed.doors} == {None}
    assert mixed.doors[0].position_m == 100 + 0.25 * 25


def test_nearest_door_and_units() -> None:
    t = train_doors(100, 1, composition(((2, 50, "a"), (2, 50, "b")), "LINKS"), "stop-board")
    door = nearest_door(t, 20)
    assert door is not None and (door.coach, door.unit) == (4, 2)
    in_unit = nearest_door(t, 20, unit=1)
    assert in_unit is not None and in_unit.coach == 2
    assert nearest_door(t, 20, unit=3) is None
    in_coach = nearest_door(t, 20, coach=1)
    assert in_coach is not None and in_coach.coach == 1
    assert nearest_door(t, 20, unit=1, coach=4) is None
    assert unit_by_id(t, "b") == 2
    assert unit_by_id(t, "z") is None
    assert unit_by_id(t, None) is None


def test_train_at_platform() -> None:
    net = line()
    snap = net.snapshot
    p = StationPlatform.model_validate(_platform("1", stop_boards=[board(120, [4])]))
    t = train_at_platform(snap, stop_of(net, "IC 1001", "1"), p, composition())
    assert t is not None and t.source == "stop-board"
    assert t.doors[0].position_m == 120 - 6.25
    assert t.agreeing == 0 and position_trusted(t) is STOP_BOARD_RISK_KNOWN
    # Travelling west: no board for that direction.
    assert train_at_platform(snap, stop_of(net, "IC 3003", "1"), p, composition()) is None
    assert train_at_platform(snap, stop_of(net, "IC 4004", "1"), p, composition()) is None
    empty = Composition(units=(), length_m=100, rijrichting=None)
    assert train_at_platform(snap, stop_of(net, "IC 1001", "1"), p, empty) is None
    # NS's items, when they agree with the map, win over the boards.
    ns_platform = p.model_copy(update={"access_points": _access_points(0.0, 1, jitter=0)})
    comp = composition(((4, 130, "x"),), "RECHTS")
    t = train_at_platform(snap, stop_of(net, "IC 1001", "1"), ns_platform, comp, _items())
    assert t is not None and t.source == "ns" and t.agreeing == 6
    assert position_trusted(t)
    assert not position_trusted(replace(t, agreeing=TRUSTED_ALIGN_ITEMS - 1))
    assert t.doors[0].position_m == pytest.approx(130 - 130 / 4 / 4)


def test_doors_off_the_platform_are_not_used() -> None:
    net = line()
    snap = net.snapshot
    # The platform is 137.3 m long; a 100 m train whose front stops at 160 has its first coach
    # beyond the end, and one whose front stops at 300 stands wholly beyond it.
    p = StationPlatform.model_validate(_platform("1", stop_boards=[board(160, [4])]))
    t = train_at_platform(snap, stop_of(net, "IC 1001", "1"), p, composition())
    assert t is not None and min(d.coach for d in t.doors) == 2
    assert all(0 <= d.position_m <= 137.3 for d in t.doors)
    beyond = StationPlatform.model_validate(_platform("1", stop_boards=[board(300, [4])]))
    assert train_at_platform(snap, stop_of(net, "IC 1001", "1"), beyond, composition()) is None
    # Without a length the axis gives the extent; without an axis there is none.
    no_length = p.model_copy(update={"length_m": None})
    assert train_at_platform(snap, stop_of(net, "IC 1001", "1"), no_length, composition())


def test_units_need_coaches_and_a_length() -> None:
    with pytest.raises(ValueError):
        TrainUnit(0, 50, None)
    with pytest.raises(ValueError):
        TrainUnit(2, 0, None)
    with pytest.raises(ValueError):
        TrainUnit(2, math.inf, None)
    with pytest.raises(ValueError):
        Composition((TrainUnit(2, 50, None),), math.nan, None)


# -- the estimate with the trains' positions -----------------------------------------------------


def _models(art: StationArtefact | None = None) -> tuple[BuiltNetwork, Any]:
    net = line()
    stations = {"stoparea:b": art or station()}
    return net, create_transfer_models(net.snapshot, stations)


def _ctx(net: BuiltNetwork, vehicles: TransferVehicles | None, profile: Any = RUNNING) -> Any:
    return TransferContext(
        complex_idx=1,
        from_platform_idx=net.platform_idx("b", "1"),
        to_platform_idx=net.platform_idx("b", "2"),
        profile=profile,
        at=net.time("08:00"),
        inbound_trip_idx=net.trip_idx("IC 1001"),
        onward_trip_idx=net.trip_idx("IC 2002"),
        vehicles=vehicles,
    )


def _train(front: float, direction: Any = 1, source: Any = "stop-board") -> TrainAtPlatform:
    return train_doors(front, direction, composition(((2, 50, "a"), (2, 50, "b")), "LINKS"), source)


def test_without_vehicles_the_estimate_is_unchanged() -> None:
    net, models = _models()
    plain = models.aggressive.estimate(_ctx(net, None))
    nothing = models.aggressive.estimate(_ctx(net, TransferVehicles(None, None)))
    assert plain is not None and nothing is not None
    assert plain.assumptions[0] == BEST_DOOR_ASSUMPTION
    assert nothing.seconds == plain.seconds
    assert nothing.breakdown == plain.breakdown
    assert nothing.assumptions == plain.assumptions
    assert plain.breakdown.on_platform == 20 / RUNNING.flat_pace_mps


def test_coach_choice_picks_the_quickest_door_to_door_walk() -> None:
    net, models = _models()
    # Inbound front at 120 (doors 113.75 … 26.25); onward front at 120 too.
    vehicles = TransferVehicles(_train(120), _train(120))
    e = models.aggressive.estimate(_ctx(net, vehicles))
    assert e is not None
    # The west path (20 → 20, 60 m) from coach 4's door at 26.25 to the onward door at 26.25:
    # 12.5 m on the platforms; the east path (110 → 110, 70 m) would need 3.75 + 3.75 m, but
    # 12.5 + 60 < 7.5 + 70.
    assert e.path.from_position_m == 20
    assert e.breakdown.on_platform == pytest.approx(12.5 / RUNNING.flat_pace_mps)
    coach = e.assumptions[0]
    assert coach.code == "coach"
    assert dict(coach.params) == {
        "coach": 4,
        "coaches": 4,
        "unit": 2,
        "units": 2,
        "source": "stop-board",
    }
    assert "coach 4 of 4" in coach.text and "stop boards" in coach.text
    onward = e.assumptions[1]
    assert onward.code == "onward-door"
    assert dict(onward.params) == {"source": "stop-board", "unit": None, "units": 2, "coach": None}
    # Two stop-board sides add to σ.
    extra = (STOP_BOARD_SIGMA_M / RUNNING.flat_pace_mps) ** 2
    assert e.sigma_s == pytest.approx(math.sqrt(SIGMA_BY_GEOMETRY_S["osm"] ** 2 + 2 * extra))
    # The fast path agrees with the estimate.
    assert models.aggressive.needed_seconds(_ctx(net, vehicles)) == e.seconds


def test_far_doors_choose_the_other_path() -> None:
    net, models = _models()
    # The inbound train stands at the east end only (front 140: doors from 133.75 to 46.25).
    vehicles = TransferVehicles(_train(140, source="ns"), None)
    e = models.aggressive.estimate(_ctx(net, vehicles))
    assert e is not None
    assert e.path.from_position_m == 110
    # Door 108.75 (coach 2): 1.25 m, and half the default (10 m) on the onward side.
    assert e.breakdown.on_platform == pytest.approx(11.25 / RUNNING.flat_pace_mps)
    assert e.assumptions[0].code == "coach"
    assert dict(e.assumptions[0].params)["source"] == "ns"
    assert all(a.code != "onward-door" for a in e.assumptions)
    assert e.sigma_s == SIGMA_BY_GEOMETRY_S["osm"]  # an NS position adds nothing


def test_onward_unit_restriction() -> None:
    net, models = _models()
    free = TransferVehicles(None, _train(120))
    bound = TransferVehicles(None, _train(120), onward_unit=1)
    e_free = models.aggressive.estimate(_ctx(net, free))
    e_bound = models.aggressive.estimate(_ctx(net, bound))
    assert e_free is not None and e_bound is not None
    assert e_free.assumptions[0] == BEST_DOOR_ASSUMPTION
    onward = next(a for a in e_bound.assumptions if a.code == "onward-door")
    assert dict(onward.params) == {"source": "stop-board", "unit": 1, "units": 2, "coach": None}
    assert "unit 1 of 2" in onward.text
    assert e_bound.seconds >= e_free.seconds
    # The units cannot be told apart: the door of the coach the next change advises.
    coached = models.aggressive.estimate(_ctx(net, TransferVehicles(None, _train(120), None, 1)))
    assert coached is not None
    onward = next(a for a in coached.assumptions if a.code == "onward-door")
    assert dict(onward.params) == {"source": "stop-board", "unit": None, "units": 2, "coach": 1}
    assert "of coach 1" in onward.text
    assert coached.seconds > e_free.seconds
    # A unit the train does not have: that side counts as unknown.
    none = models.aggressive.estimate(_ctx(net, TransferVehicles(None, _train(120), 3)))
    assert none is not None and all(a.code != "onward-door" for a in none.assumptions)


def test_paths_without_positions_keep_the_default() -> None:
    net, models = _models()
    vehicles = TransferVehicles(_train(120), _train(120))
    ctx = replace(
        _ctx(net, vehicles),
        from_platform_idx=net.platform_idx("b", "2"),
        to_platform_idx=net.platform_idx("b", "1"),
    )
    e = models.aggressive.estimate(ctx)
    plain = models.aggressive.estimate(replace(ctx, vehicles=None))
    assert e is not None and plain is not None
    assert e.seconds == plain.seconds and e.assumptions[0] == BEST_DOOR_ASSUMPTION


def test_required_pace_uses_the_walk_along_the_platforms() -> None:
    net, models = _models()
    vehicles = TransferVehicles(_train(120), _train(120))
    ctx = _ctx(net, vehicles)
    pace = models.aggressive.required_pace_mps(ctx, 200)
    e = models.aggressive.estimate(ctx)
    assert pace is not None and e is not None
    p = models.aggressive.parts(ctx)
    assert p is not None
    flat = p.selected.on_platform_m + e.path.horizontal_m
    assert pace == pytest.approx(flat / (200 - p.fixed - e.breakdown.vertical))


def test_unvalidated_positions() -> None:
    net, models = _models()
    model = models.aggressive
    assert model.unvalidated_positions(_ctx(net, None)) == ()
    both = TransferVehicles(_train(120), _train(120))
    assert model.unvalidated_positions(_ctx(net, both)) == ("stop-board",)
    trusted = replace(_train(120, source="ns"), agreeing=TRUSTED_ALIGN_ITEMS)
    assert model.unvalidated_positions(_ctx(net, TransferVehicles(trusted, None))) == ()
    other = replace(_ctx(net, both), to_platform_idx=net.platform_idx("w", "1"))
    assert model.unvalidated_positions(other) == ()


def test_catalog_with_vehicles() -> None:
    net = line()
    catalog = PathCatalog(net.snapshot, {"stoparea:b": station()})
    other = net.platform_idx("w", "1")
    vehicles = TransferVehicles(_train(120), None)
    assert catalog.select(net.platform_idx("b", "1"), other, RUNNING, vehicles) is None
    selected = catalog.select(
        net.platform_idx("b", "1"), net.platform_idx("b", "2"), RUNNING, vehicles
    )
    assert selected is not None and selected.inbound is not None
    assert selected.onward is None and selected.onward_unit is None
    # Not cached: the cached choice without vehicles is the default one.
    plain = catalog.select(net.platform_idx("b", "1"), net.platform_idx("b", "2"), RUNNING)
    assert plain is not None and plain.inbound is None and plain.on_platform_m == 20
