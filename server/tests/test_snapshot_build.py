"""GTFS -> snapshot builder, including interchange merging and change-rule mapping."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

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


def test_merge_interchanges_unit() -> None:
    areas = [
        {"stop_id": "r", "stop_name": "X", "lat": 52.0, "lon": 5.0, "rail": True, "iff": "x"},
        {"stop_id": "m", "stop_name": "Y", "lat": 52.001, "lon": 5.0, "rail": False, "iff": None},
        {"stop_id": "far", "stop_name": "Z", "lat": 52.01, "lon": 5.0, "rail": False, "iff": None},
    ]
    assert build.merge_interchanges(areas) == {"r": "r", "m": "r", "far": "far"}
    assert build.merge_interchanges([areas[1]]) == {"m": "m"}  # no rail at all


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
