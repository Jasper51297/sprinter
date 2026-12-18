"""GTFS -> snapshot builder, including interchange merging and change-rule mapping."""

from __future__ import annotations

import json
import math
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from change_time_files import change_time_rows, write_change_times
from feeds import NETWORK, write_feed
from sprinter_contracts.modes import load_mode_config
from sprinter_data.gtfs.timeutil import epoch_to_local
from sprinter_data.ns.change_times import ChangeTimes, ChangeTimesError, load_change_times
from sprinter_data.snapshot import build
from sprinter_data.snapshot.arrow_io import SnapshotError, read_snapshot
from sprinter_data.verify.load import load_snapshot

REPO = Path(__file__).resolve().parents[2]
MODES = load_mode_config(REPO / "config" / "modes.yaml")


@pytest.fixture
def built(tmp_path: Path) -> tuple[build.BuildReport, dict[str, list[dict]]]:  # type: ignore[type-arg]
    feed = write_feed(tmp_path / "feed.zip", NETWORK)
    report = build.build_snapshot(feed, tmp_path / "snap", modes=MODES)
    _, tables = read_snapshot(tmp_path / "snap")
    return report, {name: t.to_pylist() for name, t in tables.tables.items()}


def test_keeps_rail_and_metro_only(built: tuple[build.BuildReport, dict]) -> None:  # type: ignore[type-arg]
    _, t = built
    assert {r["route_id"] for r in t["routes"]} == {"R_IC", "R_SPR", "R_M"}
    assert all("TBUS" not in r["trip_id"] for r in t["trips"])


def test_expands_trips_per_service_date(built: tuple[build.BuildReport, dict]) -> None:  # type: ignore[type-arg]
    report, t = built
    ids = [r["trip_id"] for r in t["trips"]]
    assert "T5015@20261214" in ids and "T5015@20261215" in ids
    assert report.manifest.service_dates == ["20261214", "20261215"]
    assert report.dropped_short_trips == 2  # TSHORT on both days


def test_merges_metro_area_into_nearby_rail_station(built: tuple[build.BuildReport, dict]) -> None:  # type: ignore[type-arg]
    report, t = built
    names = {c["complex_id"]: c for c in t["complexes"]}
    assert "stoparea:rtdm" not in names  # merged into the NS station
    assert report.merged_stop_areas == {"stoparea:rtd": ["stoparea:rtd", "stoparea:rtdm"]}
    rtd = list(names).index("stoparea:rtd")
    rtd_platforms = {p["platform_id"] for p in t["platforms"] if p["complex_idx"] == rtd}
    assert rtd_platforms == {"RTD6", "RTD13", "RTD14", "RTDM"}
    assert names["stoparea:rtd"]["iff_code"] == "rtd"


def test_does_not_merge_far_apart_same_name_areas(built: tuple[build.BuildReport, dict]) -> None:  # type: ignore[type-arg]
    _, t = built
    onbekend = [c for c in t["complexes"] if c["name"] == "Onbekend"]
    assert len(onbekend) == 2
    assert all(c["iff_code"] is None for c in onbekend)  # metro: no NS code


def test_platform_codes_modes_and_train_numbers(built: tuple[build.BuildReport, dict]) -> None:  # type: ignore[type-arg]
    _, t = built
    by_id = {p["platform_id"]: p for p in t["platforms"]}
    assert by_id["RTD14"]["code"] == "14" and by_id["RTD14"]["mode"] == "rail"
    assert by_id["RTDM"]["code"] is None and by_id["RTDM"]["mode"] == "metro"
    trains = {r["gtfs_trip_id"]: r["train_number"] for r in t["trips"]}
    assert trains["T5015"] == "5015" and trains["TM"] is None  # metro has no train number


def test_absolute_times_past_midnight_and_coalesced(built: tuple[build.BuildReport, dict]) -> None:  # type: ignore[type-arg]
    _, t = built
    trip_idx = [r["trip_id"] for r in t["trips"]].index("TLATE@20261214")
    ev = [e for e in t["stop_events"] if e["trip_idx"] == trip_idx]
    assert epoch_to_local(ev[-1]["arrival"]).isoformat() == "2026-12-15T00:15:00+01:00"
    first = [r["trip_id"] for r in t["trips"]].index("T28527@20261214")
    ev0 = next(e for e in t["stop_events"] if e["trip_idx"] == first)
    assert ev0["arrival"] == ev0["departure"]  # empty arrival filled from departure


def test_maps_change_rules(built: tuple[build.BuildReport, dict]) -> None:  # type: ignore[type-arg]
    report, t = built
    rules = t["change_rules"]
    generic = [r for r in rules if r["from_trip_idx"] == -1 and r["to_trip_idx"] == -1]
    assert len(generic) == 1 and generic[0]["min_transfer_time_s"] == 180
    timed = [r for r in rules if r["transfer_type"] == 1]
    assert len(timed) == 2  # one per service date, same-date instances
    trips = [r["trip_id"] for r in t["trips"]]
    for r in timed:
        assert trips[r["from_trip_idx"]].split("@")[1] == trips[r["to_trip_idx"]].split("@")[1]
    assert len([r for r in rules if r["transfer_type"] == 3 and r["to_trip_idx"] == -1]) == 2
    assert len([r for r in rules if r["from_trip_idx"] == -1 and r["to_trip_idx"] != -1]) == 2
    assert report.skipped_transfer_rows == {
        "stop_not_a_snapshot_platform": 1,
        "route_level_unsupported": 1,
    }


def test_explicit_dates_and_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    feed = write_feed(tmp_path / "feed.zip", NETWORK)
    out = tmp_path / "s"
    assert build.main(["--gtfs", str(feed), "--out", str(out), "--dates", "20261215"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["snapshot_id"] == "test-1-20261215-20261215"
    assert printed["merged_stop_areas"] == 1
    # The committed change-times file is read by default; it knows all three NS stations.
    assert printed["complexes_with_change_time"] == 3
    assert printed["iff_codes_without_change_time"] == []
    times = write_change_times(tmp_path / "ct.csv", {"ut": 120})
    args = ["--gtfs", str(feed), "--out", str(tmp_path / "s2"), "--change-times", str(times)]
    assert build.main(args) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["iff_codes_without_change_time"] == ["rtd", "sdm"]


def test_rejects_feed_without_matching_trips(tmp_path: Path) -> None:
    feed = write_feed(tmp_path / "feed.zip", NETWORK)
    with pytest.raises(SnapshotError, match="no trips"):
        build.build_snapshot(feed, tmp_path / "s", modes=MODES, dates=[date(2027, 1, 1)])


def test_rejects_stop_times_without_times(tmp_path: Path) -> None:
    files = dict(NETWORK)
    files["stop_times.txt"] = NETWORK["stop_times.txt"].replace("RTD6,08:03:00,08:05:00", "RTD6,,")
    feed = write_feed(tmp_path / "feed.zip", files)
    with pytest.raises(SnapshotError, match="interpolation"):
        build.build_snapshot(feed, tmp_path / "s", modes=MODES)


def _with_timepoints(values: list[str]) -> dict[str, str]:
    """NETWORK with a timepoint column: the n-th stop time row gets values[n] (or empty)."""
    files = dict(NETWORK)
    lines = NETWORK["stop_times.txt"].strip().splitlines()
    rows = [lines[0] + ",timepoint"]
    for i, line in enumerate(lines[1:]):
        rows.append(f"{line},{values[i] if i < len(values) else ''}")
    files["stop_times.txt"] = "\n".join(rows) + "\n"
    return files


def test_timepoints_are_kept_and_an_empty_one_means_exact(tmp_path: Path) -> None:
    feed = write_feed(tmp_path / "feed.zip", _with_timepoints(["1", "0", "", " 0 "]))
    build.build_snapshot(feed, tmp_path / "s", modes=MODES, dates=[date(2026, 12, 14)])
    snap = load_snapshot(tmp_path / "s")
    trip = next(t for t in snap.trips if t.gtfs_trip_id == "T5015")
    first = trip.first_event
    assert snap.events.timepoint[first : first + 3].tolist() == [1, 0, 1]
    other = next(t for t in snap.trips if t.gtfs_trip_id == "T28527")
    assert snap.events.timepoint[other.first_event] == 0
    # Without the column every stop time is exact.
    plain = write_feed(tmp_path / "plain.zip", NETWORK)
    build.build_snapshot(plain, tmp_path / "p", modes=MODES, dates=[date(2026, 12, 14)])
    assert set(load_snapshot(tmp_path / "p").events.timepoint.tolist()) == {1}


def test_rejects_a_timepoint_other_than_0_1_or_empty(tmp_path: Path) -> None:
    feed = write_feed(tmp_path / "feed.zip", _with_timepoints(["1", "2"]))
    with pytest.raises(SnapshotError, match="timepoint '2'"):
        build.build_snapshot(feed, tmp_path / "s", modes=MODES, dates=[date(2026, 12, 14)])


def test_long_feeds_need_explicit_dates(tmp_path: Path) -> None:
    files = dict(NETWORK)
    files["calendar.txt"] = """
service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date
S1,1,1,1,1,1,1,1,20261201,20271201
"""
    feed = write_feed(tmp_path / "feed.zip", files)
    with pytest.raises(SnapshotError, match="explicit --dates"):
        build.build_snapshot(feed, tmp_path / "s", modes=MODES)


def test_short_calendar_ranges_are_expanded(tmp_path: Path) -> None:
    files = {k: v for k, v in NETWORK.items() if k != "calendar_dates.txt"}
    files["calendar.txt"] = """
service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date
S1,1,1,0,0,0,0,0,20261214,20261215
"""
    feed = write_feed(tmp_path / "feed.zip", files)
    report = build.build_snapshot(feed, tmp_path / "s", modes=MODES)
    assert report.manifest.service_dates == ["20261214", "20261215"]


def test_feed_without_dates_is_rejected(tmp_path: Path) -> None:
    files = {k: v for k, v in NETWORK.items() if k != "calendar_dates.txt"}
    feed = write_feed(tmp_path / "feed.zip", files)
    with pytest.raises(SnapshotError, match="no service dates"):
        build.build_snapshot(feed, tmp_path / "s", modes=MODES)


def test_feed_without_transfers_or_info(tmp_path: Path) -> None:
    files = {k: v for k, v in NETWORK.items() if k not in {"transfers.txt", "feed_info.txt"}}
    feed = write_feed(tmp_path / "feed.zip", files)
    report = build.build_snapshot(feed, tmp_path / "s", modes=MODES)
    assert report.manifest.source.feed_version is None
    assert report.skipped_transfer_rows == {}


def test_ensure_snapshot_caches_and_rebuilds(tmp_path: Path) -> None:
    feed = write_feed(tmp_path / "feed.zip", NETWORK)
    out = tmp_path / "s"
    first = build.ensure_snapshot(feed, out, MODES)
    mtime = (out / "trips.arrow").stat().st_mtime_ns
    again = build.ensure_snapshot(feed, out, MODES)
    assert again.snapshot_id == first.snapshot_id
    assert (out / "trips.arrow").stat().st_mtime_ns == mtime  # cached, not rebuilt
    (out / "build-stamp.json").write_text("{}")
    build.ensure_snapshot(feed, out, MODES)
    stamp = json.loads((out / "build-stamp.json").read_text())
    assert stamp["builder_version"] == build.BUILDER_VERSION


def test_without_change_times_every_station_time_is_unknown(
    built: tuple[build.BuildReport, dict],  # type: ignore[type-arg]
) -> None:
    report, t = built
    assert {c["standard_change_s"] for c in t["complexes"]} == {-1}
    assert report.manifest.attribution == build.ATTRIBUTION
    assert report.with_change_time == 0
    assert report.without_change_time == ["rtd", "sdm", "ut"]


def test_change_times_fill_ns_stations_by_code(tmp_path: Path) -> None:
    """Decision D28: complexes with an IFF code get NS's standard change time; metro-only
    complexes and stations the file does not list keep -1 (unknown)."""
    feed = write_feed(tmp_path / "feed.zip", NETWORK)
    times = ChangeTimes(tuple(change_time_rows({"rtd": 300, "ut": 120})), "0" * 64)
    report = build.build_snapshot(feed, tmp_path / "s", modes=MODES, change_times=times)
    _, tables = read_snapshot(tmp_path / "s")
    by_id = {c["complex_id"]: c for c in tables.tables["complexes"].to_pylist()}
    assert by_id["stoparea:rtd"]["standard_change_s"] == 300  # merged with its metro area
    assert by_id["stoparea:ut"]["standard_change_s"] == 120
    assert by_id["stoparea:sdm"]["standard_change_s"] == -1  # not in the file
    metro_only = [c for c in by_id.values() if c["iff_code"] is None]
    assert metro_only and all(c["standard_change_s"] == -1 for c in metro_only)
    assert report.with_change_time == 2
    assert report.without_change_time == ["sdm"]
    assert report.manifest.attribution == [*build.ATTRIBUTION, build.CHANGE_TIMES_ATTRIBUTION]
    # The engine reads them as the complexes' official station times (-1 becomes None).
    engine_view = {c.id: c.standard_change_s for c in load_snapshot(tmp_path / "s").complexes}
    assert engine_view["stoparea:rtd"] == 300
    assert engine_view["stoparea:sdm"] is None


def test_ensure_snapshot_rebuilds_when_the_change_times_change(tmp_path: Path) -> None:
    feed = write_feed(tmp_path / "feed.zip", NETWORK)
    path = write_change_times(tmp_path / "ct.csv")
    out = tmp_path / "s"
    build.ensure_snapshot(feed, out, MODES, path)
    stamp = json.loads((out / "build-stamp.json").read_text())
    assert stamp["change_times_sha256"] == load_change_times(path).sha256
    mtime = (out / "complexes.arrow").stat().st_mtime_ns
    build.ensure_snapshot(feed, out, MODES, path)
    assert (out / "complexes.arrow").stat().st_mtime_ns == mtime  # same file: cached
    write_change_times(path, {"rtd": 240, "sdm": 300, "ut": 300})
    build.ensure_snapshot(feed, out, MODES, path)
    rebuilt = json.loads((out / "build-stamp.json").read_text())
    assert rebuilt["change_times_sha256"] != stamp["change_times_sha256"]
    rtd = next(c for c in load_snapshot(out).complexes if c.id == "stoparea:rtd")
    assert rtd.standard_change_s == 240


def test_ensure_snapshot_refuses_a_missing_or_invalid_change_times_file(tmp_path: Path) -> None:
    """Fixture builds (tests, verify, codegen) fail loudly instead of planning without them."""
    feed = write_feed(tmp_path / "feed.zip", NETWORK)
    with pytest.raises(FileNotFoundError):
        build.ensure_snapshot(feed, tmp_path / "s", MODES, tmp_path / "absent.csv")
    bad = tmp_path / "bad.csv"
    bad.write_text("# Licence: CC0 1.0\ncode,name,change_s\nut,Utrecht,7\n", encoding="utf-8")
    with pytest.raises(ChangeTimesError, match="whole minutes"):
        build.ensure_snapshot(feed, tmp_path / "s", MODES, bad)
    assert not (tmp_path / "s").exists()


def _area(
    stop_id: str,
    mode: str,
    north_m: float = 0.0,
    *,
    name: str | None = None,
    iff: str | None = None,
) -> dict[str, Any]:
    """A stop area ``north_m`` metres north of (52.0, 5.0); straight north, so the builder's
    distance between two of them is the difference of their ``north_m``."""
    return {
        "stop_id": stop_id,
        "stop_name": name or f"Name of {stop_id}",
        "lat": 52.0 + north_m / 110_540.0,
        "lon": 5.0,
        "mode": mode,
        "iff": iff,
    }


def test_merge_interchanges_unit() -> None:
    areas = [
        _area("r", "rail", iff="x"),
        _area("m", "metro", 110.0),
        _area("far", "metro", 1100.0),
    ]
    assert build.merge_interchanges(areas) == {"r": "r", "m": "r", "far": "far"}
    assert build.merge_interchanges([areas[1]]) == {"m": "m"}  # no rail at all


@pytest.mark.parametrize(
    ("mode", "target", "radius"),
    [
        ("metro", "rail", build.METRO_TO_RAIL_M),
        ("tram", "rail", build.TRAM_TO_RAIL_M),
        ("tram", "metro", build.TRAM_TO_METRO_M),
    ],
)
@pytest.mark.parametrize("delta", [-0.5, 0.5])
def test_each_radius_is_inclusive_up_to_its_edge(
    mode: str, target: str, radius: float, delta: float
) -> None:
    """Decisions D11 and D31: metro joins rail within 250 m; tram joins rail within 320 m,
    else metro within 200 m."""
    areas = [_area("a", target), _area("b", mode, radius + delta)]
    joined = delta < 0
    assert build.merge_interchanges(areas)["b"] == ("a" if joined else "b")
    joins = build.interchange_joins(areas)
    if joined:
        (j,) = joins
        assert (j.area, j.joins, j.rule.value) == ("b", "a", f"{mode}-{target}")
        assert j.distance_m == pytest.approx(radius + delta)
    else:
        assert joins == []


def test_a_metro_area_uses_its_own_radius_not_the_tram_radius() -> None:
    areas = [_area("r", "rail"), _area("m", "metro", 260.0)]
    assert build.merge_interchanges(areas) == {"r": "r", "m": "m"}


def test_a_tram_area_joins_the_nearest_rail_area_before_any_metro_area() -> None:
    """A tram stop 300 m from a station and 50 m from a metro stop joins the station; the metro
    stop, 350 m from the station, stays apart."""
    areas = [_area("r", "rail"), _area("t", "tram", 300.0), _area("m", "metro", 350.0)]
    assert build.merge_interchanges(areas) == {"r": "r", "t": "r", "m": "m"}
    assert [(j.area, j.rule) for j in build.interchange_joins(areas)] == [
        ("t", build.JoinRule.TRAM_RAIL)
    ]


def test_a_tram_area_joins_the_nearest_of_several_areas() -> None:
    areas = [_area("r1", "rail"), _area("t", "tram", 200.0), _area("r2", "rail", 390.0)]
    assert build.merge_interchanges(areas)["t"] == "r2"  # 190 m against 200 m
    tie = [_area("m2", "metro"), _area("t", "tram", 100.0), _area("m1", "metro")]
    assert build.merge_interchanges(tie) == {"m1": "m1", "m2": "m2", "t": "m1"}  # smaller id


def test_a_tram_area_joins_a_station_through_its_metro_area() -> None:
    areas = [_area("r", "rail"), _area("m", "metro", 240.0), _area("t", "tram", 430.0)]
    assert build.merge_interchanges(areas) == {"r": "r", "m": "r", "t": "r"}


def test_tram_areas_join_each_other_only_by_name() -> None:
    near_other_name = [_area("t1", "tram"), _area("t2", "tram", 10.0)]
    assert build.merge_interchanges(near_other_name) == {"t1": "t1", "t2": "t2"}
    for delta, joined in ((-0.5, True), (0.5, False)):
        same_name = [
            _area("t1", "tram", name="Haagse Markt"),
            _area("t2", "tram", build.SAME_NAME_M + delta, name="Haagse  markt"),
        ]
        assert build.merge_interchanges(same_name)["t2"] == ("t1" if joined else "t2")


@pytest.mark.parametrize(
    ("areas", "representative"),
    [
        # An NS code first, then rail, metro and tram, each time the smallest id. Areas of
        # one mode join each other only by name.
        (
            [
                _area("a", "tram", 10.0),
                _area("b", "metro", 20.0),
                _area("c", "rail", name="X"),
                _area("d", "rail", 5.0, name="X", iff="x"),
            ],
            "d",
        ),
        ([_area("a", "tram", 10.0), _area("b", "metro", 20.0), _area("c", "rail")], "c"),
        (
            [
                _area("a", "tram", 10.0),
                _area("c", "metro", name="X"),
                _area("b", "metro", 20.0, name="X"),
            ],
            "b",
        ),
        ([_area("b", "tram", name="X"), _area("a", "tram", 30.0, name="X")], "a"),
    ],
)
def test_the_representative_is_never_an_area_of_a_later_mode(
    areas: list[dict[str, Any]], representative: str
) -> None:
    """Decision D31: favourites store complex ids, so a tram area with a smaller id never takes
    over a station or metro complex."""
    assert set(build.merge_interchanges(areas).values()) == {representative}


@pytest.mark.parametrize(
    ("modes", "expected"),
    [(["tram", "metro"], "metro"), (["tram", "rail"], "rail"), (["tram"], "tram")],
)
def test_area_mode_is_the_first_mode_of_its_platforms(modes: list[str], expected: str) -> None:
    assert build.area_mode(modes) == expected


def test_area_mode_needs_a_platform() -> None:
    with pytest.raises(SnapshotError):
        build.area_mode([])


@pytest.mark.parametrize(
    ("stop_names", "expected"),
    [
        (["Maassluis, Maassluis Centrum", "Maassluis, Maassluis Centrum"], "Maassluis Centrum"),
        (["Maassluis, Steendijkpolder"], "Maassluis Steendijkpolder"),
        (["Hoek van Holland, Hoek van Holland Strand"], "Hoek van Holland Strand"),
        (["Amsterdam, noord"], "Amsterdam noord"),
        (["Zuidplein"], "Zuidplein"),
        ([", Beurs"], "Beurs"),
        (["Onbekend"], None),
        (["Rotterdam, Onbekend"], "Rotterdam Onbekend"),
        (["Maassluis, Centrum", "Vlaardingen, Centrum"], None),
        (["", None, "  "], None),
        ([], None),
    ],
)
def test_name_from_stops(stop_names: list[str | None], expected: str | None) -> None:
    assert build.name_from_stops(stop_names) == expected


def test_unnamed_stop_areas_take_their_stops_name(tmp_path: Path) -> None:
    """GTFS-NL names some RET stop areas 'Onbekend'; their stops carry the real name
    ('Maassluis, Steendijkpolder'). The complex takes that name, and the area name 'Onbekend'
    no longer appears; an area whose stops name no place keeps it."""
    files = dict(NETWORK)
    files["stops.txt"] = (
        NETWORK["stops.txt"]
        .replace(
            "FARM,,Onbekend,51.9900,4.6000,0,stoparea:far,",
            'FARM,,"Maassluis, Steendijkpolder",51.9900,4.6000,0,stoparea:far,',
        )
        .replace(
            "FAR2M,,Onbekend,52.1000,4.3000,0,stoparea:far2,",
            'FAR2M,,"Vlaardingen, Vlaardingen Centrum",52.1000,4.3000,0,stoparea:far2,',
        )
    )
    feed = write_feed(tmp_path / "feed.zip", files)
    report = build.build_snapshot(feed, tmp_path / "snap", modes=MODES)
    _, tables = read_snapshot(tmp_path / "snap")
    names = {r["complex_id"]: r["name"] for r in tables.tables["complexes"].to_pylist()}
    assert names["stoparea:far"] == "Maassluis Steendijkpolder"
    assert names["stoparea:far2"] == "Vlaardingen Centrum"
    assert "Onbekend" not in names.values()
    assert report.renamed_stop_areas == {
        "stoparea:far": "Maassluis Steendijkpolder",
        "stoparea:far2": "Vlaardingen Centrum",
    }


def test_unnamed_areas_close_together_merge_only_by_their_real_names(tmp_path: Path) -> None:
    """Two 'Onbekend' areas 100 m apart are different stations unless their stops share a
    name: the merge by name uses the names their stops gave them."""
    files = dict(NETWORK)
    files["stops.txt"] = (
        NETWORK["stops.txt"]
        .replace(
            "stoparea:far2,,Onbekend,52.1000,4.3000,1,,",
            "stoparea:far2,,Onbekend,51.9909,4.6000,1,,",
        )
        .replace(
            "FARM,,Onbekend,51.9900,4.6000,0,stoparea:far,",
            'FARM,,"Maassluis, Centrum",51.9900,4.6000,0,stoparea:far,',
        )
        .replace(
            "FAR2M,,Onbekend,52.1000,4.3000,0,stoparea:far2,",
            'FAR2M,,"Maassluis, West",51.9909,4.6000,0,stoparea:far2,',
        )
    )
    feed = write_feed(tmp_path / "feed.zip", files)
    report = build.build_snapshot(feed, tmp_path / "snap", modes=MODES)
    _, tables = read_snapshot(tmp_path / "snap")
    names = {r["complex_id"]: r["name"] for r in tables.tables["complexes"].to_pylist()}
    assert names["stoparea:far"] == "Maassluis Centrum"
    assert names["stoparea:far2"] == "Maassluis West"
    assert "stoparea:far" not in report.merged_stop_areas


def test_merged_stop_areas_with_other_names_become_other_names(tmp_path: Path) -> None:
    """Decision D31: a merged stop area named differently from its complex gives the complex
    another name; one with the complex's own name does not."""
    files = dict(NETWORK)
    files["stops.txt"] = NETWORK["stops.txt"].replace(
        "stoparea:rtdm,Rotterdam,Rotterdam Centraal,", "stoparea:rtdm,Rotterdam,Centraal Station,"
    )
    feed = write_feed(tmp_path / "feed.zip", files)
    build.build_snapshot(feed, tmp_path / "snap", modes=MODES)
    snap = load_snapshot(tmp_path / "snap")
    by_id = {c.id: c for c in snap.complexes}
    assert by_id["stoparea:rtd"].name == "Rotterdam Centraal"
    assert by_id["stoparea:rtd"].other_names == ("Centraal Station",)
    assert all(c.other_names == () for c in snap.complexes if c.id != "stoparea:rtd")


def test_a_merged_area_with_the_same_name_adds_no_other_name(
    built: tuple[build.BuildReport, dict],
) -> None:  # type: ignore[type-arg]
    _, t = built
    assert t["complex_names"] == []  # stoparea:rtdm is also named "Rotterdam Centraal"


def _with_trams() -> dict[str, str]:
    """NETWORK plus a tram line: 'Weena' 299 m from Rotterdam Centraal's train stop area, and
    'Keizerstraat' 188 m from the metro area stoparea:far, then 'Lonely', far from both."""
    files = dict(NETWORK)

    def add(name: str, rows: str) -> None:
        files[name] = NETWORK[name].rstrip() + "\n" + rows.strip() + "\n"

    add("routes.txt", "R_T,RET,23,,0")
    add(
        "stops.txt",
        """
stoparea:weena,,Weena,51.9222,4.4690,1,,
WEENA1,,Weena,51.9222,4.4690,0,stoparea:weena,A
stoparea:keizer,,Keizerstraat,51.9917,4.6000,1,,
KEIZER1,,Keizerstraat,51.9917,4.6000,0,stoparea:keizer,
stoparea:lonely,,Lonely,52.0500,4.5000,1,,
LONELY1,,Lonely,52.0500,4.5000,0,stoparea:lonely,
""",
    )
    add("trips.txt", "R_T,S1,TT1,RET:23:1,Lonely,,,")
    add(
        "stop_times.txt",
        """
TT1,1,WEENA1,08:00:00,08:00:00,0,1
TT1,2,KEIZER1,08:20:00,08:20:00,0,0
TT1,3,LONELY1,08:40:00,08:40:00,1,0
""",
    )
    return files


def test_tram_stop_areas_join_stations_and_metro_areas(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Decision D31 on a built snapshot: a tram area joins the station 299 m away and another
    the metro area 188 m away; their names become other names of those complexes, and the build
    report lists every join."""
    feed = write_feed(tmp_path / "feed.zip", _with_trams())
    report = build.build_snapshot(feed, tmp_path / "snap", modes=MODES)
    snap = load_snapshot(tmp_path / "snap")
    by_id = {c.id: c for c in snap.complexes}
    assert "stoparea:weena" not in by_id and "stoparea:keizer" not in by_id
    assert by_id["stoparea:rtd"].other_names == ("Weena",)
    assert by_id["stoparea:far"].other_names == ("Keizerstraat",)
    assert by_id["stoparea:lonely"].other_names == ()
    weena = next(p for p in snap.platforms if p.id == "WEENA1")
    assert (snap.complexes[weena.complex_idx].id, weena.mode, weena.code) == (
        "stoparea:rtd",
        "tram",
        "A",
    )
    assert report.merged_stop_areas == {
        "stoparea:far": ["stoparea:far", "stoparea:keizer"],
        "stoparea:rtd": ["stoparea:rtd", "stoparea:rtdm", "stoparea:weena"],
    }
    rules = {(j.area, j.joins): (j.rule, round(j.distance_m)) for j in report.area_joins}
    assert rules == {
        ("stoparea:keizer", "stoparea:far"): (build.JoinRule.TRAM_METRO, 188),
        ("stoparea:rtd", "stoparea:rtdm"): (build.JoinRule.SAME_NAME, 46),
        ("stoparea:rtdm", "stoparea:rtd"): (build.JoinRule.METRO_RAIL, 46),
        ("stoparea:weena", "stoparea:rtd"): (build.JoinRule.TRAM_RAIL, 298),
    }
    assert build.main(["--gtfs", str(feed), "--out", str(tmp_path / "cli")]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert (
        "stoparea:weena (Weena) -> stoparea:rtd (Rotterdam Centraal): tram-rail, 298 m"
        in printed["area_joins"]
    )


def test_every_complex_of_the_rail_and_metro_fixture_keeps_its_id_with_trams(
    tmp_path: Path,
) -> None:
    """Decision D31: favourites store complex ids, so adding trams to the frozen timetable
    (fixture tt2027_20261214_tram) keeps every complex of tt2027_20261214, with its name and NS
    code, and only adds tram platforms to it."""

    def snapshot(fixture: str) -> Any:
        out = tmp_path / fixture
        build.ensure_snapshot(REPO / f"data/fixtures/timetables/{fixture}/gtfs.zip", out, MODES)
        return load_snapshot(out)

    rail_metro, with_trams = snapshot("tt2027_20261214"), snapshot("tt2027_20261214_tram")
    trams = {c.id: c for c in with_trams.complexes}
    assert len(trams) > len(rail_metro.complexes)
    for c in rail_metro.complexes:
        assert c.id in trams, c.id
        assert (trams[c.id].name, trams[c.id].iff_code) == (c.name, c.iff_code)

    def platforms(snap: Any) -> dict[str, tuple[str, str]]:
        return {p.id: (snap.complexes[p.complex_idx].id, p.mode) for p in snap.platforms}

    before, after = platforms(rail_metro), platforms(with_trams)
    assert {k: after[k] for k in before} == before
    assert {mode for k, (_, mode) in after.items() if k not in before} == {"tram"}


def _with_tram_areas(areas: list[tuple[str, str, float, float]]) -> dict[str, str]:
    """NETWORK plus one tram line through the given stop areas (id, name, lat, lon), each with
    one stop of the same name."""
    files = dict(NETWORK)
    stops = []
    times = []
    for n, (area, name, lat, lon) in enumerate(areas):
        stops.append(f'{area},,"{name}",{lat},{lon},1,,')
        stops.append(f'{area}-P,,"{name}",{lat},{lon},0,{area},')
        times.append(f"TT1,{n + 1},{area}-P,08:{n:02d}:00,08:{n:02d}:00,0,0")
    files["routes.txt"] = NETWORK["routes.txt"].rstrip() + "\nR_T,RET,23,,0\n"
    files["stops.txt"] = NETWORK["stops.txt"].rstrip() + "\n" + "\n".join(stops) + "\n"
    files["trips.txt"] = NETWORK["trips.txt"].rstrip() + "\nR_T,S1,TT1,RET:23:1,End,,,\n"
    files["stop_times.txt"] = NETWORK["stop_times.txt"].rstrip() + "\n" + "\n".join(times) + "\n"
    return files


def test_feed_names_that_are_not_plain_text_never_reach_the_station_picker(
    tmp_path: Path,
) -> None:
    """Stop-area names become complex names and other names, which the station picker shows:
    they follow the rules of the curated aliases (plain text, at most 60 characters). A name
    with a bidi override, a zero-width space or 61 characters is left out; a complex whose own
    name fails takes its stop-area id."""
    near = 51.9222  # 299 m south of Rotterdam Centraal: tram stops join the station
    areas = [
        ("stoparea:t1", "Weena", near, 4.4690),
        ("stoparea:t2", "Weena‮beurt", near, 4.4691),
        ("stoparea:t3", "Wee​na Zuid", near, 4.4692),
        ("stoparea:t4", "W" * 61, near, 4.4693),
        ("stoparea:t5", "W" * 60, near, 4.4694),
        ("stoparea:far1", "Lonely⁦", 52.05, 4.5),
        ("stoparea:far2", "Elsewhere", 52.06, 4.5),
    ]
    feed = write_feed(tmp_path / "feed.zip", _with_tram_areas(areas))
    report = build.build_snapshot(feed, tmp_path / "snap", modes=MODES)
    snap = load_snapshot(tmp_path / "snap")
    by_id = {c.id: c for c in snap.complexes}
    assert by_id["stoparea:rtd"].other_names == ("W" * 60, "Weena")
    assert by_id["stoparea:far1"].name == "stoparea:far1"  # its own name fails: its id
    assert by_id["stoparea:far2"].name == "Elsewhere"
    assert report.unnamed_stop_areas == [
        "stoparea:far1",
        "stoparea:t2",
        "stoparea:t3",
        "stoparea:t4",
    ]
    assert report.dropped_other_names == 0
    assert all(build.usable_name(n) for c in snap.complexes for n in (c.name, *c.other_names))


def test_a_complex_keeps_at_most_the_alias_maximum_of_other_names(tmp_path: Path) -> None:
    areas = [
        (f"stoparea:t{k:02d}", f"Tram stop {k:02d}", 51.9222, 4.4690 + k * 0.00001)
        for k in range(build.MAX_OTHER_NAMES + 2)
    ]
    feed = write_feed(tmp_path / "feed.zip", _with_tram_areas(areas))
    report = build.build_snapshot(feed, tmp_path / "snap", modes=MODES)
    rtd = next(c for c in load_snapshot(tmp_path / "snap").complexes if c.id == "stoparea:rtd")
    assert rtd.other_names == tuple(f"Tram stop {k:02d}" for k in range(build.MAX_OTHER_NAMES))
    assert report.dropped_other_names == 2


def test_stop_areas_without_a_name_build_and_join_no_area_by_name(tmp_path: Path) -> None:
    """A stop area without a name (and whose stops name none) joins no area by name and is
    named by its id; two nameless areas 30 m apart stay apart."""
    files = _with_tram_areas([("stoparea:n1", "", 52.05, 4.5), ("stoparea:n2", "", 52.0503, 4.5)])
    feed = write_feed(tmp_path / "feed.zip", files)
    report = build.build_snapshot(feed, tmp_path / "snap", modes=MODES)
    names = {c.id: c.name for c in load_snapshot(tmp_path / "snap").complexes}
    assert names["stoparea:n1"] == "stoparea:n1" and names["stoparea:n2"] == "stoparea:n2"
    assert report.unnamed_stop_areas == ["stoparea:n1", "stoparea:n2"]
    areas = [_area("a", "tram", name="x"), _area("b", "tram", 10.0, name="x")]
    areas[0]["stop_name"] = areas[1]["stop_name"] = None
    assert build.interchange_joins(areas) == []
    onbekend = [_area("a", "metro", name="Onbekend"), _area("b", "metro", 10.0, name="onbekend")]
    assert build.interchange_joins(onbekend) == []  # a placeholder names no place


def _joins_by_brute_force(areas: list[dict[str, Any]]) -> list[tuple[str, str, str]]:
    """``interchange_joins`` without the grid: every area against every other."""

    def dist(a: dict[str, Any], b: dict[str, Any]) -> float:
        return build._distance_m(a["lat"], a["lon"], b["lat"], b["lon"])

    out = []
    rules = [
        ("metro", "rail", build.METRO_TO_RAIL_M, "metro-rail"),
        ("tram", "rail", build.TRAM_TO_RAIL_M, "tram-rail"),
        ("tram", "metro", build.TRAM_TO_METRO_M, "tram-metro"),
    ]
    for a in areas:
        for mode, target, radius, rule in rules:
            among = [b for b in areas if b["mode"] == target]
            if a["mode"] != mode or not among:
                continue
            b = min(among, key=lambda b: (dist(a, b), b["stop_id"]))
            if dist(a, b) <= radius:
                out.append((a["stop_id"], b["stop_id"], rule))
                break
    for i, a in enumerate(areas):
        for b in areas[i + 1 :]:
            if a["stop_name"] == b["stop_name"] and dist(a, b) <= build.SAME_NAME_M:
                out.append((a["stop_id"], b["stop_id"], "same-name"))
    return sorted(out)


def test_the_grid_finds_exactly_the_joins_of_comparing_every_pair() -> None:
    import random

    rng = random.Random(20261217)  # noqa: S311 - test data
    areas = []
    for k in range(600):
        a = _area(f"s{k:03d}", rng.choice(["rail", "metro", "tram", "tram"]), rng.uniform(0, 4000))
        a["lon"] = 5.0 + rng.uniform(0, 0.05)  # about 3.4 km east-west
        a["stop_name"] = rng.choice(["A", "B", "C", "D"]) + str(rng.randrange(20))
        areas.append(a)
    found = [(j.area, j.joins, j.rule.value) for j in build.interchange_joins(areas)]
    assert found == _joins_by_brute_force(areas)
    assert len(found) > 100


def test_too_many_stop_areas_close_together_fail_the_build(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(build, "MAX_AREAS_NEAR", 5)
    crowd = [_area(f"s{k}", "tram", float(k)) for k in range(6)]
    with pytest.raises(SnapshotError, match="6 stop areas lie within about 320 m"):
        build.interchange_joins(crowd)
    assert build.interchange_joins(crowd[:5]) == []
    for bad in (math.nan, math.inf, None):
        nowhere = [_area("s", "tram")]
        nowhere[0]["lat"] = bad
        with pytest.raises(SnapshotError, match="no valid position"):
            build.interchange_joins(nowhere)


def test_ensure_snapshot_builds_once_when_asked_at_the_same_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Parallel tests and `make -j` ask for the same snapshot at once: one builds, the others
    wait for it and reuse it, and the directory never holds half a build."""
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor

    feed = write_feed(tmp_path / "feed.zip", NETWORK)
    real = build.build_snapshot
    calls: list[int] = []
    seen_partial: list[bool] = []
    out = tmp_path / "runtime" / "snap"
    guard = threading.Lock()

    def slow_build(*args: object, **kwargs: object) -> build.BuildReport:
        with guard:
            calls.append(1)
        report = real(*args, **kwargs)  # type: ignore[arg-type]
        time.sleep(0.2)  # the others are waiting at the lock meanwhile
        seen_partial.append(out.exists())  # the target appears only when the build is done
        return report

    monkeypatch.setattr(build, "build_snapshot", slow_build)
    with ThreadPoolExecutor(4) as pool:
        manifests = list(pool.map(lambda _: build.ensure_snapshot(feed, out, MODES), range(4)))
    assert len(calls) == 1
    assert seen_partial == [False]
    assert len({m.snapshot_id for m in manifests}) == 1
    assert (out / "build-stamp.json").exists()
    assert not (out.parent / ".snap.building").exists()
    assert build.ensure_snapshot(feed, out, MODES) == manifests[0]  # up to date: no rebuild
    assert len(calls) == 1
