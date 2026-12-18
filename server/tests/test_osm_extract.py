"""Clipping a (synthetic) country extract down to the surroundings of each station."""

from __future__ import annotations

from pathlib import Path

import pytest

from osm_fixtures import OsmXml, platform, target, to_pbf
from sprinter_contracts.common import Mode
from sprinter_data.osm import download, extract
from sprinter_data.osm.model import load_osm
from sprinter_data.osm.targets import GtfsPlatform, TargetComplex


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


def _contents(path: Path) -> tuple[set[int], set[int], set[int]]:
    data = load_osm(path)
    return set(data.nodes), set(data.ways), set(data.relations)


def test_many_targets_in_batches_clip_as_each_alone(
    country: tuple[Path, dict[str, int]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pbf, ids = country
    a = target(platform("P1", "1", 0, 0))
    b = target(platform("P2", "2", 900, 0), complex_id="stoparea:b")  # shares the platform
    c = target(platform("P3", "3", 3000, 3000), complex_id="stoparea:c")  # alone
    alone = {}
    for t in (a, b, c):
        out = tmp_path / f"alone_{t.file_stem}"
        entries = extract.clip(pbf, [extract.ClipTarget.for_complex(t)], out)
        alone[t.complex_id] = (_contents(out / entries[t.complex_id].file), entries[t.complex_id])
    monkeypatch.setattr(extract, "WRITER_BATCH", 2)  # two write passes for three clips
    together = tmp_path / "together"
    entries = extract.clip(pbf, [extract.ClipTarget.for_complex(t) for t in (a, b, c)], together)
    for cid, (contents, entry) in alone.items():
        assert _contents(together / entries[cid].file) == contents
        assert entries[cid] == entry
    assert ids["mp"] in _contents(together / entries["stoparea:b"].file)[2]
    assert ids["unrelated"] in _contents(together / entries["stoparea:c"].file)[1]
    assert not list(together.glob("*.tmp"))


class _Loc:
    def __init__(self, lat: float, lon: float) -> None:
        self.lat, self.lon = lat, lon

    def valid(self) -> bool:
        return True


class _Node:
    def __init__(self, nid: int, lat: float, lon: float) -> None:
        self.id, self.location = nid, _Loc(lat, lon)


def test_near_nodes_grid_agrees_with_the_distance_test() -> None:
    a = extract.ClipTarget.for_complex(
        target(platform("P1", "1", 0, 0), platform("P2", "2", 300, 0))
    )
    b = extract.ClipTarget.for_complex(
        target(platform("P3", "3", 600, 200), complex_id="stoparea:b"), radius_m=150
    )
    handler = extract._NearNodes([a, b])
    nid = 0
    lat0, lat1, lon0, lon1 = a.bbox()
    steps = 120
    for i in range(steps + 1):
        for j in range(steps + 1):
            lat = lat0 - 0.001 + (lat1 - lat0 + 0.002) * i / steps
            lon = lon0 - 0.001 + (lon1 - lon0 + 0.02) * j / steps
            nid += 1
            handler.node(_Node(nid, lat, lon))  # type: ignore[arg-type]
            expected = tuple(k for k, t in enumerate((a, b)) if t.contains(lat, lon))
            assert handler.near.of.get(nid, ()) == expected, (lat, lon)
    assert any(len(v) == 2 for v in handler.near.of.values())  # both circles overlap somewhere


def test_a_complex_without_any_position_clips_nothing(
    country: tuple[Path, dict[str, int]], tmp_path: Path
) -> None:
    pbf, _ = country
    abroad = GtfsPlatform("P1", "1", Mode.RAIL, 0.0, 0.0)  # GTFS-NL: position unknown
    t = extract.ClipTarget.for_complex(TargetComplex("stoparea:x", "X", None, 0.0, 0.0, (abroad,)))
    assert t.anchors == ()
    entries = extract.clip(pbf, [t], tmp_path / "clips")
    assert (entries["stoparea:x"].nodes, entries["stoparea:x"].ways) == (0, 0)


def test_bus_stops_are_no_clip_anchor() -> None:
    """A complex has the same clip with or without its bus stops (decision D32), so its train,
    metro and tram results do not change when buses are added."""
    rail = platform("P1", "1", 0, 0)
    bus = platform("B1", None, 0, 300, Mode.BUS)
    tram = platform("T1", None, 50, 0, Mode.TRAM)
    with_bus = extract.ClipTarget.for_complex(target(rail, tram, bus))
    without = extract.ClipTarget.for_complex(target(rail, tram))
    assert with_bus.anchors == without.anchors
    assert (bus.lat, bus.lon) not in with_bus.anchors and (tram.lat, tram.lon) in with_bus.anchors
