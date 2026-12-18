"""Tests for the GTFS subset tool, on a tiny synthetic feed (never real data in unit tests)."""

from __future__ import annotations

import json
import zipfile
from datetime import date
from pathlib import Path

import polars as pl
import pytest

from sprinter_data.gtfs import reader, subset

FRI = date(2026, 12, 11)
SAT = date(2026, 12, 12)


def _write_feed(path: Path, files: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, body in files.items():
            zf.writestr(name, body.strip() + "\n")
    return path


BASE: dict[str, str] = {
    "agency.txt": """
agency_id,agency_name,agency_url,agency_timezone
NS,NS,https://ns.example,Europe/Amsterdam
GVB,GVB,https://gvb.example,Europe/Amsterdam
BUS,Bus Co,https://bus.example,Europe/Amsterdam
""",
    "routes.txt": """
route_id,agency_id,route_short_name,route_type
R_RAIL,NS,IC,2
R_METRO,GVB,52,1
R_BUS,BUS,10,3
R_RAIL_IDLE,NS,SPR,2
""",
    "calendar_dates.txt": """
service_id,date,exception_type
S_FRI,20261211,1
S_SAT,20261212,1
S_OTHER,20261214,1
""",
    "trips.txt": """
route_id,service_id,trip_id,trip_short_name,shape_id
R_RAIL,S_FRI,T1,3567,SH1
R_RAIL,S_SAT,T2,3569,SH1
R_METRO,S_FRI,T3,52001,SH2
R_BUS,S_FRI,T4,10001,SH3
R_RAIL_IDLE,S_OTHER,T5,9999,SH1
""",
    "stops.txt": """
stop_id,stop_code,stop_name,location_type,parent_station,platform_code
stoparea:1,ut,Utrecht Centraal,1,,
P5a,,Utrecht Centraal,0,stoparea:1,5a
P1-2,,Utrecht Centraal,0,stoparea:1,1-2
stoparea:2,asdz,Amsterdam Zuid,1,,
P_ASDZ_3,,Amsterdam Zuid,0,stoparea:2,3
M_ASDZ,,Metro Amsterdam Zuid,0,stoparea:2,
M_OTHER,,Metro Elsewhere,0,,
B_STOP,,Bus stop,0,,
UNUSED,,Unused,0,,
""",
    "stop_times.txt": """
trip_id,stop_sequence,stop_id,arrival_time,departure_time
T1,10,P_ASDZ_3,25:01:00,25:01:00
T1,2,P5a,24:30:00,24:31:00
T2,1,P1-2,08:00:00,08:00:00
T2,2,P_ASDZ_3,08:30:00,08:30:00
T3,1,M_ASDZ,09:00:00,09:00:00
T3,2,M_OTHER,09:05:00,09:05:00
T4,1,B_STOP,10:00:00,10:00:00
T5,1,UNUSED,11:00:00,11:00:00
""",
    "transfers.txt": """
from_stop_id,to_stop_id,from_trip_id,to_trip_id,transfer_type,min_transfer_time
P5a,P1-2,T1,T2,3,
P5a,B_STOP,T1,T4,0,
P5a,P1-2,,,2,180
""",
    "feed_info.txt": """
feed_publisher_name,feed_publisher_url,feed_lang,feed_start_date,feed_end_date,feed_version
OVapi,http://ovapi.example,nl,20261211,20271211,9760
""",
    "licenses.txt": """
licensed_table_name,license_spdx_id,custom_license_url
,CC0-1.0,
shapes,ODbL-1.0,
""",
    "shapes.txt": """
shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence
SH1,52.0,5.0,1
""",
}


@pytest.fixture
def feed(tmp_path: Path) -> Path:
    return _write_feed(tmp_path / "feed.zip", BASE)


def _ids(df: pl.DataFrame, col: str) -> set[str]:
    return set(df[col].to_list())


def test_selects_modes_and_dates(feed: Path) -> None:
    tables, report = subset.build_subset(feed, [FRI, SAT], {1, 2})
    assert _ids(tables["trips.txt"], "trip_id") == {"T1", "T2", "T3"}
    assert _ids(tables["routes.txt"], "route_id") == {"R_RAIL", "R_METRO"}  # idle route dropped
    assert _ids(tables["agency.txt"], "agency_id") == {"NS", "GVB"}
    assert report.route_types == [1, 2]
    assert report.service_dates == ["20261211", "20261212"]
    assert report.feed_version == "9760"


def test_single_date_excludes_other_days(feed: Path) -> None:
    tables, _ = subset.build_subset(feed, [FRI], {2})
    assert _ids(tables["trips.txt"], "trip_id") == {"T1"}
    assert tables["calendar_dates.txt"].to_dicts() == [
        {"service_id": "S_FRI", "date": "20261211", "exception_type": "1"}
    ]


def test_values_stay_strings_and_times_beyond_midnight_survive(feed: Path) -> None:
    tables, _ = subset.build_subset(feed, [FRI, SAT], {1, 2})
    st = tables["stop_times.txt"]
    assert st.schema["arrival_time"] == pl.String
    assert "25:01:00" in st["arrival_time"].to_list()
    # sorted numerically by stop_sequence within a trip (2 before 10, not lexicographic)
    t1 = st.filter(pl.col("trip_id") == "T1")["stop_sequence"].to_list()
    assert t1 == ["2", "10"]
    codes = set(tables["stops.txt"]["platform_code"].drop_nulls().to_list())
    assert {"5a", "1-2", "3"} <= codes


def test_stops_include_used_and_their_parents_only(feed: Path) -> None:
    tables, _ = subset.build_subset(feed, [FRI, SAT], {1, 2})
    assert _ids(tables["stops.txt"], "stop_id") == {
        "stoparea:1",
        "stoparea:2",
        "P5a",
        "P1-2",
        "P_ASDZ_3",
        "M_ASDZ",
        "M_OTHER",
    }


def test_transfers_keep_only_rows_within_subset(feed: Path) -> None:
    tables, _ = subset.build_subset(feed, [FRI, SAT], {1, 2})
    rows = tables["transfers.txt"].to_dicts()
    assert {(r["from_trip_id"], r["to_trip_id"], r["transfer_type"]) for r in rows} == {
        ("T1", "T2", "3"),
        (None, None, "2"),
    }


def test_shapes_and_their_licence_row_are_dropped(feed: Path) -> None:
    tables, report = subset.build_subset(feed, [FRI], {2})
    assert "shapes.txt" not in tables
    assert tables["trips.txt"]["shape_id"].null_count() == tables["trips.txt"].height
    assert tables["licenses.txt"]["license_spdx_id"].to_list() == ["CC0-1.0"]
    assert tables["feed_info.txt"]["feed_start_date"][0] == "20261211"
    assert tables["feed_info.txt"]["feed_end_date"][0] == "20261211"
    assert "shapes.txt" in report.to_json()


def test_calendar_txt_with_exceptions(tmp_path: Path) -> None:
    files = dict(BASE)
    files["calendar.txt"] = """
service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date
S_WEEKDAY,1,1,1,1,1,0,0,20261201,20261231
S_REMOVED,0,0,0,0,1,0,0,20261201,20261231
S_EXPIRED,1,1,1,1,1,1,1,20250101,20250102
"""
    files["calendar_dates.txt"] = """
service_id,date,exception_type
S_REMOVED,20261211,2
"""
    files["trips.txt"] = """
route_id,service_id,trip_id,trip_short_name,shape_id
R_RAIL,S_WEEKDAY,T1,3567,SH1
R_RAIL,S_REMOVED,T2,3569,SH1
R_METRO,S_EXPIRED,T3,52001,SH2
"""
    feed = _write_feed(tmp_path / "cal.zip", files)
    tables, _ = subset.build_subset(feed, [FRI, SAT], {1, 2})
    assert _ids(tables["trips.txt"], "trip_id") == {"T1"}
    assert tables["calendar_dates.txt"]["date"].to_list() == ["20261211"]


def test_optional_files_absent(tmp_path: Path) -> None:
    files = {
        k: v for k, v in BASE.items() if k not in {"transfers.txt", "feed_info.txt", "licenses.txt"}
    }
    feed = _write_feed(tmp_path / "min.zip", files)
    tables, report = subset.build_subset(feed, [FRI], {2})
    assert "transfers.txt" not in tables
    assert report.feed_version is None


def test_output_zip_is_deterministic(feed: Path, tmp_path: Path) -> None:
    out_a, out_b = tmp_path / "a" / "gtfs.zip", tmp_path / "b" / "gtfs.zip"
    for out in (out_a, out_b):
        tables, _ = subset.build_subset(feed, [FRI, SAT], {1, 2})
        subset.write_subset_zip(tables, out)
    assert out_a.read_bytes() == out_b.read_bytes()


def test_cli_writes_zip_and_provenance(feed: Path, tmp_path: Path) -> None:
    out = tmp_path / "fixture"
    rc = subset.main(
        ["--source", str(feed), "--out-dir", str(out), "--dates", "20261211", "--route-types", "2"]
    )
    assert rc == 0
    assert (out / "gtfs.zip").exists()
    assert '"source_sha256"' in (out / "provenance.json").read_text()


@pytest.mark.parametrize("bad", ["2026-12-11", "202612", "abcdefgh"])
def test_rejects_malformed_dates(bad: str) -> None:
    with pytest.raises(ValueError, match="YYYYMMDD"):
        subset.parse_service_date(bad)


def test_rejects_empty_selection(feed: Path) -> None:
    with pytest.raises(ValueError, match="service date"):
        subset.build_subset(feed, [], {2})
    with pytest.raises(ValueError, match="route_type"):
        subset.build_subset(feed, [FRI], set())


def test_member_size_guard(feed: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reader, "MAX_MEMBER_BYTES", 10)
    with pytest.raises(ValueError, match="safety limit"):
        subset.build_subset(feed, [FRI], {2})


def test_date_range_helper() -> None:
    assert subset.date_range(FRI, 2) == [FRI, SAT]


def _with_positions(tmp_path: Path) -> Path:
    """BASE with stop positions and a second bus route: R_BUS stops at B_STOP near Utrecht,
    R_BUS2 only far away; the metro also stops far away."""
    files = dict(BASE)
    files["stops.txt"] = """
stop_id,stop_code,stop_name,stop_lat,stop_lon,location_type,parent_station,platform_code
stoparea:1,ut,Utrecht Centraal,52.0894,5.1100,1,,
P5a,,Utrecht Centraal,52.0890,5.1095,0,stoparea:1,5a
P1-2,,Utrecht Centraal,52.0891,5.1096,0,stoparea:1,1-2
stoparea:2,asdz,Amsterdam Zuid,52.3389,4.8730,1,,
P_ASDZ_3,,Amsterdam Zuid,52.3389,4.8730,0,stoparea:2,3
M_ASDZ,,Metro Amsterdam Zuid,52.3390,4.8731,0,stoparea:2,
M_OTHER,,Metro Elsewhere,52.3000,4.9000,0,,
B_STOP,,Bus stop,52.0900,5.1200,0,,
B_FAR,,Far bus stop,53.2000,6.5000,0,,
B_FAR2,,Far bus stop 2,53.2100,6.5100,0,,
UNUSED,,Unused,52.0,5.0,0,,
"""
    files["routes.txt"] = BASE["routes.txt"].rstrip() + "\nR_BUS2,BUS,20,3\n"
    files["trips.txt"] = BASE["trips.txt"].rstrip() + "\nR_BUS2,S_FRI,T6,20001,SH3\n"
    files["stop_times.txt"] = (
        BASE["stop_times.txt"].rstrip()
        + "\nT4,2,B_FAR,10:30:00,10:30:00\nT6,1,B_FAR,11:00:00,11:00:00"
        + "\nT6,2,B_FAR2,11:10:00,11:10:00\n"
    )
    return _write_feed(tmp_path / "positions.zip", files)


UTRECHT = subset.Box(52.0, 5.0, 52.2, 5.3)


def test_boxes_keep_only_the_routes_of_their_types_that_stop_inside(tmp_path: Path) -> None:
    """A bus route with one stop inside a box is kept whole (its stops outside too); a bus
    route without one is dropped; routes of other types are kept even far outside."""
    feed = _with_positions(tmp_path)
    tables, report = subset.build_subset(
        feed, [FRI], {1, 2, 3}, boxes=[UTRECHT], box_route_types={3}
    )
    assert _ids(tables["routes.txt"], "route_id") == {"R_RAIL", "R_METRO", "R_BUS"}
    assert _ids(tables["trips.txt"], "trip_id") == {"T1", "T3", "T4"}
    assert {"B_STOP", "B_FAR", "M_OTHER"} <= _ids(tables["stops.txt"], "stop_id")
    assert "B_FAR2" not in _ids(tables["stops.txt"], "stop_id")
    assert "T6" not in _ids(tables["stop_times.txt"], "trip_id")
    assert report.boxes == [UTRECHT] and report.box_route_types == [3]
    provenance = json.loads(report.to_json())
    assert provenance["boxes"] == [[52.0, 5.0, 52.2, 5.3]]
    assert provenance["box_route_types"] == [3]
    # A second box takes the far route too; edges count as inside.
    far = subset.Box(53.2, 6.5, 53.3, 6.6)
    tables, _ = subset.build_subset(
        feed, [FRI], {1, 2, 3}, boxes=[UTRECHT, far], box_route_types={3}
    )
    assert "R_BUS2" in _ids(tables["routes.txt"], "route_id")


def test_without_boxes_the_provenance_has_no_box_keys(feed: Path) -> None:
    _, report = subset.build_subset(feed, [FRI], {2})
    assert "boxes" not in json.loads(report.to_json())


def test_boxes_need_their_route_types(tmp_path: Path) -> None:
    feed = _with_positions(tmp_path)
    with pytest.raises(ValueError, match="go together"):
        subset.build_subset(feed, [FRI], {2, 3}, boxes=[UTRECHT])
    with pytest.raises(ValueError, match="go together"):
        subset.build_subset(feed, [FRI], {2, 3}, box_route_types={3})
    with pytest.raises(ValueError, match="not selected"):
        subset.build_subset(feed, [FRI], {2}, boxes=[UTRECHT], box_route_types={3})


@pytest.mark.parametrize(
    "bad", ["52,5,53", "53,5,52,6", "52,6,53,5", "nan,5,53,6", "52,5,53,x", "91,5,92,6"]
)
def test_box_parse_rejects_what_is_no_box(bad: str) -> None:
    with pytest.raises(ValueError, match="box"):
        subset.Box.parse(bad)


def test_cli_takes_boxes(tmp_path: Path) -> None:
    feed = _with_positions(tmp_path)
    out = tmp_path / "fixture"
    argv = ["--source", str(feed), "--out-dir", str(out), "--dates", "20261211"]
    argv += ["--route-types", "1,2,3", "--box-route-types", "3", "--box", "52.0,5.0,52.2,5.3"]
    assert subset.main(argv) == 0
    with zipfile.ZipFile(out / "gtfs.zip") as zf:
        routes = zf.read("routes.txt").decode()
    assert "R_BUS," in routes and "R_BUS2" not in routes
    assert json.loads((out / "provenance.json").read_text())["boxes"] == [[52.0, 5.0, 52.2, 5.3]]
