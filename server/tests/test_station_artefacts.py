"""The committed station artefacts (data/stations/*.json), the readable tables generated from
them (data/stations/*.csv), and the snapshot-target loader."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

import pytest

from feeds import NETWORK, write_feed
from sprinter_contracts.common import Mode
from sprinter_contracts.modes import load_mode_config
from sprinter_contracts.station import Coverage, SegmentKind, StationArtefact
from sprinter_data.osm import boards, quality, tables, targets
from sprinter_data.osm.quality import MAX_PATH_M
from sprinter_data.snapshot.build import build_snapshot, ensure_snapshot
from sprinter_data.verify.load import load_snapshot, load_station_artefacts
from sprinter_engine.transfer.paths import PathCatalog

REPO = Path(__file__).resolve().parents[2]
STATIONS = REPO / "data" / "stations"
ARTEFACTS = sorted(STATIONS.glob("*.json"))
FLAT = {SegmentKind.WALK, SegmentKind.PLATFORM, SegmentKind.CROSSING}


BUS_FIXTURE = "tt2027_20261214_bus"
"""The fixture with every train, metro and tram platform of the targets, and the bus stops of
Utrecht and Rotterdam."""


@pytest.fixture(scope="module")
def snapshot_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("snapshot") / BUS_FIXTURE
    ensure_snapshot(
        REPO / f"data/fixtures/timetables/{BUS_FIXTURE}/gtfs.zip",
        out,
        load_mode_config(REPO / "config/modes.yaml"),
    )
    return out


@pytest.fixture(scope="module")
def artefacts() -> dict[str, StationArtefact]:
    return load_station_artefacts(STATIONS)


@pytest.fixture(scope="module")
def committed_targets() -> list[targets.TargetComplex]:
    return targets.read_targets()


def test_there_is_an_artefact_for_every_target(
    committed_targets: list[targets.TargetComplex],
) -> None:
    assert {p.stem for p in ARTEFACTS} == {t.file_stem for t in committed_targets}


def test_the_targets_file_agrees_with_the_frozen_fixtures(
    committed_targets: list[targets.TargetComplex], snapshot_dir: Path
) -> None:
    """The targets file comes from the full feed on the fixtures' dates: its train, metro and
    tram platforms are those of the fixture snapshot (complex ids, names, codes, positions), and
    its bus stops that the bus fixture holds lie in the same complex there."""
    in_fixture = {c.complex_id: c for c in targets.snapshot_complexes(snapshot_dir)}
    platform_complex = {
        p.platform_id: c.complex_id for c in in_fixture.values() for p in c.platforms
    }
    bus_checked = 0
    for t in committed_targets:
        f = in_fixture[t.complex_id]
        assert (t.name, t.iff_code, t.lat, t.lon) == (f.name, f.iff_code, f.lat, f.lon)
        assert [p for p in t.platforms if p.mode != Mode.BUS] == [
            p for p in f.platforms if p.mode != Mode.BUS
        ]
        for p in t.platforms:
            if p.mode == Mode.BUS and p.platform_id in platform_complex:
                assert platform_complex[p.platform_id] == t.complex_id, p.platform_id
                bus_checked += 1
    assert bus_checked > 100
    # Every complex of the fixture that is a target by its own platforms is in the file.
    fixture_targets = {c.complex_id for c in in_fixture.values() if targets.is_target(c.platforms)}
    assert fixture_targets <= {t.complex_id for t in committed_targets}


def test_every_artefact_comes_from_one_extract(artefacts: dict[str, StationArtefact]) -> None:
    assert (
        len({(a.osm_timestamp, a.source_sha256, a.builder_version) for a in artefacts.values()})
        == 1
    )


def test_committed_tables_match_the_artefacts(
    artefacts: dict[str, StationArtefact], committed_targets: list[targets.TargetComplex]
) -> None:
    rendered = tables.render_tables(artefacts.values(), targets.target_codes(committed_targets))
    for name, text in rendered.items():
        assert (STATIONS / name).read_text(encoding="utf-8") == text, (
            f"data/stations/{name} is out of date: run `make stations`"
        )


def test_the_movement_table_is_select_for_every_pair_of_the_station_maps(
    artefacts: dict[str, StationArtefact], snapshot_dir: Path
) -> None:
    """The table the compiled search reads (``PathCatalog.movement``) holds, for every pair
    within a complex of the bus fixture with the committed station maps, exactly the movement
    of the path ``select`` chooses."""
    import numpy as np

    from sprinter_engine.profiles import DEFAULT_PROFILES
    from sprinter_engine.transfer.conservative import FLOOR_PROFILE
    from sprinter_engine.transfer.paths import pair_layout

    snapshot = load_snapshot(snapshot_dir)
    catalog = PathCatalog(snapshot, artefacts)
    layout = pair_layout(snapshot)
    members: dict[int, list[int]] = {}
    for i, p in enumerate(snapshot.platforms):
        members.setdefault(p.complex_idx, []).append(i)
    for profile in (FLOOR_PROFILE, *DEFAULT_PROFILES.values()):
        expected = np.full(layout.pair_count, np.nan)
        for c, group in members.items():
            for a in group:
                for b in group:
                    sel = catalog.select(a, b, profile)
                    assert sel is not None
                    pair = int(layout.pair_base[c]) + int(
                        layout.local_idx[a] * layout.complex_size[c] + layout.local_idx[b]
                    )
                    expected[pair] = sel.on_platform_s + sel.horizontal_s + sel.vertical_s
        assert np.array_equal(catalog.movement(profile), expected)
    table = catalog.pair_table()
    assert len(table.esc_length_m) > 0 and table.lifts.max() > 0  # the maps have both


def test_table_seconds_are_what_the_engine_plans_with(
    artefacts: dict[str, StationArtefact], snapshot_dir: Path
) -> None:
    """Every routed pair whose platforms the bus fixture holds in one complex: all pairs
    without a bus stop, and those with the bus stops of Utrecht and Rotterdam."""
    snapshot = load_snapshot(snapshot_dir)
    index = {p.id: i for i, p in enumerate(snapshot.platforms)}
    catalog = PathCatalog(snapshot, artefacts)
    rows = csv.DictReader(io.StringIO((STATIONS / tables.TRANSFER_TIMES).read_text("utf-8")))
    modes = {p.platform_id: p.mode for a in artefacts.values() for p in a.platforms}
    checked = with_bus = expected = 0
    for row in rows:
        if row["geometry"] == "heuristic":
            continue
        ends = (row["from_id"], row["to_id"])
        bus = Mode.BUS in (modes[ends[0]], modes[ends[1]])
        expected += not bus
        a, b = (index.get(x) for x in ends)
        if a is None or b is None:
            assert bus, ends  # only bus stops lie outside the fixture's two regions
            continue
        if snapshot.platforms[a].complex_idx != snapshot.platforms[b].complex_idx:
            assert bus, ends
            continue
        for profile in quality.PROFILES:
            sel = catalog.select(a, b, profile)
            assert sel is not None and sel.pair.mapped
            seconds = sel.on_platform_s + sel.horizontal_s + sel.vertical_s
            assert float(row[f"{profile.id}_s"]) == pytest.approx(seconds, abs=0.051)
            if profile is quality.RUNNING:
                assert float(row["horizontal_m"]) == pytest.approx(sel.path.horizontal_m, abs=0.051)
        checked += 1
        with_bus += bus
    assert checked - with_bus == expected
    assert with_bus > 100


@pytest.mark.parametrize("path", ARTEFACTS, ids=[p.stem for p in ARTEFACTS])
def test_committed_artefact_is_consistent(path: Path) -> None:
    a = StationArtefact.model_validate_json(path.read_text(encoding="utf-8"))
    assert path.name == a.complex_id.replace(":", "_") + ".json"
    assert a.source_sha256 and a.osm_timestamp
    assert any("© OpenStreetMap contributors" in n and "ODbL" in n for n in a.notes)
    if a.coverage == Coverage.OSM_ROUTED:
        routable = quality.routed_pair_count([p.mode for p in a.platforms])
        assert not a.unmapped_platforms and len(a.pairs) == routable
    known = {p.platform_id for p in a.platforms}
    routed = {(p.from_platform_id, p.to_platform_id) for p in a.pairs}
    for note in a.notes:
        gate = quality.parse_gate_note(note)
        if gate is not None:  # a rejected platform or pair is left to the engine's heuristic
            assert set(gate[1]) <= known
            assert gate[1] not in routed
            if gate[0] == quality.Gate.PLATFORM_FAR:
                assert gate[1][0] in a.unmapped_platforms
    platforms = {p.platform_id: p for p in a.platforms}
    for pair in a.pairs:
        assert pair.paths
        ends = (platforms[pair.from_platform_id].mode, platforms[pair.to_platform_id].mode)
        assert quality.routes_pair(*ends)  # never two bus stops (decision D32)
        if not quality.group_paths_for(*ends):  # the pair's own candidates only
            best = {pair.paths.index(quality.best_path(pair.paths, p)) for p in quality.PROFILES}
            assert len(pair.paths) == max(best) + 1
        # the pair's own candidates (at most four) come first, and every default profile's
        # path is one of them; the per-access-group paths follow
        for profile in quality.PROFILES:
            assert pair.paths.index(quality.best_path(pair.paths, profile)) < 4
        starts = {ap.position_m for ap in platforms[pair.from_platform_id].access_points}
        for p in pair.paths:
            same_platform = len(p.segments) == 1 and (p.segments[0].label or "").startswith(
                "same platform"
            )
            if same_platform:
                assert p.from_position_m is None and p.to_position_m is None
            else:  # a path leaves A at one of its access points
                assert p.from_position_m in starts and p.to_position_m is not None
            segs = p.segments
            assert sum(s.length_m for s in segs) < MAX_PATH_M
            flat = sum(s.length_m for s in segs if s.kind in FLAT)
            assert p.horizontal_m == pytest.approx(flat, abs=0.5)
            up = sum(s.rise_m for s in segs if s.kind == SegmentKind.STAIRS and s.rise_m > 0)
            assert p.stairs_up_rise_m == pytest.approx(up, abs=0.05)
            assert len(p.escalators) == sum(s.kind == SegmentKind.ESCALATOR for s in segs)
            assert p.lifts == sum(s.kind == SegmentKind.LIFT for s in segs)
    for platform in a.platforms:
        ids = [ap.id for ap in platform.access_points]
        assert len(ids) == len(set(ids))
        assert all(ap.kind is not None for ap in platform.access_points)
        assert (platform.axis_start is not None) == (platform.length_m is not None)
        assert (platform.axis_end is not None) == (platform.length_m is not None)
        if platform.stop_boards:
            assert platform.mode == Mode.RAIL and platform.length_m is not None
            positions = [b.position_m for b in platform.stop_boards]
            assert positions == sorted(positions)
            assert -boards.BEYOND_END_M <= positions[0]
            assert positions[-1] <= platform.length_m + boards.BEYOND_END_M
            for direction in ("increasing", "decreasing"):
                assert boards._ordered(
                    [b for b in platform.stop_boards if b.direction == direction]
                )


def test_golden_transfer_rotterdam_6_to_14_is_routed() -> None:
    a = StationArtefact.model_validate_json(
        (REPO / "data" / "stations" / "stoparea_17894.json").read_text(encoding="utf-8")
    )
    code = {p.platform_id: p.code for p in a.platforms}
    (pair,) = [
        p for p in a.pairs if (code[p.from_platform_id], code[p.to_platform_id]) == ("6", "14")
    ]
    best = pair.paths[0]
    assert best.stairs_down_rise_m > 3 and best.stairs_up_rise_m > 3  # down to the tunnel, up
    assert 40 < best.horizontal_m < 150


def test_load_targets_from_a_snapshot(tmp_path: Path) -> None:
    modes = load_mode_config(REPO / "config" / "modes.yaml")
    build_snapshot(write_feed(tmp_path / "feed.zip", NETWORK), tmp_path / "snap", modes=modes)
    (rtd,) = targets.load_targets(tmp_path / "snap", ["rtd"])
    assert rtd.complex_id == "stoparea:rtd" and rtd.file_stem == "stoparea_rtd"
    labels = sorted(p.label for p in rtd.platforms)
    assert labels == ["13", "14", "6", "metro RTDM"]
    assert {p.mode for p in rtd.platforms} == {Mode.RAIL, Mode.METRO}
    assert targets.load_targets(tmp_path / "snap", ["stoparea:rtd"])[0] == rtd
    with pytest.raises(targets.TargetError, match="not a complex"):
        targets.load_targets(tmp_path / "snap", ["xyz"])


def test_fixture_snapshot_builds_into_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[Path, Path]] = []
    monkeypatch.setattr(targets, "ensure_snapshot", lambda g, o, m: calls.append((g, o)))
    out = targets.fixture_snapshot("tt2027_20261214", REPO)
    assert out == REPO / "data" / "runtime" / "snapshots" / "tt2027_20261214"
    assert calls == [(REPO / "data/fixtures/timetables/tt2027_20261214/gtfs.zip", out)]


def _bus_network(tmp_path: Path) -> Path:
    """NETWORK with buses: its bus stop joins Rotterdam Centraal (decision D32), and a lone
    pair of bus stops forms a bus-only complex."""
    files = dict(NETWORK)
    files["stops.txt"] = (
        NETWORK["stops.txt"].rstrip()
        + '\nstoparea:bus,,"Rotterdam, Centraal Station",51.9255,4.4695,1,,'
        + '\nBUS_A,,"Rotterdam, Centraal Station",51.9255,4.4695,0,stoparea:bus,A'
        + '\nstoparea:lone,,"Elders, Dorp",52.3000,5.0000,1,,'
        + '\nBUS_L1,,"Elders, Dorp",52.3000,5.0000,0,stoparea:lone,'
        + '\nBUS_L2,,"Elders, Dorp",52.3001,5.0000,0,stoparea:lone,\n'
    )
    files["trips.txt"] = (
        NETWORK["trips.txt"].rstrip()
        + "\nR_BUS,S1,TBUS2,BUS:2,Dorp,2,,\nR_BUS,S1,TBUS3,BUS:3,Dorp,3,,\n"
    )
    files["stop_times.txt"] = (
        NETWORK["stop_times.txt"].rstrip()
        + "\nTBUS2,1,BUS_A,10:00:00,10:00:00,0,0\nTBUS2,2,BUSSTOP,10:10:00,10:10:00,0,0"
        + "\nTBUS3,1,BUS_L1,11:00:00,11:00:00,0,0\nTBUS3,2,BUS_L2,11:10:00,11:10:00,0,0\n"
    )
    return write_feed(tmp_path / "bus.zip", files)


def test_targets_file_round_trip_and_bus_only_complexes(tmp_path: Path) -> None:
    """A bus-only complex is no target (it uses the street heuristic); a station with bus
    stops is one, bus stops included. The file reads back exactly what was written."""
    modes = load_mode_config(REPO / "config" / "modes.yaml")
    build_snapshot(_bus_network(tmp_path), tmp_path / "snap", modes=modes)
    path = targets.write_targets(tmp_path / "snap", tmp_path / "t", {"source": "test"})
    found = targets.read_targets(path)
    assert found == targets.load_targets(tmp_path / "snap")
    by_id = {t.complex_id: t for t in found}
    assert "stoparea:lone" not in by_id
    assert {p.platform_id: p.mode for p in by_id["stoparea:rtd"].platforms}["BUS_A"] == Mode.BUS
    provenance = json.loads((tmp_path / "t" / targets.PROVENANCE).read_text(encoding="utf-8"))
    assert provenance["source"] == "test"
    assert provenance["counts"]["targets"] == len(found)
    assert provenance["counts"]["bus_platforms"] == 1
    (rtd,) = targets.read_targets(path, ["rtd"])
    assert rtd == by_id["stoparea:rtd"]
    with pytest.raises(targets.TargetError, match="not a complex"):
        targets.read_targets(path, ["stoparea:lone"])
    assert targets.target_codes(found)["stoparea:rtd"] == "rtd"


def test_targets_file_errors(tmp_path: Path) -> None:
    with pytest.raises(targets.TargetError, match="make station-targets"):
        targets.read_targets(tmp_path / "absent.csv")
    bad = tmp_path / "bad.csv"
    bad.write_text("complex_id,name\nx,y\n", encoding="utf-8")
    with pytest.raises(targets.TargetError, match="want the columns"):
        targets.read_targets(bad)
    header = ",".join(targets.COLUMNS)
    bad.write_text(f"{header}\nc,C,,52.0,5.0,p,,boat,52.0,5.0\n", encoding="utf-8")
    with pytest.raises(targets.TargetError, match="boat"):
        targets.read_targets(bad)


def test_the_clis_take_their_targets_from_the_file_or_a_fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    modes = load_mode_config(REPO / "config" / "modes.yaml")
    build_snapshot(_bus_network(tmp_path), tmp_path / "snap", modes=modes)
    path = targets.write_targets(tmp_path / "snap", tmp_path / "t", {})
    monkeypatch.setattr(targets, "fixture_snapshot", lambda fixture: tmp_path / "snap")
    from_fixture = targets.choose_targets("any", path, None)
    assert from_fixture == targets.choose_targets(None, path, None)
    assert [t.complex_id for t in targets.choose_targets(None, path, ["rtd"])] == ["stoparea:rtd"]


def test_targets_cli_writes_the_file_from_a_feed(tmp_path: Path) -> None:
    feed = _bus_network(tmp_path)
    argv = ["--gtfs", str(feed), "--dates", "20261214", "--out", str(tmp_path / "t")]
    assert targets.main([*argv, "--workdir", str(tmp_path)]) == 0
    provenance = json.loads((tmp_path / "t" / targets.PROVENANCE).read_text(encoding="utf-8"))
    assert provenance["service_dates"] == ["20261214"]
    assert len(provenance["source_sha256"]) == 64
    assert [t.complex_id for t in targets.read_targets(tmp_path / "t" / "targets.csv")] == [
        "stoparea:rtd"
    ]
