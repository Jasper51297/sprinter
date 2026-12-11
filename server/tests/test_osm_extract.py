"""Clipping a (synthetic) country extract down to the surroundings of each station."""

from __future__ import annotations

from pathlib import Path

import pytest

from osm_fixtures import OsmXml, platform, target, to_pbf
from sprinter_data.osm import download, extract
from sprinter_data.osm.model import load_osm


@pytest.fixture
def country(tmp_path: Path) -> tuple[Path, dict[str, int]]:
    o = OsmXml()
    ids: dict[str, int] = {}
    # a footway that starts at the station and runs 1.5 km away: kept whole
    near = o.node(10, 0)
    far = o.node(1500, 0)
    ids["long_way"] = o.way([near, far], {"highway": "footway"})
    ids["far_node"] = far
    # a platform multipolygon whose outer ring is two ways, one entirely outside the radius
    a, b = o.node(300, 0), o.node(300, 20)
    c, d = o.node(900, 20), o.node(900, 0)
    w1 = o.way([a, b], {})
    w2 = o.way([b, c, d, a], {})
    ids["outer_far"] = w2
    ids["mp"] = o.relation(
        [("w", w1, "outer"), ("w", w2, "outer")],
        {"type": "multipolygon", "railway": "platform", "ref": "9"},
    )
    # a route relation through the station: must not be copied
    ids["route"] = o.relation([("w", ids["long_way"], "")], {"type": "route", "route": "foot"})
    # something unrelated 3 km away
    x, y = o.node(3000, 3000), o.node(3010, 3000)
    ids["unrelated"] = o.way([x, y], {"highway": "footway"})
    pbf = to_pbf(o.write(tmp_path / "nl.osm"), tmp_path / "nl.osm.pbf")
    info = download.describe(pbf, None)
    download.source_info_path(pbf).write_text(info.model_dump_json(), encoding="utf-8")
    return pbf, ids


def test_clip_keeps_station_surroundings_whole(
    country: tuple[Path, dict[str, int]], tmp_path: Path
) -> None:
    pbf, ids = country
    t = target(platform("P1", "1", 0, 0))
    entries = extract.clip(pbf, [extract.ClipTarget.for_complex(t)], tmp_path / "clips")
    data = load_osm(tmp_path / "clips" / entries[t.complex_id].file)
    assert ids["long_way"] in data.ways
    assert ids["far_node"] in data.nodes  # completed: way geometry is whole
    assert ids["mp"] in data.relations
    assert ids["outer_far"] in data.ways  # multipolygon members completed
    assert data.way_complete(data.ways[ids["outer_far"]])
    assert ids["route"] not in data.relations
    assert ids["unrelated"] not in data.ways


def test_ensure_clips_reuses_up_to_date_clips(
    country: tuple[Path, dict[str, int]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pbf, _ = country
    t = target(platform("P1", "1", 0, 0))
    out = tmp_path / "clips"
    m1 = extract.ensure_clips([t], pbf=pbf, clip_dir=out)
    assert m1.clips[t.complex_id].ways >= 1
    assert extract.read_manifest(out) == m1

    def boom(*args: object) -> None:
        raise AssertionError("should not re-clip")

    monkeypatch.setattr(extract, "clip", boom)
    assert extract.ensure_clips([t], pbf=pbf, clip_dir=out) == m1


def test_clips_outlive_the_country_extract(
    country: tuple[Path, dict[str, int]], tmp_path: Path
) -> None:
    pbf, _ = country
    t = target(platform("P1", "1", 0, 0))
    out = tmp_path / "clips"
    m1 = extract.ensure_clips([t], pbf=pbf, clip_dir=out)
    pbf.unlink()
    download.source_info_path(pbf).unlink()
    assert extract.ensure_clips([t], pbf=pbf, clip_dir=out) == m1
    other = target(platform("P2", "2", 500, 0), complex_id="stoparea:other")
    with pytest.raises(download.DownloadError, match="make osm-download"):
        extract.ensure_clips([other], pbf=pbf, clip_dir=out)


def test_missing_manifest_is_explained(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="make stations"):
        extract.read_manifest(tmp_path)


def test_clip_target_bbox_and_contains() -> None:
    t = extract.ClipTarget.for_complex(target(platform("P1", "1", 0, 0)), radius_m=100)
    lat0, lat1, lon0, lon1 = t.bbox()
    assert lat0 < t.anchors[0][0] < lat1 and lon0 < t.anchors[0][1] < lon1
    assert t.contains(*t.anchors[0])
    assert not t.contains(t.anchors[0][0] + 0.01, t.anchors[0][1])
