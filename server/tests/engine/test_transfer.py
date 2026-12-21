"""Transfer model tests: geometry, paths, modes, calibration, rules, both models, input checks."""

from __future__ import annotations

import math
from dataclasses import replace
from typing import Any

import pytest

from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.testing import TEST_MODE_CONFIG, network
from sprinter_engine.testing.dsl import PlatformRef
from sprinter_engine.transfer import (
    TransferInputError,
    TransferModels,
    create_transfer_models,
    needed_seconds_of,
    validate_calibration,
    validate_modes,
    validate_profile,
)
from sprinter_engine.transfer.calibration import (
    PairCalibration,
    calibrated_pairs,
    pair_calibration,
    pair_outcomes,
)
from sprinter_engine.transfer.conservative import FLOOR_PROFILE, ConservativeModel
from sprinter_engine.transfer.constants import (
    ESCALATOR_BELT_MPS,
    ESCALATOR_ENTRY_S,
    GATE_S,
    GATES_ASSUMPTION,
    HEURISTIC_ASSUMPTION,
    HEURISTIC_MAX_STRAIGHT_M,
    LIFT_ASSUMPTION,
    LIFT_COST_S,
)
from sprinter_engine.transfer.geometry import (
    base_number,
    distance_m,
    has_position,
    heuristic_path,
    same_physical_platform,
    straight_m,
)
from sprinter_engine.transfer.modes import (
    default_change_s,
    describe_default_change,
    door_lead_s,
    gates_s,
    trip_mode,
)
from sprinter_engine.transfer.paths import PathCatalog, pair_layout, path_times
from sprinter_engine.transfer.personal import PersonalModel
from sprinter_engine.transfer.rules import ChangeRuleIndex, describe_rule
from sprinter_engine.types import (
    Assumption,
    CalibrationState,
    ChangeRule,
    EscalatorUse,
    LearnedCorrection,
    MobilityProfile,
    PairCalibrationEntry,
    PersonalCalibration,
    Platform,
    TransferContext,
    TransferEstimate,
)

from .helpers import (
    ALL_MODES,
    RUNNING,
    RUNNING_WITH_WHISTLE,
    artefact,
    close,
    ctx_for,
    path,
    rotterdam,
)


def _sum(e: TransferEstimate) -> float:
    b = e.breakdown
    return (
        b.alight
        + b.on_platform
        + b.horizontal
        + b.vertical
        + b.gates
        + b.door_lead
        + b.reserve
        + b.calibration
    )


# -- geometry ---------------------------------------------------------------------------------


def test_measures_great_circle_distance() -> None:
    assert distance_m(52, 5, 52, 5) == 0
    assert close(distance_m(52, 5, 53, 5), 111195, -1)
    assert close(distance_m(51.9248, 4.46864, 51.92544, 4.46833), 74, 0)


def test_reads_the_base_number_of_a_platform_code() -> None:
    assert base_number("5a") == "5"
    assert base_number("14") == "14"
    assert base_number("1-2") == "1"
    assert base_number("a") is None
    assert base_number(None) is None


def test_uses_the_heuristic_table() -> None:
    net, snapshot = rotterdam()

    def p(code: str | None) -> int:
        return net.platform_idx("rtd", code)

    def at(i: int):  # type: ignore[no-untyped-def]
        return snapshot.platforms[i]

    same = heuristic_path(p("6"), p("6"), at(p("6")), at(p("6")))
    assert (same.horizontal_m, same.stairs_up_rise_m, same.stairs_down_rise_m) == (10, 0, 0)
    assert same.geometry == "heuristic"
    assert same_physical_platform(p("5a"), p("5b"), at(p("5a")), at(p("5b")))
    assert heuristic_path(p("5a"), p("5b"), at(p("5a")), at(p("5b"))).horizontal_m == 10
    rail = heuristic_path(p("6"), p("14"), at(p("6")), at(p("14")))
    assert (rail.horizontal_m, rail.stairs_up_rise_m, rail.stairs_down_rise_m) == (150, 6, 6)
    to_metro = heuristic_path(p("6"), p(None), at(p("6")), at(p(None)))
    assert (to_metro.horizontal_m, to_metro.stairs_up_rise_m) == (200, 8)
    assert to_metro.stairs_down_rise_m == 8
    far = replace(at(p("14")), lat=at(p("14")).lat + 0.001)
    assert heuristic_path(p("6"), p("14"), at(p("6")), far).horizontal_m > 150
    m1 = net.platform_idx("mt", None)
    m2 = m1 + 1
    assert not same_physical_platform(m1, m2, at(m1), at(m2))
    assert heuristic_path(m1, m2, at(m1), at(m2)).horizontal_m == 200


def test_caps_the_heuristic_distance_and_ignores_unusable_positions() -> None:
    """A platform at 0, 0 (GTFS-NL gives some foreign platforms that) or with a non-finite
    position counts as 0 m away, so the rule's minimum applies; any other straight line counts
    at most ``HEURISTIC_MAX_STRAIGHT_M``. The conservative floor (M18) follows: an Osnabrück-like
    pair keeps its 180 s default."""
    net = (
        network()
        .station("os", "Osnabrück Hbf", ["12", "13", "14"], iff_code="osn")
        .station("o", "O", ["1"])
        .trip("IC 1", [("o", "1", "08:00"), ("os", "12", "08:30")])
        .trip("IC 2", [("os", "13", "08:33"), ("o", "1", "09:00")])
        .build()
    )
    twelve, thirteen, fourteen = (net.platform_idx("os", c) for c in ("12", "13", "14"))
    platforms = list(net.snapshot.platforms)
    platforms[thirteen] = replace(platforms[thirteen], lat=0.0, lon=0.0)
    platforms[fourteen] = replace(platforms[fourteen], lat=platforms[twelve].lat + 0.1)  # 11 km
    snapshot = replace(net.snapshot, platforms=tuple(platforms))
    at = snapshot.platforms
    assert not has_position(at[thirteen]) and has_position(at[twelve])
    assert not has_position(replace(at[twelve], lat=math.nan))
    assert not has_position(replace(at[twelve], lon=181.0))
    assert straight_m(at[twelve], at[thirteen]) == 0
    unknown = heuristic_path(twelve, thirteen, at[twelve], at[thirteen])
    assert unknown.horizontal_m == 150  # the rail minimum
    far = heuristic_path(twelve, fourteen, at[twelve], at[fourteen])
    assert straight_m(at[twelve], at[fourteen]) == HEURISTIC_MAX_STRAIGHT_M == 1000
    assert far.horizontal_m == 1.5 * HEURISTIC_MAX_STRAIGHT_M
    models = create_transfer_models(snapshot)
    ctx = ctx_for(snapshot, twelve, thirteen, 0, 1)
    floor = 20 + 20 / 1.3 + 150 / 1.3 + 6 / 0.25 + 6 / 0.3 + 20 + 10
    assert close(models.conservative.needed_seconds(ctx), floor, 9)  # type: ignore[attr-defined]
    assert floor < 230
    capped = models.conservative.needed_seconds(ctx_for(snapshot, twelve, fourteen, 0, 1))  # type: ignore[attr-defined]
    assert capped < 20 + 20 / 1.3 + 1500 / 1.3 + 6 / 0.25 + 6 / 0.3 + 20 + 10 + 1e-9


def test_uses_the_street_heuristic_between_tram_stops_only() -> None:
    """Decision M16: tram ↔ tram at street level; train or metro ↔ tram keeps the station
    heuristic, also when a rail platform and a tram stop share a code."""
    net = (
        network(modes=ALL_MODES)
        .station(
            "hs",
            "Den Haag HS",
            ["1", None, ("1", "tram"), ("1a", "tram"), ("2", "tram"), ("A", "tram")],
        )
        .station("st", "Street", [(None, "tram"), ("B", "tram")])
        .build()
    )
    snapshot = net.snapshot

    def p(station: str, ref: PlatformRef) -> tuple[int, Platform]:
        i = net.platform_idx(station, ref)
        return i, snapshot.platforms[i]

    def rule(a: tuple[int, Platform], b: tuple[int, Platform]) -> tuple[float, float, float]:
        h = heuristic_path(a[0], b[0], a[1], b[1])
        return (h.horizontal_m, h.stairs_up_rise_m, h.stairs_down_rise_m)

    rail, metro = p("hs", "1"), p("hs", None)
    t1, t1a = p("hs", ("1", "tram")), p("hs", ("1a", "tram"))
    t2, ta = p("hs", ("2", "tram")), p("hs", ("A", "tram"))
    assert [x[1].mode for x in (rail, metro, t1, t1a, t2, ta)] == [
        "rail", "metro", "tram", "tram", "tram", "tram",
    ]  # fmt: skip
    assert rule(t1, t2) == (30, 0, 0)
    assert rule(ta, t1) == (30, 0, 0)
    assert rule(p("st", (None, "tram")), p("st", ("B", "tram"))) == (30, 0, 0)
    assert rule(t1, t1a) == (10, 0, 0)  # one physical platform
    assert rule(rail, t1) == (200, 8, 8)
    assert rule(t1, rail) == (200, 8, 8)
    assert not same_physical_platform(rail[0], t1[0], rail[1], t1[1])
    assert rule(metro, ta) == (200, 8, 8)
    far = (t2[0], replace(t2[1], lat=t2[1].lat + 0.001))
    assert close(rule(t1, far)[0], 1.5 * distance_m(t1[1].lat, 5, far[1].lat, 5), 9)
    assert rule(t1, far)[0] > 150


# -- path times -------------------------------------------------------------------------------


def test_path_times_add_flat_stairs_escalators_and_lifts() -> None:
    p = path(
        horizontal_m=64,
        stairs_up_rise_m=5.5,
        stairs_down_rise_m=6,
        escalators=[{"direction": "up", "length_m": 15, "rise_m": 6}],
        lifts=1,
    )
    horizontal, vertical = path_times(p, RUNNING)
    assert close(horizontal, 20, 2)
    assert close(
        vertical, 10 + 10 + ESCALATOR_ENTRY_S + 15 / (ESCALATOR_BELT_MPS + 1.0) + LIFT_COST_S, 2
    )


def test_standing_escalator_users_get_only_the_belt_speed() -> None:
    p = path(horizontal_m=0, escalators=[{"direction": "down", "length_m": 10, "rise_m": 4}])
    horizontal, vertical = path_times(p, DEFAULT_PROFILES["relaxed"])
    assert close(vertical, 3 + 10 / 0.5, 2)
    assert horizontal == 0


def test_never_divides_zero_distance_by_a_zero_speed() -> None:
    still = replace(RUNNING, flat_pace_mps=0, stair_up_mps=0, stair_down_mps=0)
    assert path_times(path(horizontal_m=0), still) == (0, 0)


# -- path catalog -----------------------------------------------------------------------------


def test_catalog_falls_back_to_the_heuristic_and_rejects_pairs_across_complexes() -> None:
    net, snapshot = rotterdam()
    catalog = PathCatalog(snapshot, {})
    pair = catalog.pair(net.platform_idx("rtd", "6"), net.platform_idx("rtd", "14"))
    assert pair is not None
    assert (pair.on_platform_m, pair.complex_idx) == (20, 0)
    assert pair.paths[0].geometry == "heuristic"
    assert catalog.pair(net.platform_idx("rtd", "6"), net.platform_idx("rtd", "14")) is pair
    assert catalog.pair(net.platform_idx("rtd", "6"), net.platform_idx("sdm", "1")) is None
    assert catalog.pair(-1, 0) is None
    assert catalog.pair(0, 9999) is None


def test_catalog_uses_artefact_paths_the_fastest_per_profile_and_lifts_last() -> None:
    net, snapshot = rotterdam()
    stairs = path(horizontal_m=60, stairs_down_rise_m=6, stairs_up_rise_m=6)
    long_flat = path(horizontal_m=160)
    lift = path(horizontal_m=10, lifts=1)
    stations = {
        "stoparea:rtd": artefact(
            "stoparea:rtd",
            [
                {
                    "from_platform_id": "rtd-6",
                    "to_platform_id": "rtd-14",
                    "paths": [stairs, long_flat, lift],
                },
                {"from_platform_id": "rtd-14", "to_platform_id": "rtd-6", "paths": [lift]},
            ],
        )
    }
    catalog = PathCatalog(snapshot, stations)
    six = net.platform_idx("rtd", "6")
    fourteen = net.platform_idx("rtd", "14")
    pair = catalog.pair(six, fourteen)
    assert pair is not None and pair.paths == (stairs, long_flat)
    assert pair.on_platform_m == 30
    back = catalog.pair(fourteen, six)
    assert back is not None and back.paths == (lift,)
    selected = catalog.select(six, fourteen, RUNNING)
    assert selected is not None and selected.path is stairs
    slow_stairs = replace(RUNNING, stair_up_mps=0.05, stair_down_mps=0.05)
    slow = catalog.select(six, fourteen, slow_stairs)
    assert slow is not None and slow.path is long_flat
    assert catalog.select(six, fourteen, RUNNING) is catalog.select(six, fourteen, RUNNING)
    to_metro = catalog.pair(six, net.platform_idx("rtd", None))
    assert to_metro is not None and to_metro.paths[0].geometry == "heuristic"
    assert to_metro.on_platform_m == 30
    assert catalog.select(six, net.platform_idx("sdm", "1"), RUNNING) is None


def _movement_by_select(catalog: PathCatalog, snapshot: Any, profile: MobilityProfile) -> Any:
    """The movement table as ``select`` gives it, pair by pair (``pair_layout`` ids)."""
    import numpy as np

    layout = pair_layout(snapshot)
    out = np.full(layout.pair_count, np.nan)
    for a, pa in enumerate(snapshot.platforms):
        for b, pb in enumerate(snapshot.platforms):
            if pa.complex_idx != pb.complex_idx:
                continue
            sel = catalog.select(a, b, profile)
            assert sel is not None
            size = int(layout.complex_size[pa.complex_idx])
            pair = int(layout.pair_base[pa.complex_idx]) + int(
                layout.local_idx[a] * size + layout.local_idx[b]
            )
            out[pair] = sel.on_platform_s + sel.horizontal_s + sel.vertical_s
    return out


def test_the_movement_table_is_select_for_every_pair_number_for_number() -> None:
    """Artefact paths with stairs, escalators (several, in order), a lift, a tie between two
    candidates (the first wins), and heuristic pairs; profiles that stand or walk on
    escalators."""
    import numpy as np

    _, snapshot = rotterdam()
    two_escalators = path(
        horizontal_m=40.3,
        escalators=[
            {"direction": "up", "length_m": 15.7, "rise_m": 6},
            {"direction": "down", "length_m": 9.1, "rise_m": 4},
        ],
    )
    tie_a = path(horizontal_m=70, stairs_up_rise_m=3)
    tie_b = path(horizontal_m=70, stairs_down_rise_m=3)
    stations = {
        "stoparea:rtd": artefact(
            "stoparea:rtd",
            [
                {
                    "from_platform_id": "rtd-6",
                    "to_platform_id": "rtd-14",
                    "paths": [
                        path(horizontal_m=160), two_escalators, path(horizontal_m=9, lifts=1)
                    ],
                },
                {"from_platform_id": "rtd-14", "to_platform_id": "rtd-6", "paths": [tie_a, tie_b]},
                {"from_platform_id": "rtd-5a", "to_platform_id": "rtd-m", "paths": [
                    path(horizontal_m=12, lifts=2)
                ]},
            ],
            on_platform_m=27.5,
        )
    }  # fmt: skip
    catalog = PathCatalog(snapshot, stations)
    profiles = [
        RUNNING,
        FLOOR_PROFILE,
        *DEFAULT_PROFILES.values(),
        replace(RUNNING, escalator=EscalatorUse("stand", 0)),
        replace(RUNNING, stair_up_mps=0.05, stair_down_mps=0.07, flat_pace_mps=1.3),
        replace(RUNNING, stair_up_mps=0.5, stair_down_mps=0.5),  # tie_a and tie_b tie
    ]
    for profile in profiles:
        table = catalog.movement(profile)
        assert not table.flags.writeable
        assert np.array_equal(table, _movement_by_select(catalog, snapshot, profile))
        assert catalog.movement(profile) is table  # cached
    layout = pair_layout(snapshot)
    assert layout is pair_layout(snapshot) and layout.pair_count == 5 * 5 + 1 + 2 * 2
    assert catalog.pair_table() is catalog.pair_table()
    with pytest.raises(TransferInputError):
        catalog.movement(replace(RUNNING, flat_pace_mps=0))


def test_models_share_the_catalog_of_other_models_of_the_snapshot() -> None:
    net, snapshot = rotterdam()
    stations = {"stoparea:rtd": artefact("stoparea:rtd", [])}
    base = create_transfer_models(snapshot, stations)
    cal = CalibrationState(personal={"running": PersonalCalibration(0.9, 3)}, pairs={})
    calibrated = create_transfer_models(snapshot, stations, cal, share=base)
    also = create_transfer_models(snapshot, None, cal, share=base)
    for models in (calibrated, also):
        assert isinstance(models.aggressive, PersonalModel)
        assert isinstance(models.conservative, ConservativeModel)
        assert isinstance(base.conservative, ConservativeModel)
        assert models.aggressive.catalog is base.conservative.catalog
        assert models.conservative.catalog is base.conservative.catalog
        assert models.conservative.rules is base.conservative.rules
        assert models.aggressive.calibration is cal
    with pytest.raises(ValueError, match="another snapshot"):
        create_transfer_models(net.snapshot, stations, cal, share=base)
    with pytest.raises(ValueError, match="station artefacts"):
        create_transfer_models(snapshot, {}, cal, share=base)
    odd = TransferModels(conservative=base.aggressive, aggressive=base.aggressive)
    with pytest.raises(ValueError):
        create_transfer_models(snapshot, stations, cal, share=odd)


# -- modes ------------------------------------------------------------------------------------


def test_finds_the_mode_of_a_trip_or_of_the_platform() -> None:
    net, snapshot = rotterdam()
    assert trip_mode(snapshot, net.trip_idx("MET 1"), 0) == "metro"
    assert trip_mode(snapshot, -1, net.platform_idx("rtd", None)) == "metro"
    assert trip_mode(snapshot, -1, net.platform_idx("rtd", "6")) == "rail"


def test_door_lead_of_the_mode_or_the_largest_for_an_unknown_mode() -> None:
    rail = TEST_MODE_CONFIG.modes[0]
    modes = TEST_MODE_CONFIG.model_copy(
        update={
            "modes": [
                rail.model_copy(update={"door_close_lead_s": 20}),
                rail.model_copy(update={"mode": "metro", "door_close_lead_s": 25}),
            ]
        }
    )
    assert door_lead_s(modes, "rail") == 20
    assert door_lead_s(modes, "ferry") == 25


def test_ns_style_defaults_and_where_they_come_from() -> None:
    _, snapshot = rotterdam()
    rtd = snapshot.complexes[0]
    iff = replace(rtd, standard_change_s=240)
    assert default_change_s(TEST_MODE_CONFIG, rtd, "rail", "rail") == 180
    assert describe_default_change(TEST_MODE_CONFIG, rtd, "rail", "rail") == Assumption(
        "official.default-for-mode",
        {"seconds": 180, "mode": "rail"},
        "official NS-style change time: 180 s (default for rail without an official station time)",
    )
    assert default_change_s(TEST_MODE_CONFIG, iff, "rail", "rail") == 240
    station = describe_default_change(TEST_MODE_CONFIG, iff, "rail", "rail")
    assert (station.code, station.params) == (
        "official.station-time",
        {"seconds": 240, "complexId": rtd.id, "stationName": rtd.name},
    )
    assert "standard change time" in station.text
    assert default_change_s(TEST_MODE_CONFIG, rtd, "metro", "metro") == 120
    assert default_change_s(TEST_MODE_CONFIG, iff, "metro", "metro") == 120
    metro = describe_default_change(TEST_MODE_CONFIG, iff, "metro", "metro")
    assert (metro.code, metro.params["mode"]) == ("official.default-for-mode", "metro")
    assert "default for metro" in metro.text
    assert default_change_s(TEST_MODE_CONFIG, rtd, "rail", "metro") == 300
    between = describe_default_change(TEST_MODE_CONFIG, rtd, "rail", "metro")
    assert (between.code, between.params) == (
        "official.default-between-modes",
        {"seconds": 300, "fromMode": "rail", "toMode": "metro"},
    )
    assert "between rail and metro" in between.text
    assert default_change_s(TEST_MODE_CONFIG, rtd, "tram", "tram") == 120
    tram = describe_default_change(TEST_MODE_CONFIG, rtd, "tram", "tram")
    assert (tram.code, tram.params["mode"]) == ("official.default-for-mode", "tram")
    assert default_change_s(TEST_MODE_CONFIG, rtd, "bus", "bus") == 180  # decision M19
    bus = describe_default_change(TEST_MODE_CONFIG, rtd, "bus", "bus")
    assert (bus.code, bus.params["mode"]) == ("official.default-for-mode", "bus")
    # A mode the configuration does not list: the time between modes.
    assert default_change_s(TEST_MODE_CONFIG, rtd, "ferry", "ferry") == 300
    ferry = describe_default_change(TEST_MODE_CONFIG, rtd, "ferry", "ferry")
    assert ferry.code == "official.default-between-modes"
    assert "between ferry and ferry" in ferry.text


# -- calibration ------------------------------------------------------------------------------

AT_PEAK = 1797231780  # 2026-12-14 08:03 (Monday, peak) in Amsterdam


def _calibration() -> CalibrationState:
    return CalibrationState(
        personal={"running": PersonalCalibration(alpha=1.1, n=12)},
        pairs={
            "stoparea:rtd|rtd-6|rtd-14|weekday-peak": PairCalibrationEntry(-4, 6, 10),
            "stoparea:rtd|rtd-6|rtd-14|weekend": PairCalibrationEntry(2, 6, 3),
        },
    )


def test_finds_alpha_per_profile_and_beta_per_pair_and_bucket() -> None:
    net, snapshot = rotterdam()
    six, fourteen = net.platform_idx("rtd", "6"), net.platform_idx("rtd", "14")
    cal = _calibration()
    assert pair_calibration(snapshot, cal, "running", six, fourteen, AT_PEAK) == PairCalibration(
        1.1, -4, 10, alpha_n=12
    )
    assert pair_calibration(snapshot, cal, "sprint", fourteen, six, AT_PEAK) == PairCalibration(
        1, 0, 0
    )


def test_knows_which_pairs_have_a_time_dependent_entry() -> None:
    net, snapshot = rotterdam()
    six, fourteen = net.platform_idx("rtd", "6"), net.platform_idx("rtd", "14")
    cal = _calibration()
    with_unknown = CalibrationState(
        personal=cal.personal,
        pairs={**cal.pairs, "stoparea:rtd|rtd-99|rtd-6|weekend": PairCalibrationEntry(1, 1, 1)},
    )
    assert list(calibrated_pairs(snapshot, with_unknown)) == [
        six * len(snapshot.platforms) + fourteen
    ]


def test_counts_logged_outcomes_over_all_buckets() -> None:
    net, snapshot = rotterdam()
    six, fourteen = net.platform_idx("rtd", "6"), net.platform_idx("rtd", "14")
    assert pair_outcomes(snapshot, _calibration(), six, fourteen) == 13
    assert pair_outcomes(snapshot, _calibration(), fourteen, six) == 0


# -- change rules -----------------------------------------------------------------------------


def _rules_base():  # type: ignore[no-untyped-def]
    return (
        network()
        .station("x", "X", ["1", "2"])
        .station("y", "Y", ["1"])
        .trip("A 1", [("y", "1", "08:00"), ("x", "1", "08:10")])
        .trip("A 2", [("y", "1", "08:01"), ("x", "1", "08:11")])
        .trip("B 1", [("x", "2", "08:12"), ("y", "1", "08:30")])
        .trip("B 2", [("x", "2", "08:13"), ("y", "1", "08:31")])
    )


def test_returns_none_without_rules_for_the_pair() -> None:
    net = _rules_base().build()
    rules = ChangeRuleIndex(net.snapshot)
    assert rules.lookup(net.platform_idx("x", "1"), net.platform_idx("x", "2"), 0, 2).kind == "none"


def test_prefers_trip_trip_over_trip_any_over_generic() -> None:
    net = (
        _rules_base()
        .rule("x", "1", "2", 2, min_s=300)
        .rule("x", "1", "2", 2, min_s=240, from_trip="A 1")
        .rule("x", "1", "2", 0, from_trip="A 1", to_trip="B 1")
        .rule("x", "1", "2", 2, min_s=200, to_trip="B 2")
        .build()
    )
    rules = ChangeRuleIndex(net.snapshot)
    x1, x2 = net.platform_idx("x", "1"), net.platform_idx("x", "2")
    a1, a2, b1, b2 = (net.trip_idx(t) for t in ("A 1", "A 2", "B 1", "B 2"))

    def seconds(i: int, o: int) -> float | None:
        r = rules.lookup(x1, x2, i, o)
        return r.seconds if r.kind == "seconds" else None

    assert seconds(a1, b1) == 0
    assert seconds(a1, b2) == 240
    assert seconds(a2, b2) == 200
    assert seconds(a2, b1) == 300
    assert seconds(-1, b1) == 300


def test_forbids_with_type_3_which_wins_within_its_level() -> None:
    net = (
        _rules_base()
        .rule("x", "1", "2", 3, from_trip="A 1", to_trip="B 1")
        .rule("x", "1", "2", 0, from_trip="A 1", to_trip="B 1")
        .rule("x", "1", "2", 2, min_s=60, to_trip="B 2")
        .rule("x", "1", "2", 3, from_trip="A 2")
        .build()
    )
    rules = ChangeRuleIndex(net.snapshot)
    x1, x2 = net.platform_idx("x", "1"), net.platform_idx("x", "2")
    assert rules.lookup(x1, x2, net.trip_idx("A 1"), net.trip_idx("B 1")).kind == "forbidden"
    assert rules.lookup(x1, x2, net.trip_idx("A 2"), net.trip_idx("B 2")).kind == "forbidden"


def test_skips_rules_that_carry_no_time() -> None:
    net = (
        _rules_base()
        .rule("x", "1", "2", 0)
        .rule("x", "1", "2", 1)
        .rule("x", "1", "2", 2, from_trip="A 1")
        .rule("x", "1", "2", 1, to_trip="B 2")
        .build()
    )
    rules = ChangeRuleIndex(net.snapshot)
    x1, x2 = net.platform_idx("x", "1"), net.platform_idx("x", "2")
    assert rules.lookup(x1, x2, net.trip_idx("A 1"), net.trip_idx("B 1")).kind == "none"
    r = rules.lookup(x1, x2, net.trip_idx("A 2"), net.trip_idx("B 2"))
    assert (r.kind, r.seconds) == ("seconds", 0)


def test_describes_each_rule_type() -> None:
    def rule(t: int, m: int | None) -> ChangeRule:
        return ChangeRule(0, 1, 0, 1, t, m)  # type: ignore[arg-type]

    designated, timed, minimum = (
        describe_rule(rule(0, None), 0),
        describe_rule(rule(1, None), 0),
        describe_rule(rule(2, 90), 90),
    )
    assert (designated.code, designated.params) == ("official.designated", {})
    assert "type 0" in designated.text
    assert (timed.code, timed.params) == ("official.timed", {})
    assert "may wait" in timed.text
    assert (minimum.code, minimum.params) == ("official.minimum", {"seconds": 90})
    assert "90 s" in minimum.text


# -- personal model ---------------------------------------------------------------------------


def test_rotterdam_6_to_14_for_running_with_the_whistle() -> None:
    net, snapshot = rotterdam()
    models = create_transfer_models(snapshot)
    ctx = ctx_for(
        snapshot,
        net.platform_idx("rtd", "6"),
        net.platform_idx("rtd", "14"),
        net.trip_idx("SPR 5015"),
        net.trip_idx("SPR 28527"),
        RUNNING_WITH_WHISTLE,
    )
    e = models.aggressive.estimate(ctx)
    assert e is not None
    b = e.breakdown
    assert (b.alight, b.on_platform, b.horizontal) == (8, 20 / 3.2, 150 / 3.2)
    assert (b.vertical, b.gates, b.door_lead) == (6 / 0.6 + 6 / 0.55, 0, 20)
    assert (b.reserve, b.calibration) == (3, 0)
    assert close(e.seconds, 105.034, 3)
    assert close(e.seconds, _sum(e), 9)
    assert (e.sigma_s, e.geometry, e.safety_flags) == (30, "heuristic", ())
    assert HEURISTIC_ASSUMPTION in e.assumptions
    assert e.assumptions[0].code == "best-door" and "best door" in e.assumptions[0].text
    assert models.aggressive.needed_seconds(ctx) == e.seconds  # type: ignore[attr-defined]
    assert models.aggressive.kind == "aggressive"


def test_door_lead_out_by_default_and_in_when_the_profile_asks() -> None:
    net, snapshot = rotterdam()
    models = create_transfer_models(snapshot)

    def at(profile):  # type: ignore[no-untyped-def]
        e = models.aggressive.estimate(
            ctx_for(
                snapshot, net.platform_idx("rtd", "6"), net.platform_idx("rtd", "14"), 0, 1, profile
            )
        )
        assert e is not None
        return e

    assert RUNNING.respect_door_close_lead is False
    assert at(RUNNING).breakdown.door_lead == 0
    assert close(at(RUNNING).seconds, 85.034, 3)
    assert at(RUNNING_WITH_WHISTLE).breakdown.door_lead == 20
    assert close(at(RUNNING_WITH_WHISTLE).seconds - at(RUNNING).seconds, 20, 9)


def test_door_lead_comes_from_the_onward_trip_mode() -> None:
    net, snapshot = rotterdam()
    metro = TEST_MODE_CONFIG.modes[1].model_copy(update={"door_close_lead_s": 7})
    modes = TEST_MODE_CONFIG.model_copy(update={"modes": [TEST_MODE_CONFIG.modes[0], metro]})
    models = create_transfer_models(replace(snapshot, modes=modes))
    ctx = ctx_for(
        snapshot,
        net.platform_idx("rtd", "6"),
        net.platform_idx("rtd", None),
        net.trip_idx("SPR 5015"),
        net.trip_idx("MET 1"),
        RUNNING_WITH_WHISTLE,
    )
    e = models.aggressive.estimate(ctx)
    assert e is not None and e.breakdown.door_lead == 7


def test_applies_calibration_and_shrinks_sigma() -> None:
    net, snapshot = rotterdam()
    six, fourteen = net.platform_idx("rtd", "6"), net.platform_idx("rtd", "14")
    cal = CalibrationState(
        personal={"running": PersonalCalibration(1.2, 8)},
        pairs={"stoparea:rtd|rtd-6|rtd-14|weekday-peak": PairCalibrationEntry(-5, 9, 20)},
    )
    models = create_transfer_models(snapshot, {}, cal)
    e = models.aggressive.estimate(ctx_for(snapshot, six, fourteen, 0, 1))
    assert e is not None
    movement = 20 / 3.2 + 150 / 3.2 + 6 / 0.6 + 6 / 0.55
    assert close(e.breakdown.calibration, 0.2 * movement - 5, 9)
    assert close(e.sigma_s, 30 / math.sqrt(1 + 20 / 5), 9)
    assert e.learned == LearnedCorrection(1.2, 8, -5, 20)
    assert (
        Assumption(
            "learned.speed-and-pair",
            {
                "speedFactor": 1.2,
                "speedOutcomes": 8,
                "pairCorrectionS": -5,
                "pairOutcomes": 20,
                "bucket": "weekday-peak",
            },
            "includes a correction learned from your logged outcomes: speed ×1.2 (from 8 "
            "outcomes); this platform pair at this time of day −5 s (from 20 outcomes)",
        )
        in e.assumptions
    )
    other = models.aggressive.estimate(ctx_for(snapshot, fourteen, six, 1, 0))
    assert other is not None
    assert other.learned == LearnedCorrection(1.2, 8, 0, 0)
    assert (
        Assumption(
            "learned.speed",
            {"speedFactor": 1.2, "speedOutcomes": 8},
            "includes a correction learned from your logged outcomes: speed ×1.2 (from 8 outcomes)",
        )
        in other.assumptions
    )
    assert other.sigma_s == 30
    # The official time is never calibrated.
    official = models.conservative.estimate(ctx_for(snapshot, six, fourteen, 0, 1))
    assert official is not None and official.learned is None


def test_calibration_at_its_caps_never_shortens_the_fixed_terms() -> None:
    """Decision M14: the fit's lowest α (0.7) and β (−30 s) can at most remove the walk;
    getting off, the gates, the door-close lead and the reserve stay whole."""
    net, snapshot = rotterdam()
    six, metro = net.platform_idx("rtd", "6"), net.platform_idx("rtd", None)
    cal = CalibrationState(
        personal={"running": PersonalCalibration(0.7, 40)},
        pairs={
            f"stoparea:rtd|rtd-6|{snapshot.platforms[metro].id}|weekday-peak": (
                PairCalibrationEntry(-30, 5, 40)
            )
        },
    )
    plain = create_transfer_models(snapshot)
    calibrated = create_transfer_models(snapshot, {}, cal)
    ctx = ctx_for(snapshot, six, metro, net.trip_idx("SPR 5015"), net.trip_idx("MET 1"))
    for profile in (RUNNING, RUNNING_WITH_WHISTLE):
        c = replace(ctx, profile=profile)
        before, after = plain.aggressive.estimate(c), calibrated.aggressive.estimate(c)
        assert before is not None and after is not None
        b, a = before.breakdown, after.breakdown
        fixed = profile.alight_s + b.gates + b.door_lead + profile.personal_reserve_s
        assert b.gates == GATE_S and (b.door_lead == 20) == profile.respect_door_close_lead
        assert (a.alight, a.gates, a.door_lead, a.reserve) == (
            b.alight,
            b.gates,
            b.door_lead,
            b.reserve,
        )
        movement = b.on_platform + b.horizontal + b.vertical
        assert close(after.seconds, fixed + max(0, 0.7 * movement - 30), 9)
        assert after.seconds >= fixed


def test_says_what_was_learned_and_from_how_many_outcomes() -> None:
    net, snapshot = rotterdam()
    six, fourteen = net.platform_idx("rtd", "6"), net.platform_idx("rtd", "14")

    def assumption(alpha: float, alpha_n: float, beta: float, n: float) -> tuple[str, ...]:
        cal = CalibrationState(
            personal={"running": PersonalCalibration(alpha, alpha_n)},
            pairs={"stoparea:rtd|rtd-6|rtd-14|weekday-peak": PairCalibrationEntry(beta, 9, n)},
        )
        e = create_transfer_models(snapshot, {}, cal).aggressive.estimate(
            ctx_for(snapshot, six, fourteen, 0, 1)
        )
        assert e is not None
        return tuple(a.text for a in e.assumptions if a.code.startswith("learned."))

    # Age-weighted counts: one decimal below 10, whole numbers from there.
    assert assumption(0.934, 9.64, 12.4, 3.25) == (
        "includes a correction learned from your logged outcomes: speed ×0.93 (from 9.6 "
        "outcomes); this platform pair at this time of day +12 s (from 3.3 outcomes)",
    )
    assert assumption(1, 24.4, 0, 0) == ()  # nothing learned for this profile or pair
    assert assumption(1, 24.4, 0.2, 10.6) == (
        "includes a correction learned from your logged outcomes: speed ×1 (from 24 outcomes); "
        "this platform pair at this time of day +0 s (from 11 outcomes)",
    )


def test_says_when_the_only_path_needs_a_lift() -> None:
    net, snapshot = rotterdam()
    stations = {
        "stoparea:rtd": artefact(
            "stoparea:rtd",
            [
                {
                    "from_platform_id": "rtd-6",
                    "to_platform_id": "rtd-14",
                    "paths": [path(lifts=1, geometry="osm+manual", safety_flags=["crowded"])],
                }
            ],
        )
    }
    models = create_transfer_models(snapshot, stations)
    e = models.aggressive.estimate(
        ctx_for(snapshot, net.platform_idx("rtd", "6"), net.platform_idx("rtd", "14"), 0, 1)
    )
    assert e is not None
    assert (e.geometry, e.sigma_s, e.safety_flags) == ("osm+manual", 8, ("crowded",))
    assert LIFT_ASSUMPTION in e.assumptions
    assert LIFT_ASSUMPTION.text == "uses a lift: no path with stairs or escalators exists"
    assert HEURISTIC_ASSUMPTION not in e.assumptions


def test_returns_none_for_platforms_in_different_complexes() -> None:
    net, snapshot = rotterdam()
    models = create_transfer_models(snapshot)
    ctx = ctx_for(snapshot, net.platform_idx("rtd", "6"), net.platform_idx("sdm", "1"), 0, 1)
    assert models.aggressive.estimate(ctx) is None
    assert models.aggressive.needed_seconds(ctx) is None  # type: ignore[attr-defined]
    assert models.conservative.estimate(ctx) is None
    assert models.conservative.needed_seconds(ctx) is None  # type: ignore[attr-defined]
    outside = TransferContext(0, -1, 9999, RUNNING, AT_PEAK, 0, 1)
    assert models.conservative.needed_seconds(outside) is None  # type: ignore[attr-defined]


# -- conservative model -----------------------------------------------------------------------


def test_conservative_default_time_as_reserve_with_the_physical_path() -> None:
    net, bare = rotterdam()
    snapshot = replace(
        bare,
        complexes=tuple(
            replace(c, standard_change_s=180) if c.id == "stoparea:rtd" else c
            for c in bare.complexes
        ),
    )
    models = create_transfer_models(snapshot)
    ctx = ctx_for(
        snapshot,
        net.platform_idx("rtd", "6"),
        net.platform_idx("rtd", "14"),
        net.trip_idx("SPR 5015"),
        net.trip_idx("SPR 28527"),
    )
    e = models.conservative.estimate(ctx)
    assert e is not None
    assert e.seconds == 180
    b = e.breakdown
    assert (b.alight, b.on_platform, b.horizontal, b.vertical) == (0, 0, 0, 0)
    assert (b.gates, b.door_lead, b.reserve, b.calibration) == (0, 0, 180, 0)
    assert "official NS-style change time" in e.assumptions[0].text
    assert e.assumptions[0].code == "official.station-time"
    assert (e.geometry, e.sigma_s) == ("heuristic", 30)
    assert e.path.horizontal_m == 150
    assert models.conservative.needed_seconds(ctx) == 180  # type: ignore[attr-defined]
    assert models.conservative.kind == "conservative"
    to_metro = ctx_for(
        snapshot,
        net.platform_idx("rtd", "6"),
        net.platform_idx("rtd", None),
        net.trip_idx("SPR 5015"),
        net.trip_idx("MET 1"),
    )
    # The relaxed profile needs about 288 s here, less than the 300 s between modes.
    assert models.conservative.needed_seconds(to_metro) == 300  # type: ignore[attr-defined]


def test_a_default_change_time_is_never_less_than_the_relaxed_profile_needs() -> None:
    """Decision M18: without a rule or an NS station time, the conservative time is at least
    the default relaxed profile's full estimate (whistle counted, no calibration, best door);
    a station time or an official rule is kept as it is."""
    net, snapshot = rotterdam()  # no NS station time at rtd
    calibrated = CalibrationState(
        personal={"relaxed": PersonalCalibration(alpha=0.5, n=50)},
    )
    six, fourteen = net.platform_idx("rtd", "6"), net.platform_idx("rtd", "14")
    relaxed_heuristic = 20 + 20 / 1.3 + 150 / 1.3 + 6 / 0.25 + 6 / 0.3 + 20 + 10
    for models in (
        create_transfer_models(snapshot),
        create_transfer_models(snapshot, None, calibrated),
    ):
        ctx = ctx_for(snapshot, six, fourteen, net.trip_idx("SPR 5015"), net.trip_idx("SPR 28527"))
        e = models.conservative.estimate(ctx)
        assert e is not None and close(e.seconds, relaxed_heuristic, 9)
        assert e.breakdown.reserve == e.seconds
        assert e.assumptions[0].code == "official.relaxed-floor"
        assert e.assumptions[0].params == {"seconds": 225, "defaultS": 180}
        assert e.assumptions[0].text == (
            "no official change time here: 225 s is Sprinter's walking estimate for a relaxed "
            "walker, not an NS time (longer than the 180 s default)"
        )
        assert models.conservative.needed_seconds(ctx) == e.seconds  # type: ignore[attr-defined]
    # The floor is the relaxed profile's own personal estimate with the whistle.
    assert FLOOR_PROFILE == replace(DEFAULT_PROFILES["relaxed"], respect_door_close_lead=True)
    relaxed = PersonalModel(snapshot, PathCatalog(snapshot, {}))
    ctx = ctx_for(snapshot, six, fourteen, 0, 1, FLOOR_PROFILE)
    assert relaxed.needed_seconds(ctx) == create_transfer_models(  # type: ignore[attr-defined]
        snapshot
    ).conservative.needed_seconds(ctx)
    # A long walk between two metro platforms: far more than the 120 s metro default.
    far = net.platform_idx("mt", None)
    metro = ctx_for(snapshot, far, far + 1, net.trip_idx("MET 1"), net.trip_idx("MET 1"))
    floor = 20 + 20 / 1.3 + 200 / 1.3 + 8 / 0.25 + 8 / 0.3 + 20 + 10
    assert close(models.conservative.needed_seconds(metro), floor, 9)  # type: ignore[attr-defined]
    # An official rule is kept, however short.
    ruled = (
        network()
        .station("x", "X", ["1", "2"])
        .station("y", "Y", ["1"])
        .trip("A 1", [("y", "1", "08:00"), ("x", "1", "08:10")])
        .trip("B 1", [("x", "2", "08:11"), ("y", "1", "08:30")])
        .rule("x", "1", "2", 2, min_s=60)
        .build()
    )
    rule_models = create_transfer_models(ruled.snapshot)
    x1, x2 = ruled.platform_idx("x", "1"), ruled.platform_idx("x", "2")
    assert rule_models.conservative.needed_seconds(ctx_for(ruled.snapshot, x1, x2, 0, 1)) == 60  # type: ignore[attr-defined]


def test_conservative_follows_designated_and_forbidden_rules() -> None:
    net = (
        network()
        .station("x", "X", ["1", "2"])
        .station("y", "Y", ["1"])
        .trip("A 1", [("y", "1", "08:00"), ("x", "1", "08:10")])
        .trip("B 1", [("x", "2", "08:11"), ("y", "1", "08:30")])
        .trip("B 2", [("x", "2", "08:20"), ("y", "1", "08:40")])
        .rule("x", "1", "2", 0, from_trip="A 1", to_trip="B 1")
        .rule("x", "1", "2", 3, from_trip="A 1", to_trip="B 2")
        .build()
    )
    models = create_transfer_models(net.snapshot)
    x1, x2 = net.platform_idx("x", "1"), net.platform_idx("x", "2")
    designated = models.conservative.estimate(ctx_for(net.snapshot, x1, x2, 0, 1))
    assert designated is not None and designated.seconds == 0
    assert designated.assumptions[0].code == "official.designated"
    assert "NS-designated" in designated.assumptions[0].text
    assert models.conservative.estimate(ctx_for(net.snapshot, x1, x2, 0, 2)) is None
    forbidden = ctx_for(net.snapshot, x1, x2, 0, 2)
    assert models.conservative.needed_seconds(forbidden) is None  # type: ignore[attr-defined]


def test_needed_seconds_of_uses_the_fast_path_else_estimate() -> None:
    net, snapshot = rotterdam()
    models = create_transfer_models(snapshot)
    ctx = ctx_for(snapshot, net.platform_idx("rtd", "6"), net.platform_idx("rtd", "14"), 0, 1)
    fast = models.aggressive.needed_seconds(ctx)  # type: ignore[attr-defined]
    assert needed_seconds_of(models.aggressive)(ctx) == fast

    class Plain:
        kind = "aggressive"

        def estimate(self, c: TransferContext) -> TransferEstimate | None:
            return models.aggressive.estimate(c)

    class Never:
        kind = "aggressive"

        def estimate(self, c: TransferContext) -> TransferEstimate | None:
            return None

    assert needed_seconds_of(Plain())(ctx) == fast
    assert needed_seconds_of(Never())(ctx) is None


# -- the door lead and fixed terms are never eaten -----------------------------

VERTICAL = 6 / 0.6 + 6 / 0.55
MOVEMENT = 20 / 3.2 + 150 / 3.2 + VERTICAL


def _calibrated(alpha: float, beta_s: float):  # type: ignore[no-untyped-def]
    net, snapshot = rotterdam()
    cal = CalibrationState(
        personal={"running": PersonalCalibration(alpha, 8)},
        pairs={"stoparea:rtd|rtd-6|rtd-14|weekday-peak": PairCalibrationEntry(beta_s, 9, 20)},
    )
    models = create_transfer_models(snapshot, {}, cal)
    ctx = ctx_for(
        snapshot,
        net.platform_idx("rtd", "6"),
        net.platform_idx("rtd", "14"),
        0,
        1,
        RUNNING_WITH_WHISTLE,
    )
    return models, ctx


def test_calibration_shrinks_only_the_movement_never_below_zero() -> None:
    models, ctx = _calibrated(1, -1000)
    e = models.aggressive.estimate(ctx)
    assert e is not None
    assert close(e.breakdown.calibration, -MOVEMENT, 9)
    assert close(e.seconds, 8 + 20 + 3, 9)
    assert close(models.aggressive.needed_seconds(ctx), 31, 9)
    assert close(e.seconds, _sum(e), 9)
    scaled_models, scaled_ctx = _calibrated(1.2, -5)
    scaled = scaled_models.aggressive.estimate(scaled_ctx)
    assert scaled is not None
    assert close(scaled.breakdown.calibration, 0.2 * MOVEMENT - 5, 9)


def test_adds_the_ticket_gates_between_train_metro_tram_and_bus_only() -> None:
    net, snapshot = rotterdam()
    models = create_transfer_models(snapshot)
    six, metro = net.platform_idx("rtd", "6"), net.platform_idx("rtd", None)
    to_metro = models.aggressive.estimate(
        ctx_for(snapshot, six, metro, net.trip_idx("SPR 5015"), net.trip_idx("MET 1"))
    )
    assert to_metro is not None and to_metro.breakdown.gates == GATE_S
    assert GATES_ASSUMPTION in to_metro.assumptions
    assert (
        GATES_ASSUMPTION.params == {"seconds": GATE_S} and "ticket gates" in GATES_ASSUMPTION.text
    )
    assert close(to_metro.seconds, _sum(to_metro), 9)
    from_metro = models.aggressive.estimate(
        ctx_for(snapshot, metro, six, net.trip_idx("MET 1"), net.trip_idx("SPR 28527"))
    )
    assert from_metro is not None and from_metro.breakdown.gates == GATE_S
    unknown = models.aggressive.estimate(
        ctx_for(snapshot, metro, six, -1, net.trip_idx("SPR 28527"))
    )
    assert unknown is not None and unknown.breakdown.gates == GATE_S
    rail = models.aggressive.estimate(ctx_for(snapshot, six, net.platform_idx("rtd", "14"), 0, 1))
    assert rail is not None and rail.breakdown.gates == 0
    assert gates_s("rail", "metro") == 10
    assert gates_s("metro", "metro") == 0
    # Decisions M16 and M19: tram ↔ train or metro, bus ↔ train, metro or tram too; never
    # within one mode or with another mode.
    for a, b in (("rail", "tram"), ("tram", "rail"), ("metro", "tram"), ("tram", "metro")):
        assert gates_s(a, b) == GATE_S
    for a, b in (("rail", "bus"), ("bus", "metro"), ("bus", "tram"), ("tram", "bus")):
        assert gates_s(a, b) == GATE_S
    for a, b in (("tram", "tram"), ("bus", "bus"), ("bus", "ferry"), ("ferry", "metro")):
        assert gates_s(a, b) == 0
    official = models.conservative.estimate(ctx_for(snapshot, six, metro, 0, net.trip_idx("MET 1")))
    assert official is not None and official.breakdown.gates == 0


def test_adds_the_ticket_gates_between_train_and_tram() -> None:
    net = (
        network(modes=ALL_MODES)
        .station("ut", "Utrecht Centraal", ["5", (None, "tram")])
        .station("o", "Origin", ["1"])
        .station("d", "Destination", [(None, "tram")])
        .trip("IC 1", [("o", "1", "08:00"), ("ut", "5", "08:20")])
        .trip("TRAM 22", [("ut", None, "08:25"), ("d", None, "08:40")], mode="tram")
        .trip("IC 2", [("ut", "5", "08:50"), ("o", "1", "09:10")])
        .build()
    )
    snapshot = net.snapshot
    models = create_transfer_models(snapshot)
    five, tram = net.platform_idx("ut", "5"), net.platform_idx("ut", (None, "tram"))
    assert snapshot.platforms[tram].mode == "tram"
    in_ = net.trip_idx("IC 1")
    to_tram = models.aggressive.estimate(
        ctx_for(snapshot, five, tram, in_, net.trip_idx("TRAM 22"), RUNNING_WITH_WHISTLE)
    )
    assert to_tram is not None and to_tram.breakdown.gates == GATE_S
    assert to_tram.breakdown.door_lead == 10  # the tram's lead
    assert GATES_ASSUMPTION in to_tram.assumptions
    assert "metro, tram or bus" in GATES_ASSUMPTION.text
    assert close(to_tram.seconds, _sum(to_tram), 9)
    from_tram = models.aggressive.estimate(
        ctx_for(snapshot, tram, five, net.trip_idx("TRAM 22"), net.trip_idx("IC 2"))
    )
    assert from_tram is not None and from_tram.breakdown.gates == GATE_S
    official = models.conservative.estimate(
        ctx_for(snapshot, five, tram, in_, net.trip_idx("TRAM 22"))
    )
    assert official is not None and official.breakdown.gates == 0


def test_pace_that_uses_up_exactly_the_available_time() -> None:
    models, ctx = _calibrated(1.2, -5)
    fixed = 8 + 20 + 3
    pace = models.aggressive.required_pace_mps(ctx, 120)  # type: ignore[attr-defined]
    assert pace is not None
    assert close(fixed + 1.2 * (170 / pace + VERTICAL) - 5, 120, 9)
    assert models.aggressive.required_pace_mps(ctx, 30) is None  # type: ignore[attr-defined]
    assert models.aggressive.required_pace_mps(ctx, fixed + 1) is None  # type: ignore[attr-defined]
    net, snapshot = rotterdam()
    plain = create_transfer_models(snapshot)
    elsewhere = ctx_for(snapshot, net.platform_idx("rtd", "6"), net.platform_idx("sdm", "1"), 0, 1)
    assert plain.aggressive.required_pace_mps(elsewhere, 120) is None  # type: ignore[attr-defined]
    no_walk = {
        "stoparea:rtd": artefact(
            "stoparea:rtd",
            [
                {
                    "from_platform_id": "rtd-6",
                    "to_platform_id": "rtd-14",
                    "paths": [path(horizontal_m=0, stairs_up_rise_m=3)],
                }
            ],
            0,
        )
    }
    flat = create_transfer_models(snapshot, no_walk)
    ctx2 = ctx_for(snapshot, net.platform_idx("rtd", "6"), net.platform_idx("rtd", "14"), 0, 1)
    assert flat.aggressive.required_pace_mps(ctx2, 120) is None  # type: ignore[attr-defined]


# -- invalid inputs fail loudly -------------------------------------------------

OK = DEFAULT_PROFILES["sprint"]


@pytest.mark.parametrize(
    "change",
    [
        {"personal_reserve_s": -20},
        {"alight_s": math.nan},
        {"flat_pace_mps": 0},
        {"stair_up_mps": -1},
        {"stair_down_mps": math.inf},
        {"escalator": EscalatorUse("walk", -0.5)},
        {"escalator": EscalatorUse("fly", 1)},  # type: ignore[arg-type]
        {"confidence_floor": 2},
        {"confidence_floor": -0.1},
        {"respect_door_close_lead": "yes"},
    ],
)
def test_refuses_profiles_that_could_undercut_the_door_lead(change: dict[str, object]) -> None:
    with pytest.raises(TransferInputError):
        validate_profile(replace(OK, **change))  # type: ignore[arg-type]


def test_accepts_good_profiles_and_refuses_through_the_models() -> None:
    validate_profile(replace(OK, confidence_floor=0.8))
    twice = replace(OK)
    validate_profile(twice)
    validate_profile(twice)
    net, snapshot = rotterdam()
    models = create_transfer_models(snapshot)
    ctx = replace(
        ctx_for(snapshot, net.platform_idx("rtd", "6"), net.platform_idx("rtd", "14"), 0, 1),
        profile=replace(OK, personal_reserve_s=-20),
    )
    with pytest.raises(TransferInputError, match="personalReserveS"):
        models.aggressive.estimate(ctx)


def test_refuses_an_empty_disabled_or_invalid_mode_config() -> None:
    _, snapshot = rotterdam()
    rail = TEST_MODE_CONFIG.modes[0]

    def modes(listed: list[object], cross: float = 300):  # type: ignore[no-untyped-def]
        return TEST_MODE_CONFIG.model_construct(
            format_version=1, cross_mode_change_s=cross, modes=listed
        )

    with pytest.raises(TransferInputError, match="no enabled mode"):
        create_transfer_models(replace(snapshot, modes=modes([])))
    with pytest.raises(TransferInputError, match="no enabled mode"):
        create_transfer_models(
            replace(snapshot, modes=modes([rail.model_copy(update={"enabled": False})]))
        )
    with pytest.raises(TransferInputError, match="for rail"):
        create_transfer_models(
            replace(snapshot, modes=modes([rail.model_copy(update={"door_close_lead_s": -5})]))
        )
    with pytest.raises(TransferInputError):
        create_transfer_models(replace(snapshot, modes=modes([rail], math.nan)))
    validate_modes(TEST_MODE_CONFIG)


def test_refuses_calibration_that_is_not_a_finite_positive_correction() -> None:
    _, snapshot = rotterdam()
    with pytest.raises(TransferInputError, match="profile 'running'"):
        create_transfer_models(
            snapshot, {}, CalibrationState(personal={"running": PersonalCalibration(0, 1)})
        )
    with pytest.raises(TransferInputError, match="pair"):
        validate_calibration(
            CalibrationState(pairs={"x|a|b|weekend": PairCalibrationEntry(math.nan, 1, 1)})
        )
    with pytest.raises(TransferInputError):
        validate_calibration(
            CalibrationState(pairs={"x|a|b|weekend": PairCalibrationEntry(1, 1, -1)})
        )
    validate_calibration(
        CalibrationState(
            personal={"running": PersonalCalibration(1.1, 3)},
            pairs={"x|a|b|weekend": PairCalibrationEntry(-4, 1, 2)},
        )
    )


# -- FIFO-consistent calibration ------------------------------------------------------------

PEAK_SLOWER = CalibrationState(
    pairs={
        "stoparea:b|b-1|b-2|weekday-peak": PairCalibrationEntry(120, 5, 10),
        "stoparea:b|b-1|b-2|weekday-offpeak": PairCalibrationEntry(0, 5, 10),
    }
)


def _line():  # type: ignore[no-untyped-def]
    return (
        network()
        .station("o", "O", ["1"])
        .station("x", "X", ["1", "2"])
        .station("b", "B", ["1", "2"])
        .station("d", "D", ["1"])
        .trip("IC 1", [("o", "1", "08:30"), ("x", "2", "08:40")])
        .trip("IC 10", [("x", "1", "08:50"), ("b", "1", "08:59")])
        .trip("IC 30", [("b", "2", "09:01:15"), ("d", "1", "09:30")])
        .walk("b", "1", "2", horizontal_m=30, geometry="osm")
        .build()
    )


def test_waits_for_the_off_peak_walk_when_that_is_sooner_and_says_so() -> None:
    net = _line()
    models = create_transfer_models(net.snapshot, net.stations, PEAK_SLOWER)
    sprint = DEFAULT_PROFILES["sprint"]
    ctx = TransferContext(
        complex_idx=net.snapshot.platforms[net.platform_idx("b", "1")].complex_idx,
        from_platform_idx=net.platform_idx("b", "1"),
        to_platform_idx=net.platform_idx("b", "2"),
        profile=sprint,
        at=net.time("08:59"),
        inbound_trip_idx=net.trip_idx("IC 10"),
        onward_trip_idx=net.trip_idx("IC 30"),
    )
    movement = 20 / 4.5 + 30 / 4.5
    e = models.aggressive.estimate(ctx)
    assert e is not None
    assert close(e.seconds, 5 + 60 + movement, 9)
    assert close(e.breakdown.calibration, 60, 9)
    wait = next(a for a in e.assumptions if a.code == "calibration-wait")
    assert "waiting until 09:00" in wait.text
    assert wait.params == {"waitS": 60, "until": ctx.at + 60}
    needed = models.aggressive.needed_seconds  # type: ignore[attr-defined]
    assert close(needed(ctx), e.seconds, 9)
    previous = -math.inf
    for at in range(net.time("08:57"), net.time("09:02") + 1, 15):
        ready = at + needed(replace(ctx, at=at))
        assert ready >= previous - 1e-9
        previous = ready
    assert models.aggressive.required_pace_mps(ctx, 135) is not None  # type: ignore[attr-defined]


def test_calibrated_sigma_for_the_official_time_and_the_unknown_trip_mode() -> None:
    net, snapshot = rotterdam()
    cal = CalibrationState(
        pairs={"stoparea:rtd|rtd-m|rtd-6|weekday-peak": PairCalibrationEntry(0, 5, 20)}
    )
    models = create_transfer_models(snapshot, {}, cal)
    metro, six = net.platform_idx("rtd", None), net.platform_idx("rtd", "6")
    # No inbound trip known: the metro platform's mode makes it a cross-mode change.
    e = models.conservative.estimate(ctx_for(snapshot, metro, six, -1, net.trip_idx("SPR 28527")))
    assert e is not None and e.seconds == 300
    assert close(e.sigma_s, 30 / math.sqrt(1 + 20 / 5), 9)


def test_bounds_the_official_change_time_unless_a_generic_rule_forbids() -> None:
    """The bound is the largest mode default, standard change time or rule minimum, and the
    floored default (decision M18) of each platform pair a trip-specific rule names. It is
    infinite when a type-3 rule does not name the inbound trip (the ``generic`` rule here names
    only the onward trip), and for the personal model."""
    from sprinter_engine.transfer import official_change_bound_s

    net, snapshot = rotterdam()
    models = create_transfer_models(snapshot)
    assert official_change_bound_s(snapshot, models.conservative) == 300
    rich = replace(
        snapshot,
        complexes=(replace(snapshot.complexes[0], standard_change_s=420), *snapshot.complexes[1:]),
        change_rules=(ChangeRule(0, 1, 0, 1, 2, 500),),
    )
    assert official_change_bound_s(rich, create_transfer_models(rich).conservative) == 500
    generic = replace(snapshot, change_rules=(ChangeRule(0, 1, None, 1, 3, None),))
    assert (
        official_change_bound_s(generic, create_transfer_models(generic).conservative) == math.inf
    )
    assert official_change_bound_s(snapshot, models.aggressive) == math.inf
    # A metro platform 300 m from platform 6: the relaxed walk beats every default.
    far = replace(
        snapshot,
        platforms=tuple(
            replace(p, lat=p.lat + 0.0027) if p.id == "rtd-m" else p for p in snapshot.platforms
        ),
    )
    six, metro = net.platform_idx("rtd", "6"), net.platform_idx("rtd", None)
    spr, met = net.trip_idx("SPR 5015"), net.trip_idx("MET 1")
    rtd = far.complexes[0]
    named = replace(far, change_rules=(ChangeRule(six, metro, spr, met, 0, None),))
    floored = create_transfer_models(named).conservative
    assert isinstance(floored, ConservativeModel)
    walk = floored.default_s(rtd, six, metro, "rail", "metro")
    assert walk > 300
    assert official_change_bound_s(named, floored) == walk
    # Without an onward trip, every mode of the timetable's trips counts.
    onward_any = replace(far, change_rules=(ChangeRule(six, metro, spr, None, 0, None),))
    any_model = create_transfer_models(onward_any).conservative
    assert isinstance(any_model, ConservativeModel)
    assert official_change_bound_s(onward_any, any_model) == max(
        any_model.default_s(rtd, six, metro, "rail", out) for out in ("rail", "metro")
    )
    # A rule between two complexes names no change the search makes; one for any inbound trip
    # privileges none.
    across = replace(
        far, change_rules=(ChangeRule(six, net.platform_idx("sdm", "1"), spr, met, 0, None),)
    )
    assert official_change_bound_s(across, create_transfer_models(across).conservative) == 300
    unnamed = replace(far, change_rules=(ChangeRule(six, metro, None, met, 0, None),))
    assert official_change_bound_s(unnamed, create_transfer_models(unnamed).conservative) == 300
    # A type-3 rule only ever hurts the trip it names: it privileges none.
    forbidding = replace(far, change_rules=(ChangeRule(six, metro, spr, met, 3, None),))
    assert (
        official_change_bound_s(forbidding, create_transfer_models(forbidding).conservative) == 300
    )
    # Bad coordinates cannot blow the bound up: the heuristic caps the distance.
    nowhere = replace(
        far,
        platforms=tuple(
            replace(p, lat=0.0, lon=0.0) if p.id == "rtd-m" else p for p in far.platforms
        ),
        change_rules=(ChangeRule(six, metro, spr, met, 0, None),),
    )
    assert official_change_bound_s(nowhere, create_transfer_models(nowhere).conservative) == 300
