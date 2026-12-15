"""The committed station artefacts (data/stations/*.json), the readable tables generated from
them (data/stations/*.csv), and the snapshot-target loader."""

from __future__ import annotations

import csv
import io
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


@pytest.fixture(scope="module")
def snapshot_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("snapshot") / targets.DEFAULT_FIXTURE
    ensure_snapshot(
        REPO / f"data/fixtures/timetables/{targets.DEFAULT_FIXTURE}/gtfs.zip",
        out,
        load_mode_config(REPO / "config/modes.yaml"),
    )
    return out


@pytest.fixture(scope="module")
def artefacts() -> dict[str, StationArtefact]:
    return load_station_artefacts(STATIONS)


def test_there_is_an_artefact_for_every_target(snapshot_dir: Path) -> None:
    expected = {t.file_stem for t in targets.load_targets(snapshot_dir)}
    assert {p.stem for p in ARTEFACTS} == expected


def test_every_artefact_comes_from_one_extract(artefacts: dict[str, StationArtefact]) -> None:
    assert (
        len({(a.osm_timestamp, a.source_sha256, a.builder_version) for a in artefacts.values()})
        == 1
    )


def test_committed_tables_match_the_artefacts(
    artefacts: dict[str, StationArtefact], snapshot_dir: Path
) -> None:
    rendered = tables.render_tables(artefacts.values(), targets.station_codes(snapshot_dir))
    for name, text in rendered.items():
        assert (STATIONS / name).read_text(encoding="utf-8") == text, (
            f"data/stations/{name} is out of date: run `make stations`"
        )


def test_table_seconds_are_what_the_engine_plans_with(
    artefacts: dict[str, StationArtefact], snapshot_dir: Path
) -> None:
    snapshot = load_snapshot(snapshot_dir)
    index = {p.id: i for i, p in enumerate(snapshot.platforms)}
    catalog = PathCatalog(snapshot, artefacts)
    rows = csv.DictReader(io.StringIO((STATIONS / tables.TRANSFER_TIMES).read_text("utf-8")))
    checked = 0
    for row in rows:
        if row["geometry"] == "heuristic":
            continue
        for profile in quality.PROFILES:
            sel = catalog.select(index[row["from_id"]], index[row["to_id"]], profile)
            assert sel is not None and sel.pair.mapped
            seconds = sel.on_platform_s + sel.horizontal_s + sel.vertical_s
            assert float(row[f"{profile.id}_s"]) == pytest.approx(seconds, abs=0.051)
            if profile is quality.RUNNING:
                assert float(row["horizontal_m"]) == pytest.approx(sel.path.horizontal_m, abs=0.051)
        checked += 1
    assert checked == sum(len(a.pairs) for a in artefacts.values())


@pytest.mark.parametrize("path", ARTEFACTS, ids=[p.stem for p in ARTEFACTS])
def test_committed_artefact_is_consistent(path: Path) -> None:
    a = StationArtefact.model_validate_json(path.read_text(encoding="utf-8"))
    assert path.name == a.complex_id.replace(":", "_") + ".json"
    assert a.source_sha256 and a.osm_timestamp
    assert any("© OpenStreetMap contributors" in n and "ODbL" in n for n in a.notes)
    n = len(a.platforms)
    if a.coverage == Coverage.OSM_ROUTED:
        assert not a.unmapped_platforms and len(a.pairs) == n * (n - 1)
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
