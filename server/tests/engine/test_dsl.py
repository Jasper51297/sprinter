"""The network DSL and DST/past-midnight time handling."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sprinter_contracts.snapshot import SnapshotManifest
from sprinter_engine.testing import TEST_MODE_CONFIG, gtfs_seconds, network, service_day_origin
from sprinter_engine.time_ams import days_from_civil, time_bucket

SAMPLE = Path(__file__).resolve().parents[3] / "data" / "fixtures" / "snapshots" / "contract-sample"


def test_counts_days_like_the_proleptic_gregorian_calendar() -> None:
    assert days_from_civil(1970, 1, 1) == 0
    assert days_from_civil(2000, 3, 1) == 11017
    assert days_from_civil(1969, 12, 31) == -1


def test_agrees_with_the_python_snapshot_builder_on_absolute_times() -> None:
    expected = json.loads((SAMPLE / "expected.json").read_text(encoding="utf-8"))
    assert (
        service_day_origin("20261211", 1) + gtfs_seconds("14:34") == expected["event_arrivals"][2]
    )


def test_parses_gtfs_times_beyond_midnight_and_rejects_nonsense() -> None:
    assert gtfs_seconds("25:10") == 90600
    assert gtfs_seconds("00:00:30") == 30
    with pytest.raises(ValueError, match="not a GTFS time"):
        gtfs_seconds("14.31")
    with pytest.raises(ValueError, match="YYYYMMDD"):
        service_day_origin("2026-12-11", 1)


def test_uses_the_same_mode_settings_as_config_modes_yaml() -> None:
    manifest = SnapshotManifest.model_validate_json(
        (SAMPLE / "manifest.json").read_text(encoding="utf-8")
    )
    enabled = [m.model_copy(update={"source_note": "x"}) for m in manifest.modes.modes if m.enabled]
    ours = [m.model_copy(update={"source_note": "x"}) for m in TEST_MODE_CONFIG.modes]
    assert ours == enabled
    assert TEST_MODE_CONFIG.cross_mode_change_s == manifest.modes.cross_mode_change_s


NET = (
    network()
    .station("ut", "Utrecht Centraal", ["5a", "11a"], standard_change_s=240)
    .station("asd", "Amsterdam Centraal", ["4", None])
    .station("asdz", "Amsterdam Zuid", [None])
    .trip("IC 3567", [("ut", "5a", "23:50", "23:52"), ("asd", "4", "24:17")])
    .trip("IC 3570", [("ut", "11a", "14:34"), ("asd", "4", "15:00")])
    .trip("M52 1", [("asd", None, "24:25"), ("asdz", None, "24:37")])
    .walk("ut", "5a", "11a", horizontal_m=120, stairs_down_rise_m=6, stairs_up_rise_m=6)
    .rule("ut", "5a", "11a", 2, min_s=180)
    .rule("asd", "4", None, 3, from_trip="IC 3567", to_trip="M52 1")
    .build()
)
SNAP = NET.snapshot


def test_creates_complexes_and_platforms_with_string_codes_and_metro_without_codes() -> None:
    assert [c.id for c in SNAP.complexes] == ["stoparea:ut", "stoparea:asd", "stoparea:asdz"]
    assert SNAP.complexes[0].standard_change_s == 240
    assert [p.id for p in SNAP.platforms] == ["ut-5a", "ut-11a", "asd-4", "asd-m", "asdz-m"]
    assert SNAP.platforms[NET.platform_idx("asd", None)].mode == "metro"


def test_names_stops_of_other_modes_and_takes_another_mode_config() -> None:
    modes = TEST_MODE_CONFIG.model_copy(update={"cross_mode_change_s": 240})
    net = (
        network(modes=modes)
        .station("hs", "Den Haag HS", ["1", None, ("1", "tram"), (None, "tram")])
        .station("t", "Tram stop", ["A", None], mode="tram")
        .trip("T 1", [("hs", None, "08:00"), ("t", None, "08:10")], mode="tram")
        .trip("T 2", [("hs", "1", "08:20"), ("t", ("A", "tram"), "08:30")], mode="tram")
        .walk("hs", "1", (None, "tram"), horizontal_m=200)
        .build()
    )
    snap = net.snapshot
    assert snap.modes is modes
    assert [(p.id, p.code, p.mode) for p in snap.platforms] == [
        ("hs-1", "1", "rail"),
        ("hs-m", None, "metro"),
        ("hs-tram-1", "1", "tram"),
        ("hs-tram", None, "tram"),
        ("t-tram-A", "A", "tram"),
        ("t-tram", None, "tram"),
    ]
    assert net.platform_idx("hs", (None, "tram")) == 3
    assert net.platform_idx("t", ("A", "tram")) == 4

    def stops(label: str) -> list[str]:
        t = snap.trips[net.trip_idx(label)]
        return [
            snap.platforms[int(snap.events.platform_idx[e])].id
            for e in range(t.first_event, t.first_event + t.event_count)
        ]

    # A rail trip has no tram stop to look at first; it falls back to the plain name ...
    with pytest.raises(KeyError, match="unknown platform 't-A'"):
        network().station("t", "T", ["A"], mode="tram").trip(
            "IC 1", [("t", "A", "08:00"), ("t", "A", "08:10")]
        ).build()
    # ... while a tram trip finds the tram stops by code first.
    assert stops("T 1") == ["hs-tram", "t-tram"]
    assert stops("T 2") == ["hs-tram-1", "t-tram-A"]
    assert [t.train_number for t in snap.trips] == [None, None]
    pair = net.stations["stoparea:hs"].pairs[0]
    assert (pair.from_platform_id, pair.to_platform_id) == ("hs-1", "hs-tram")


def test_builds_trips_with_train_numbers_routes_and_grouped_stop_events() -> None:
    assert [t.train_number for t in SNAP.trips] == ["3567", "3570", None]
    assert [r.id for r in SNAP.routes] == ["R_IC_rail", "R_M52_metro"]
    t = SNAP.trips[NET.trip_idx("IC 3570")]
    assert t.first_event == 2
    assert SNAP.events.platform_idx[t.first_event] == NET.platform_idx("ut", "11a")
    assert SNAP.events.length == 6
    assert SNAP.service_dates == ("20261211",)


def test_handles_times_past_midnight_and_blocks_boarding_at_the_last_stop() -> None:
    last = SNAP.trips[0].first_event + 1
    assert SNAP.events.arrival[last] == NET.time("24:17")
    assert NET.time("24:17") - NET.time("23:52") == 25 * 60
    assert SNAP.events.pickup[last] == 1
    assert SNAP.events.drop_off[0] == 1


def test_marks_the_stops_a_trip_names_as_approximate_and_every_other_as_a_timing_point() -> None:
    net = (
        network()
        .station("a", "A", [("A", "bus")], mode="bus")
        .station("b", "B", [("A", "bus")], mode="bus")
        .station("c", "C", [("A", "bus")], mode="bus")
        .trip(
            "BUS 1",
            [("a", "A", "10:00"), ("b", "A", "10:05"), ("c", "A", "10:10")],
            mode="bus",
            approximate=("b",),
        )
        .trip("BUS 2", [("c", "A", "11:00"), ("a", "A", "11:10")], mode="bus")
        .build()
    )
    assert net.snapshot.events.timepoint.tolist() == [1, 0, 1, 1, 1]
    assert SNAP.events.timepoint.tolist() == [1] * SNAP.events.length
    with pytest.raises(ValueError, match=r"does not stop at \['x'\]"):
        network().trip("BUS 3", [("a", "A", "10:00"), ("b", "A", "10:05")], approximate=("x",))


def test_records_change_rules_with_trip_specific_ones_resolved() -> None:
    assert (SNAP.change_rules[0].transfer_type, SNAP.change_rules[0].min_transfer_time_s) == (
        2,
        180,
    )
    r = SNAP.change_rules[1]
    assert (r.transfer_type, r.from_trip_idx, r.to_trip_idx) == (3, 0, 2)


def test_emits_station_artefacts_for_stations_with_walks_only() -> None:
    assert list(NET.stations) == ["stoparea:ut"]
    path = NET.stations["stoparea:ut"].pairs[0].paths[0]
    assert (path.horizontal_m, path.geometry) == (120, "heuristic")


def test_rejects_mistakes_in_the_description() -> None:
    with pytest.raises(ValueError, match="twice"):
        network().station("a", "A", ["1"]).station("a", "A", ["1"])
    with pytest.raises(ValueError, match="twice"):
        (
            network()
            .station("a", "A", ["1"])
            .trip("X 1", [("a", "1", "10:00"), ("a", "1", "10:05")])
            .trip("X 1", [("a", "1", "11:00"), ("a", "1", "11:05")])
        )
    with pytest.raises(ValueError, match="at least 2"):
        network().trip("X 1", [("a", "1", "10:00")])
    backwards = (
        network().station("a", "A", ["1"]).trip("X 1", [("a", "1", "10:00"), ("a", "1", "09:00")])
    )
    with pytest.raises(ValueError, match="backwards"):
        backwards.build()
    unknown = (
        network().station("a", "A", ["1"]).trip("X 1", [("a", "1", "10:00"), ("a", "2", "10:05")])
    )
    with pytest.raises(KeyError, match="unknown platform 'a-2'"):
        unknown.build()
    with pytest.raises(KeyError, match="unknown trip"):
        NET.trip_idx("nope")
    with pytest.raises(KeyError, match="unknown platform"):
        NET.platform_idx("zz", "1")


def test_builds_an_empty_network_without_failing() -> None:
    empty = network().build()
    assert len(empty.snapshot.trips) == 0
    assert empty.snapshot.valid_from == 0


def test_dst_days_have_their_own_offsets_and_buckets() -> None:
    """CLAUDE.md rule 2. A DSL network has one fixed UTC offset. A summer-time service day
    (Monday 30 March 2026, UTC+2) starts two hours before UTC midnight, and its morning peak
    starts at 06:30 local = 04:30 UTC; a winter service day (Friday 27 March 2026, UTC+1) runs
    past 24:00. The switch days themselves are covered by the time_ams tests in
    test_basics.py."""
    summer = network("20260330", utc_offset_h=2)
    winter = network("20260327", utc_offset_h=1)
    assert service_day_origin("20260330", 2) == days_from_civil(2026, 3, 30) * 86400 - 7200
    assert summer.build().time("06:30") - (days_from_civil(2026, 3, 30) * 86400) == 4 * 3600 + 1800
    assert time_bucket(days_from_civil(2026, 3, 30) * 86400 + 4 * 3600 + 1800) == "weekday-peak"
    assert time_bucket(days_from_civil(2026, 3, 30) * 86400 + 4 * 3600 + 1799) == "weekday-offpeak"
    assert winter.build().time("25:00") - winter.build().time("00:00") == 25 * 3600
