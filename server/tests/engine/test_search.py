"""Search tests: slack bands, Pareto filtering, patterns, McRAPTOR criteria and options."""

from __future__ import annotations

import math
from dataclasses import replace
from typing import Any

import pytest

from sprinter_contracts.realtime import RealtimeOverlay
from sprinter_engine.engine import SprinterEngine
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.risk import create_risk_model
from sprinter_engine.search.journey import Journey, dominates, pareto
from sprinter_engine.search.needed import KIND_CONSERVATIVE, KIND_PERSONAL, NeededTables
from sprinter_engine.search.raptor import SearchSpec, Seed, search, slack_band
from sprinter_engine.search.timetable import build_timetable
from sprinter_engine.testing import network
from sprinter_engine.testing.dsl import BuiltNetwork
from sprinter_engine.transfer import create_transfer_models
from sprinter_engine.transfer.conservative import ConservativeModel
from sprinter_engine.transfer.constants import GATE_S
from sprinter_engine.transfer.modes import door_lead_s, gates_s
from sprinter_engine.transfer.personal import PersonalModel
from sprinter_engine.types import MobilityProfile, Query, TransferContext

from .helpers import ALL_MODES, RUNNING, RUNNING_WITH_WHISTLE


def j(dep: float, arr: float, transfers: int, band: int = 0) -> Journey:
    return Journey((), dep, arr, transfers, band)


def test_slack_bands_use_120_60_30_s() -> None:
    assert [slack_band(s) for s in (200, 120, 119, 60, 59, 30, 29, 0)] == [0, 0, 1, 1, 2, 2, 3, 3]


def test_pareto_keeps_later_departures_earlier_arrivals_fewer_transfers_better_bands() -> None:
    assert dominates(j(10, 50, 1), j(5, 50, 1), False)
    assert not dominates(j(10, 50, 1, 3), j(10, 50, 1, 0), True)
    assert dominates(j(10, 50, 1, 3), j(10, 50, 1, 0), False)
    kept = pareto([j(5, 50, 1), j(10, 50, 1), j(10, 45, 2), j(10, 50, 1), j(10, 60, 0)], False)
    assert kept == [j(10, 45, 2), j(10, 50, 1), j(10, 60, 0)]


def test_splits_overtaking_trips_into_patterns_and_drops_cancelled_ones() -> None:
    net = (
        network()
        .station("a", "A", ["1"])
        .station("b", "B", ["1"])
        .trip("SPR 1", [("a", "1", "08:00"), ("b", "1", "08:40")])
        .trip("IC 2", [("a", "1", "08:05"), ("b", "1", "08:30")])
        .trip("SPR 3", [("a", "1", "08:30"), ("b", "1", "09:10")])
        .build()
    )
    index = {t.id: i for i, t in enumerate(net.snapshot.trips)}
    tt = build_timetable(net.snapshot, index)
    assert tt.pattern_count == 2
    a = tt.a
    patterns = [list(a.pat_trips[a.pat_trip_start[p] : a.pat_trip_start[p + 1]]) for p in range(2)]
    assert patterns == [[0, 2], [1]]
    cancelled = build_timetable(
        net.snapshot,
        index,
        RealtimeOverlay.model_validate(
            {
                "format_version": 1,
                "as_of": 0,
                "snapshot_id": "dsl",
                "sources": [],
                "trips": [{"trip_id": net.snapshot.trips[1].id, "cancelled": True, "stops": []}],
            }
        ),
    )
    assert cancelled.pattern_count == 1
    assert cancelled.overlay is not None


def test_keeps_trips_with_different_boarding_or_alighting_types_in_different_patterns() -> None:
    """Same stops and platforms; at b, SPR 1 has pickup type 2 and SPR 2 drop-off type 1."""
    net = (
        network()
        .station("a", "A", ["1"])
        .station("b", "B", ["1"])
        .station("c", "C", ["1"])
        .trip("SPR 1", [("a", "1", "08:00"), ("b", "1", "08:10"), ("c", "1", "08:20")])
        .trip("SPR 2", [("a", "1", "08:30"), ("b", "1", "08:40"), ("c", "1", "08:50")])
        .build()
    )
    ev = net.snapshot.events
    pickup, drop = ev.pickup.copy(), ev.drop_off.copy()
    pickup[net.snapshot.trips[net.trip_idx("SPR 1")].first_event + 1] = 2
    drop[net.snapshot.trips[net.trip_idx("SPR 2")].first_event + 1] = 1
    snapshot = replace(net.snapshot, events=replace(ev, pickup=pickup, drop_off=drop))
    tt = build_timetable(snapshot, {t.id: i for i, t in enumerate(snapshot.trips)})
    assert tt.pattern_count == 2


def test_handles_a_complex_without_platforms() -> None:
    net = (
        network()
        .station("a", "A", ["1"])
        .station("empty", "Empty", [])
        .station("b", "B", ["1"])
        .trip("X 1", [("a", "1", "08:00"), ("b", "1", "08:10")])
        .build()
    )
    engine = SprinterEngine(
        net.snapshot, create_transfer_models(net.snapshot), create_risk_model(net.snapshot)
    )
    r = engine.search(
        Query(
            "stoparea:empty", "stoparea:b", net.time("07:00"), 3600, DEFAULT_PROFILES["running"], 2
        )
    )
    assert (*r.baseline, *r.aggressive) == ()


def _criteria_net(rule_type: int | None = None) -> BuiltNetwork:
    b = (
        network()
        .station("a", "A", ["1"])
        .station("hub", "Hub", ["5", "14"])
        .station("b", "B", ["1"])
        .trip("IC 1", [("a", "1", "07:59"), ("hub", "5", "08:03")])
        .trip("IC 2", [("hub", "14", "08:05"), ("b", "1", "08:40")])
        .trip("IC 3", [("hub", "14", "08:20"), ("b", "1", "08:55")])
    )
    if rule_type is not None:
        b = b.rule("hub", "5", "14", rule_type, min_s=60 if rule_type == 2 else None)  # type: ignore[arg-type]
    return b.build()


def test_keeps_a_later_more_comfortable_connection_when_the_band_is_a_criterion() -> None:
    net = _criteria_net()
    engine = SprinterEngine(
        net.snapshot, create_transfer_models(net.snapshot), create_risk_model(net.snapshot)
    )
    plan = engine.plan(
        Query("stoparea:a", "stoparea:b", net.time("07:59"), 0, DEFAULT_PROFILES["running"], 1)
    )
    assert [(x.arr, x.band) for x in plan.pass2] == [(net.time("08:40"), 2), (net.time("08:55"), 0)]
    assert [x.arr for x in plan.pass1] == [net.time("08:55")]


def test_stops_after_the_ride_limit_and_honours_excluded_and_first_round_trips() -> None:
    """The search starts at hub platform 5 with the conservative change times. A type-2 rule
    from 5 to 14 that names no trip sets that change to 60 s; a type-3 rule forbids it."""

    def run(net: BuiltNetwork, **over: object) -> list[int]:
        tt = build_timetable(net.snapshot, {t.id: i for i, t in enumerate(net.snapshot.trips)})
        models = create_transfer_models(net.snapshot)
        assert isinstance(models.aggressive, PersonalModel)
        assert isinstance(models.conservative, ConservativeModel)
        arrays = NeededTables(net.snapshot, models.aggressive, models.conservative).arrays(
            KIND_CONSERVATIVE, DEFAULT_PROFILES["running"]
        )
        spec = replace(
            SearchSpec(use_band=True, max_trips=2, target_complex=2, skip_complexes=(1,)), **over
        )
        out = search(
            tt.a,
            arrays,
            len(net.snapshot.complexes),
            spec,
            [Seed(net.platform_idx("hub", "5"), net.time("08:03"), 0, True)],
        )
        return [int(out.state.lab_trip[f.idx]) for f in out.found]

    sixty = _criteria_net(2)
    assert run(sixty) == [1, 2]
    assert run(sixty, use_band=False) == [1]
    assert run(sixty, use_band=False, exclude_trips=(1,)) == [2]
    assert run(sixty, first_round_trips=(2,)) == [2]
    assert run(_criteria_net(3)) == []
    assert run(sixty, max_trips=0) == []


MODES = ("rail", "metro", "tram", "bus", "ferry")


def _hms(seconds: int) -> str:
    return f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"


@pytest.mark.parametrize(
    ("kind", "profile", "walk_m", "standard_s"),
    [
        (KIND_PERSONAL, RUNNING, 60, None),
        (KIND_PERSONAL, RUNNING_WITH_WHISTLE, 60, None),
        (KIND_CONSERVATIVE, RUNNING, 60, None),
        (KIND_CONSERVATIVE, RUNNING, 400, None),
        (KIND_CONSERVATIVE, RUNNING, 400, 240),
    ],
    ids=[
        "personal",
        "personal-whistle",
        "conservative-short",
        "conservative-floor",
        "conservative-station-time",
    ],
)
def test_the_search_needs_as_long_as_the_models_for_every_pair_of_modes(
    kind: int, profile: MobilityProfile, walk_m: float, standard_s: int | None
) -> None:
    """For every inbound and onward mode the kernel needs exactly as long as the Python model:
    the personal model's ticket gates (``NeededTables.gates``: between two different modes of
    train, metro, tram and bus, decisions M7, M16 and M19) and door lead, and the conservative
    model's defaults with the floor of decision M18 (a 400 m walk takes the relaxed profile
    longer than any default; an NS station time is kept). An onward trip that leaves when the
    model says is boarded, one a second earlier is not."""
    arrival = 8 * 3600 + 10 * 60
    gated = {"rail", "metro", "tram", "bus"}
    for in_mode in MODES:
        for out_mode in MODES:
            expected_gates = GATE_S if in_mode != out_mode and {in_mode, out_mode} <= gated else 0
            assert gates_s(in_mode, out_mode) == expected_gates, (in_mode, out_mode)

            def build(departure: int, in_mode: str = in_mode, out_mode: str = out_mode) -> Any:
                return (
                    network(modes=ALL_MODES)
                    .station("o", "Origin", [("1", in_mode)])
                    .station(
                        "hub",
                        "Hub",
                        [("1", in_mode), ("2", out_mode)],
                        standard_change_s=standard_s,
                    )
                    .station("d", "Destination", [("1", out_mode)])
                    .trip("IN 1", [("o", "1", "08:00"), ("hub", "1", _hms(arrival))], mode=in_mode)
                    .trip(
                        "OUT 1",
                        [("hub", "2", _hms(departure - 1)), ("d", "1", "09:00")],
                        mode=out_mode,
                    )
                    .trip(
                        "OUT 2", [("hub", "2", _hms(departure)), ("d", "1", "09:01")], mode=out_mode
                    )
                    .walk(
                        "hub", ("1", in_mode), ("2", out_mode), horizontal_m=walk_m, geometry="osm"
                    )
                    .build()
                )

            probe = build(arrival + 1200)
            snap = probe.snapshot
            models = create_transfer_models(snap, probe.stations)
            assert isinstance(models.aggressive, PersonalModel)
            frm, to = (
                probe.platform_idx("hub", ("1", in_mode)),
                probe.platform_idx("hub", ("2", out_mode)),
            )
            ctx = TransferContext(
                snap.platforms[frm].complex_idx, frm, to, profile, probe.time(_hms(arrival)), 0, 2
            )
            if kind == KIND_PERSONAL:
                estimate = models.aggressive.estimate(ctx)
                assert estimate is not None
                assert estimate.breakdown.gates == gates_s(in_mode, out_mode)
                assert estimate.breakdown.door_lead == (
                    door_lead_s(ALL_MODES, out_mode) if profile.respect_door_close_lead else 0
                )
            else:
                estimate = models.conservative.estimate(ctx)
                assert estimate is not None
                floor = isinstance(models.conservative, ConservativeModel) and (
                    estimate.assumptions[0].code == "official.relaxed-floor"
                )
                station = standard_s is not None and in_mode == out_mode == "rail"
                assert floor == (walk_m == 400 and not station), (in_mode, out_mode)
            net = build(arrival + math.ceil(estimate.seconds))
            assert net.stations == probe.stations
            snap = net.snapshot
            models = create_transfer_models(snap, net.stations)
            assert isinstance(models.aggressive, PersonalModel)
            assert isinstance(models.conservative, ConservativeModel)
            tables = NeededTables(snap, models.aggressive, models.conservative)
            arrays = tables.arrays(kind, profile)
            in_id = int(arrays.trip_mode[net.trip_idx("IN 1")])
            out_id = int(arrays.trip_mode[net.trip_idx("OUT 2")])
            assert arrays.gates[in_id, out_id] == expected_gates, (in_mode, out_mode)
            tt = build_timetable(snap, {t.id: i for i, t in enumerate(snap.trips)})
            out = search(
                tt.a,
                arrays,
                len(snap.complexes),
                SearchSpec(use_band=False, max_trips=1, target_complex=2),
                [Seed(frm, net.time(_hms(arrival)), net.trip_idx("IN 1"), True)],
            )
            boarded = [int(out.state.lab_trip[f.idx]) for f in out.found]
            assert boarded == [net.trip_idx("OUT 2")], (in_mode, out_mode)
