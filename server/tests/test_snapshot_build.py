"""GTFS -> snapshot builder, including interchange merging and change-rule mapping."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from feeds import NETWORK, write_feed
from sprinter_contracts.modes import load_mode_config
from sprinter_data.gtfs.timeutil import epoch_to_local
from sprinter_data.snapshot import build
from sprinter_data.snapshot.arrow_io import SnapshotError, read_snapshot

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


def test_merge_interchanges_unit() -> None:
    areas = [
        {"stop_id": "r", "stop_name": "X", "lat": 52.0, "lon": 5.0, "rail": True, "iff": "x"},
        {"stop_id": "m", "stop_name": "Y", "lat": 52.001, "lon": 5.0, "rail": False, "iff": None},
        {"stop_id": "far", "stop_name": "Z", "lat": 52.01, "lon": 5.0, "rail": False, "iff": None},
    ]
    assert build.merge_interchanges(areas) == {"r": "r", "m": "r", "far": "far"}
    assert build.merge_interchanges([areas[1]]) == {"m": "m"}  # no rail at all
