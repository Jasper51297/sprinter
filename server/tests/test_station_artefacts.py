"""The committed station artefacts (data/stations/*.json) and the snapshot-target loader."""

from __future__ import annotations

from pathlib import Path

import pytest

from feeds import NETWORK, write_feed
from sprinter_contracts.common import Mode
from sprinter_contracts.modes import load_mode_config
from sprinter_contracts.station import Coverage, SegmentKind, StationArtefact
from sprinter_data.osm import targets
from sprinter_data.osm.build import MAX_PATH_M
from sprinter_data.snapshot.build import build_snapshot

REPO = Path(__file__).resolve().parents[2]
ARTEFACTS = sorted((REPO / "data" / "stations").glob("*.json"))
FLAT = {SegmentKind.WALK, SegmentKind.PLATFORM, SegmentKind.CROSSING}


def test_there_are_artefacts_for_the_targets() -> None:
    assert len(ARTEFACTS) >= len(targets.TARGET_CODES)


@pytest.mark.parametrize("path", ARTEFACTS, ids=[p.stem for p in ARTEFACTS])
def test_committed_artefact_is_consistent(path: Path) -> None:
    a = StationArtefact.model_validate_json(path.read_text(encoding="utf-8"))
    assert path.name == a.complex_id.replace(":", "_") + ".json"
    assert a.source_sha256 and a.osm_timestamp
    assert any("© OpenStreetMap contributors" in n and "ODbL" in n for n in a.notes)
    n = len(a.platforms)
    if a.coverage == Coverage.OSM_ROUTED:
        assert not a.unmapped_platforms and len(a.pairs) == n * (n - 1)
    for pair in a.pairs:
        assert 1 <= len(pair.paths) <= 4
        for p in pair.paths:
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
