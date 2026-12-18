"""Buses in the transfer models, the search and the risk model (decisions D32 and M19).

- A change between a bus and a train, metro or tram includes the ticket gates; bus ↔ bus has
  none. The gates follow the vehicles' modes: a bus at a stop the snapshot calls a tram stop (a
  GTFS-NL stop served by tram and bus) is a bus, in the Python models and in the search.
- Without a station map, bus ↔ bus and bus ↔ tram walk at street level; bus ↔ train or metro
  use the station heuristic. Two stops count as one physical platform by the stops' own modes.
- The official-style change time to or from a bus is the mode default (180 s bus ↔ bus, 300 s
  between modes), never shorter than the relaxed walk (decision M18).
- A change onto a bus at a stop that is not a timing point has an unknown chance, with the driver
  ``bus-time-approximate``.
"""

from __future__ import annotations

import math
from dataclasses import replace
from typing import Any

import pytest

from sprinter_engine.engine import SprinterEngine
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.risk import create_risk_model
from sprinter_engine.search.needed import KIND_CONSERVATIVE, KIND_PERSONAL, NeededTables
from sprinter_engine.search.raptor import SearchSpec, Seed, search
from sprinter_engine.search.timetable import build_timetable
from sprinter_engine.testing import network
from sprinter_engine.testing.dsl import BuiltNetwork, PlatformRef
from sprinter_engine.transfer import create_transfer_models
from sprinter_engine.transfer.conservative import ConservativeModel
from sprinter_engine.transfer.constants import (
    GATE_S,
    GATED_MODES,
    GATES_ASSUMPTION,
    STREET_MODES,
)
from sprinter_engine.transfer.geometry import heuristic_path, same_physical_platform
from sprinter_engine.transfer.modes import gates_s
from sprinter_engine.transfer.personal import PersonalModel
from sprinter_engine.types import (
    MobilityProfile,
    Query,
    TimetableSnapshot,
    TransferContext,
    TransferEstimate,
    TransferLeg,
)

from .helpers import ALL_MODES, RUNNING, RUNNING_WITH_WHISTLE, close, ctx_for
from .test_engine import PUNCTUAL

MODES = ("rail", "metro", "tram", "bus", "ferry")
SHARED: PlatformRef = (None, "tram")
"""The hub's stop served by both tram and bus: a tram stop in the snapshot."""

HUB = (
    network(modes=ALL_MODES)
    .station("a", "A", ["1"])
    .station(
        "hub",
        "Hub",
        ["5", None, SHARED, ("A", "bus"), ("B", "bus"), ("5a", "tram"), ("5b", "tram")],
    )
    .station("d", "D", ["1", None, (None, "tram"), ("A", "bus")])
    .trip("IC 1", [("a", "1", "07:50"), ("hub", "5", "08:00")])
    .trip("IC 2", [("hub", "5", "08:20"), ("d", "1", "08:40")])
    .trip("MET 1", [("hub", None, "08:20"), ("d", None, "08:40")], mode="metro")
    .trip("TRAM 1", [("hub", SHARED, "08:20"), ("d", None, "08:40")], mode="tram")
    .trip("TRAM 5", [("hub", ("5b", "tram"), "08:20"), ("d", None, "08:40")], mode="tram")
    .trip("BUS 1", [("hub", "A", "08:20"), ("d", "A", "08:40")], mode="bus")
    .trip("BUS 2", [("d", "A", "07:40"), ("hub", SHARED, "08:00")], mode="bus")
    .trip("BUS 3", [("d", "A", "07:40"), ("hub", ("5a", "tram"), "08:00")], mode="bus")
    .trip("BUS 4", [("d", "A", "07:40"), ("hub", "A", "08:00")], mode="bus")
    .trip("BUS 5", [("hub", "B", "08:20"), ("d", "A", "08:40")], mode="bus")
    .build()
)
SNAP = HUB.snapshot
MODELS = create_transfer_models(SNAP)


def platform(ref: PlatformRef) -> int:
    return HUB.platform_idx("hub", ref)


def personal(
    frm: PlatformRef, to: PlatformRef, in_trip: str, out_trip: str, profile: Any = RUNNING
) -> TransferEstimate:
    e = MODELS.aggressive.estimate(
        ctx_for(
            SNAP,
            platform(frm),
            platform(to),
            HUB.trip_idx(in_trip),
            HUB.trip_idx(out_trip),
            profile,
        )
    )
    assert e is not None
    return e


def official(frm: PlatformRef, to: PlatformRef, in_trip: str, out_trip: str) -> TransferEstimate:
    e = MODELS.conservative.estimate(
        ctx_for(SNAP, platform(frm), platform(to), HUB.trip_idx(in_trip), HUB.trip_idx(out_trip))
    )
    assert e is not None
    return e


# -- ticket gates (decision M19) --------------------------------------------------------------


def test_bus_joins_the_gated_modes_and_bus_to_bus_has_no_gates() -> None:
    assert GATED_MODES == {"rail", "metro", "tram", "bus"}
    for a in MODES:
        for b in MODES:
            gated = a != b and a != "ferry" and b != "ferry"
            assert gates_s(a, b) == (GATE_S if gated else 0), (a, b)
    assert gates_s("bus", "bus") == 0
    assert gates_s("bus", "ferry") == gates_s("ferry", "bus") == 0


def test_a_change_between_a_bus_and_a_train_metro_or_tram_includes_the_gates() -> None:
    to_bus = personal("5", ("A", "bus"), "IC 1", "BUS 1", RUNNING_WITH_WHISTLE)
    assert to_bus.breakdown.gates == GATE_S and GATES_ASSUMPTION in to_bus.assumptions
    assert to_bus.breakdown.door_lead == 10  # the bus's lead, unverified
    assert "tram or bus" in GATES_ASSUMPTION.text
    from_bus = personal(("A", "bus"), "5", "BUS 4", "IC 2", RUNNING_WITH_WHISTLE)
    assert (from_bus.breakdown.gates, from_bus.breakdown.door_lead) == (GATE_S, 20)
    assert personal(("A", "bus"), None, "BUS 4", "MET 1").breakdown.gates == GATE_S
    assert personal(("A", "bus"), SHARED, "BUS 4", "TRAM 1").breakdown.gates == GATE_S
    bus_bus = personal(("A", "bus"), ("B", "bus"), "BUS 4", "BUS 5")
    assert bus_bus.breakdown.gates == 0 and GATES_ASSUMPTION not in bus_bus.assumptions
    # The official-style time keeps everything in the reserve.
    assert official("5", ("A", "bus"), "IC 1", "BUS 1").breakdown.gates == 0


def test_gates_follow_the_vehicles_at_a_stop_shared_by_tram_and_bus() -> None:
    shared = SNAP.platforms[platform(SHARED)]
    assert shared.mode == "tram"
    # A bus arrives and a tram leaves from the same stop: bus ↔ tram, so the gates count.
    bus_to_tram = personal(SHARED, SHARED, "BUS 2", "TRAM 1")
    assert bus_to_tram.breakdown.gates == GATE_S
    assert bus_to_tram.path.horizontal_m == 10  # one physical platform
    assert personal(SHARED, SHARED, "TRAM 1", "BUS 2").breakdown.gates == GATE_S
    # From the bus at the shared stop to a bus at a bus stop: bus ↔ bus, no gates, street level.
    bus_to_bus = personal(SHARED, ("A", "bus"), "BUS 2", "BUS 1")
    assert bus_to_bus.breakdown.gates == 0
    assert (bus_to_bus.path.horizontal_m, bus_to_bus.path.stairs_up_rise_m) == (30, 0)
    # A bus at tram stop 5a and a tram at tram stop 5b use one physical platform.
    five_a, five_b = platform(("5a", "tram")), platform(("5b", "tram"))
    assert same_physical_platform(five_a, five_b, SNAP.platforms[five_a], SNAP.platforms[five_b])
    across = personal(("5a", "tram"), ("5b", "tram"), "BUS 3", "TRAM 5")
    assert (across.path.horizontal_m, across.breakdown.gates) == (10, GATE_S)
    # Rail platform 5 and tram stop 5a are not.
    rail = platform("5")
    assert not same_physical_platform(rail, five_a, SNAP.platforms[rail], SNAP.platforms[five_a])


# -- the heuristic without a station map ------------------------------------------------------


def _placed(metres_east: float) -> TimetableSnapshot:
    """The hub with its bus stop B ``metres_east`` east of every other stop."""
    lon_per_m = 1 / (111_320 * math.cos(math.radians(52.01)))
    b = platform(("B", "bus"))
    return replace(
        SNAP,
        platforms=tuple(
            replace(p, lat=52.01, lon=5 + (metres_east * lon_per_m if i == b else 0))
            for i, p in enumerate(SNAP.platforms)
        ),
    )


def test_bus_and_tram_stops_walk_at_street_level_and_rail_or_metro_by_the_station_rule() -> None:
    assert STREET_MODES == {"tram", "bus"}
    placed = _placed(40)
    b = platform(("B", "bus"))

    def walk(other: PlatformRef) -> tuple[float, float, float]:
        o = platform(other)
        p = heuristic_path(o, b, placed.platforms[o], placed.platforms[b])
        return round(p.horizontal_m), p.stairs_up_rise_m, p.stairs_down_rise_m

    assert walk(("A", "bus")) == (60, 0, 0)
    assert walk(SHARED) == (60, 0, 0)
    assert walk(("5a", "tram")) == (60, 0, 0)
    assert walk("5") == (200, 8, 8)
    assert walk(None) == (200, 8, 8)


# -- official-style change times (decisions M18 and M19) --------------------------------------


def test_official_style_times_to_and_from_a_bus() -> None:
    bus_bus = official(("A", "bus"), ("B", "bus"), "BUS 4", "BUS 5")
    assert bus_bus.seconds == 180
    assert (bus_bus.assumptions[0].code, bus_bus.assumptions[0].params) == (
        "official.default-for-mode",
        {"seconds": 180, "mode": "bus"},
    )
    to_rail = official(("A", "bus"), "5", "BUS 4", "IC 2")
    assert to_rail.seconds == 300
    assert to_rail.assumptions[0].code == "official.default-between-modes"
    assert to_rail.assumptions[0].params == {"seconds": 300, "fromMode": "bus", "toMode": "rail"}
    # Bus stops beyond the heuristic's 1,000 m: the relaxed walk is longer than 180 s.
    far = _placed(1100)
    model = create_transfer_models(far).conservative
    assert isinstance(model, ConservativeModel)
    a, b = platform(("A", "bus")), platform(("B", "bus"))
    ctx = ctx_for(far, a, b, HUB.trip_idx("BUS 4"), HUB.trip_idx("BUS 5"))
    floored = model.estimate(ctx)
    assert floored is not None and floored.assumptions[0].code == "official.relaxed-floor"
    assert floored.seconds == model.floor_s(a, b, "bus", "bus") > 180
    # 20 s off + 1,500 m at 1.3 m/s from the best door + the bus's 10 s lead + 10 s reserve.
    assert close(floored.seconds, 20 + (20 + 1500) / 1.3 + 10 + 10, 6)


# -- the search agrees with the Python models -------------------------------------------------


def _hms(seconds: int) -> str:
    return f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"


@pytest.mark.parametrize(
    ("kind", "profile"),
    [(KIND_PERSONAL, RUNNING), (KIND_PERSONAL, RUNNING_WITH_WHISTLE), (KIND_CONSERVATIVE, RUNNING)],
    ids=["personal", "personal-whistle", "conservative"],
)
@pytest.mark.parametrize(
    ("in_mode", "out_mode", "frm", "to"),
    [
        ("bus", "tram", SHARED, SHARED),
        ("tram", "bus", SHARED, SHARED),
        ("bus", "bus", SHARED, ("A", "bus")),
        ("bus", "rail", SHARED, "5"),
        ("rail", "bus", "5", SHARED),
    ],
)
def test_the_search_needs_as_long_as_the_models_at_a_shared_stop(
    kind: int,
    profile: MobilityProfile,
    in_mode: str,
    out_mode: str,
    frm: PlatformRef,
    to: PlatformRef,
) -> None:
    """The search reads gates and door leads by the trips' modes, as the Python models do: a
    bus at the shared tram stop is a bus. An onward trip that leaves when the model says is
    boarded, one a second earlier is not."""
    arrival = 8 * 3600

    ends = ["1", ("A", "bus"), ("A", "tram")]
    start = "1" if in_mode == "rail" else "A"
    end = "1" if out_mode == "rail" else "A"

    def build(departure: int) -> BuiltNetwork:
        return (
            network(modes=ALL_MODES)
            .station("o", "Origin", ends)
            .station("hub", "Hub", ["5", SHARED, ("A", "bus")])
            .station("d", "Destination", ends)
            .trip("IN 1", [("o", start, "07:40"), ("hub", frm, _hms(arrival))], mode=in_mode)
            .trip("OUT 1", [("hub", to, _hms(departure - 1)), ("d", end, "09:00")], mode=out_mode)
            .trip("OUT 2", [("hub", to, _hms(departure)), ("d", end, "09:01")], mode=out_mode)
            .build()
        )

    probe = build(arrival + 1200)
    snap = probe.snapshot
    models = create_transfer_models(snap)
    f, t = probe.platform_idx("hub", frm), probe.platform_idx("hub", to)
    ctx = TransferContext(
        snap.platforms[f].complex_idx,
        f,
        t,
        profile,
        probe.time(_hms(arrival)),
        probe.trip_idx("IN 1"),
        probe.trip_idx("OUT 2"),
    )
    model = models.aggressive if kind == KIND_PERSONAL else models.conservative
    estimate = model.estimate(ctx)
    assert estimate is not None
    if kind == KIND_PERSONAL:
        assert estimate.breakdown.gates == gates_s(in_mode, out_mode)
    net = build(arrival + math.ceil(estimate.seconds))
    snap = net.snapshot
    models = create_transfer_models(snap)
    assert isinstance(models.aggressive, PersonalModel)
    assert isinstance(models.conservative, ConservativeModel)
    tables = NeededTables(snap, models.aggressive, models.conservative)
    arrays = tables.arrays(kind, profile)
    tt = build_timetable(snap, {trip.id: i for i, trip in enumerate(snap.trips)})
    out = search(
        tt.a,
        arrays,
        len(snap.complexes),
        SearchSpec(use_band=False, max_trips=1, target_complex=2),
        [Seed(f, net.time(_hms(arrival)), net.trip_idx("IN 1"), True)],
    )
    boarded = [int(out.state.lab_trip[found.idx]) for found in out.found]
    assert boarded == [net.trip_idx("OUT 2")]


# -- risk: an onward bus at a stop that is not a timing point (decision D32) ------------------


def _changes(approximate: tuple[str, ...]) -> list[TransferLeg]:
    net = (
        network(modes=ALL_MODES)
        .station("a", "A", ["1"])
        .station("hub", "Hub", ["5", ("A", "bus")])
        .station("d", "D", [("A", "bus")])
        .trip("IC 1", [("a", "1", "07:50"), ("hub", "5", "08:00")])
        .trip(
            "BUS 7",
            [("hub", "A", "08:03"), ("d", "A", "08:20")],
            mode="bus",
            approximate=approximate,
        )
        .trip("BUS 8", [("hub", "A", "08:33"), ("d", "A", "08:50")], mode="bus")
        .walk("hub", "5", ("A", "bus"), horizontal_m=120, geometry="osm")
        .build()
    )
    snap = net.snapshot
    engine = SprinterEngine(
        snap, create_transfer_models(snap, net.stations), create_risk_model(snap, PUNCTUAL)
    )
    query = Query("stoparea:a", "stoparea:d", net.time("07:50"), 0, DEFAULT_PROFILES["running"], 3)
    result = engine.search(query)
    legs = [
        leg
        for it in result.aggressive
        for leg in it.legs
        if isinstance(leg, TransferLeg) and leg.onward_trip_idx == net.trip_idx("BUS 7")
    ]
    assert legs
    return legs


def test_a_change_onto_a_bus_at_an_estimated_time_has_an_unknown_chance() -> None:
    timed = _changes(())[0]
    assert timed.risk.p_make is not None
    assert "bus-time-approximate" not in [d.code for d in timed.risk.drivers]
    approximate = _changes(("hub",))[0]
    assert (approximate.risk.p_make, approximate.risk.band) == (None, "unknown")
    first = approximate.risk.drivers[0]
    assert (first.kind, first.code, first.params) == (
        "bus-time-approximate",
        "bus-time-approximate",
        {},
    )
    assert first.detail == (
        "the bus's time at this stop is an estimate: it may leave early, so the chance is not "
        "estimated"
    )
    # Only the boarding stop counts: the bus's estimated time where you leave it does not.
    assert _changes(("d",))[0].risk.p_make is not None
