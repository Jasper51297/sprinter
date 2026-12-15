"""Station maps for the coach position (decision D30) on small synthetic stations: NS stop
boards, access point kinds, platform axes, and per-access-group paths.

Floor plans are in local metres, x east along the tracks, y north. A platform drawn along x has
its axis pointing east, so an ``increasing`` board is for trains travelling east.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

import pytest

from osm_fixtures import OsmXml, latlon, platform, target
from sprinter_contracts.station import (
    AccessPointKind,
    GeometrySource,
    PathFeatures,
    SegmentKind,
    StationArtefact,
    StopBoard,
)
from sprinter_data.osm import boards, build, quality, tables
from sprinter_data.osm.geo import distance_m
from sprinter_data.osm.model import load_osm
from sprinter_data.osm.targets import GtfsPlatform
from sprinter_data.verify.load import load_station_artefacts

PLATFORM = {"railway": "platform", "public_transport": "platform", "train": "yes"}
TUNNEL = {"highway": "footway", "tunnel": "yes", "layer": "-1"}


def board(carriages: str | None, direction: str | None = "forward") -> dict[str, str]:
    tags = {"railway": "signal", "railway:signal:stop": "NL:304"}
    if carriages is not None:
        tags["railway:signal:stop:carriages"] = carriages
    if direction is not None:
        tags["railway:signal:direction"] = direction
    return tags


def track(
    o: OsmXml,
    y: float,
    stops: dict[float, dict[str, str]] | None = None,
    *,
    x0: float = -160,
    x1: float = 160,
    tags: dict[str, str] | None = None,
) -> tuple[int, list[int]]:
    """A rail track along y from x0 to x1 (node order west to east), with a node at every
    x in ``stops`` carrying its tags."""
    stops = stops or {}
    xs = sorted({x0, x1, *stops})
    ids = [o.node(x, y, stops.get(x)) for x in xs]
    return o.way(ids, {"railway": "rail", **(tags or {})}), ids


def _build(tmp_path: Path, o: OsmXml, *platforms: GtfsPlatform) -> StationArtefact:
    data = load_osm(o.write(tmp_path / "s.osm"))
    return build.build_station(target(*platforms), data, source=None).artefact


def _boards(a: StationArtefact, pid: str) -> list[tuple[float, list[int], str, str | None]]:
    (p,) = [p for p in a.platforms if p.platform_id == pid]
    return [(b.position_m, b.carriages, b.direction, b.track_ref) for b in p.stop_boards]


def _approx(rows: list[tuple[float, list[int], str, str | None]]) -> list[object]:
    return [(pytest.approx(pos, abs=0.5), c, d, r) for pos, c, d, r in rows]


# --- parsing ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("6", (6,)),
        ("4;6", (4, 6)),
        (" 6 ; 4 ;6", (4, 6)),
        ("20", (20,)),
        (None, None),
        ("", None),
        ("0", None),
        ("21", None),
        ("4-6", None),
        ("six", None),
        ("6;", None),
        ("1;2;3;4;5;6;7;8;9", None),
    ],
)
def test_parse_carriages(raw: str | None, expected: tuple[int, ...] | None) -> None:
    assert boards.parse_carriages(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("forward", (1,)),
        ("backward", (-1,)),
        ("forward;backward", (1, -1)),
        ("both", (1, -1)),
        (None, None),
        ("left", None),
        ("forward;sideways", None),
    ],
)
def test_parse_directions(raw: str | None, expected: tuple[int, ...] | None) -> None:
    assert boards.parse_directions(raw) == expected


# --- which platform a board belongs to ----------------------------------------------------------


def test_a_side_platform_gets_the_boards_of_its_track(tmp_path: Path) -> None:
    o = OsmXml()
    o.rect(-100, 0, 100, 4, {**PLATFORM, "ref": "1"})
    track(
        o,
        -2,
        {
            20: board("4"),
            50: board("6"),
            120: board("10"),  # 20 m beyond the east end: kept
            140: board("12"),  # 40 m beyond it: dropped
            -30: board("8", "backward"),
            0: board("0"),  # not a coach count
            10: {**board("6"), "railway:signal:stop": "NL:303"},  # another signal
            -50: board("4", None),  # no direction
            -60: board(None),  # no coach count
        },
    )
    a = _build(tmp_path, o, platform("P1", "1", 0, 2))
    assert _boards(a, "P1") == _approx(
        [
            (70, [8], "decreasing", None),
            (120, [4], "increasing", None),
            (150, [6], "increasing", None),
            (220, [10], "increasing", None),
        ]
    )


def test_boards_far_beside_the_platform_or_across_it_are_not_its(tmp_path: Path) -> None:
    o = OsmXml()
    o.rect(-100, 0, 100, 4, {**PLATFORM, "ref": "1"})
    track(o, -2, {20: board("4")})
    track(o, -20, {30: board("6")})  # 20 m from the platform's edge
    o.way(  # a track crossing under the platform at right angles
        [o.node(-40, -30), o.node(-40, 2, board("8")), o.node(-40, 30)], {"railway": "rail"}
    )
    a = _build(tmp_path, o, platform("P1", "1", 0, 2))
    assert _boards(a, "P1") == _approx([(120, [4], "increasing", None)])


def test_track_ref_matches_the_code_then_its_number(tmp_path: Path) -> None:
    def station(exact: bool) -> StationArtefact:
        o = OsmXml()
        o.rect(-100, 0, 100, 4, {**PLATFORM, "ref": "5a"})
        if exact:
            track(o, -2, {20: board("4")}, tags={"railway:track_ref": "5a"})
        track(o, 6, {-20: board("6", "backward")}, tags={"railway:track_ref": "5"})
        return _build(tmp_path, o, platform("P5a", "5a", 0, 2))

    assert _boards(station(exact=True), "P5a") == _approx([(120, [4], "increasing", "5a")])
    assert _boards(station(exact=False), "P5a") == _approx([(80, [6], "decreasing", "5")])


def test_a_track_ref_carries_along_an_unbranched_track_but_not_across_two_refs(
    tmp_path: Path,
) -> None:
    o = OsmXml()
    o.rect(-100, 0, 100, 4, {**PLATFORM, "ref": "1"})
    o.rect(-100, 30, 100, 34, {**PLATFORM, "ref": "2"})
    # track 1: tagged west of x=0 only
    _, west = track(o, -2, {-50: board("8", "backward")}, x1=0, tags={"railway:track_ref": "1"})
    o.way([west[-1], o.node(50, -2, board("6")), o.node(160, -2)], {"railway": "rail"})
    # beside platform 2: '2' west, untagged middle, '22' east (an open-line track number)
    _, w2 = track(o, 28, {-50: board("4", "backward")}, x1=-20, tags={"railway:track_ref": "2"})
    mid = o.node(20, 28)
    o.way([w2[-1], o.node(0, 28, board("6")), mid], {"railway": "rail"})
    o.way(
        [mid, o.node(60, 28, board("8")), o.node(160, 28)],
        {"railway": "rail", "railway:track_ref": "22"},
    )
    a = _build(tmp_path, o, platform("P1", "1", 0, 2), platform("P2", "2", 0, 32))
    assert _boards(a, "P1") == _approx(
        [(50, [8], "decreasing", "1"), (150, [6], "increasing", "1")]
    )
    # the middle board's track names '2' and '22': unclear, dropped; '22' is another track
    assert _boards(a, "P2") == _approx([(50, [4], "decreasing", "2")])


def test_a_board_on_a_track_with_an_odd_ref_is_not_used(tmp_path: Path) -> None:
    o = OsmXml()
    o.rect(-100, 0, 100, 4, {**PLATFORM, "ref": "1"})
    track(o, -2, {20: board("4")}, tags={"railway:track_ref": "=1+1"})
    a = _build(tmp_path, o, platform("P1", "1", 0, 2))
    assert _boards(a, "P1") == []


def test_an_island_drawn_as_one_area_gets_boards_only_by_track_ref(tmp_path: Path) -> None:
    def station(ref_2: bool) -> StationArtefact:
        o = OsmXml()
        o.rect(-100, 10, 100, 18, {**PLATFORM, "ref": "2;3"})
        tags = {"railway:track_ref": "2"} if ref_2 else {}
        track(o, 8, {20: board("4")}, tags=tags)
        track(o, 20, {-20: board("6", "backward")})
        return _build(tmp_path, o, platform("P2", "2", 0, 12), platform("P3", "3", 0, 16))

    untagged = station(ref_2=False)
    assert _boards(untagged, "P2") == [] and _boards(untagged, "P3") == []
    tagged = station(ref_2=True)
    assert _boards(tagged, "P2") == _approx([(120, [4], "increasing", "2")])
    assert _boards(tagged, "P3") == []  # its track has no ref, and the island has two sides


def test_each_face_of_an_island_gets_the_track_beside_it(tmp_path: Path) -> None:
    """Rotterdam-like: 'Spoor 6' and 'Spoor 7' are two areas of one island; neither track has
    a ref."""
    o = OsmXml()
    a0, a1, a2, a3 = o.node(-100, 0), o.node(100, 0), o.node(100, 5), o.node(-100, 5)
    a4, a5 = o.node(100, 10), o.node(-100, 10)
    o.way([a0, a1, a2, a3, a0], {**PLATFORM, "ref": "6", "area": "yes"})
    o.way([a3, a2, a4, a5, a3], {**PLATFORM, "ref": "7", "area": "yes"})
    track(o, -1.7, {30: board("6")})
    track(o, 11.7, {-20: board("8", "backward")})
    a = _build(tmp_path, o, platform("P6", "6", 0, 2), platform("P7", "7", 0, 8))
    assert _boards(a, "P6") == _approx([(130, [6], "increasing", None)])
    assert _boards(a, "P7") == _approx([(80, [8], "decreasing", None)])


def test_a_track_between_two_platforms_without_a_ref_gives_neither_a_board(
    tmp_path: Path,
) -> None:
    o = OsmXml()
    o.rect(-100, 0, 100, 4, {**PLATFORM, "ref": "1"})
    o.rect(-100, 8, 100, 12, {**PLATFORM, "ref": "2"})
    track(o, 6, {20: board("4")})
    a = _build(tmp_path, o, platform("P1", "1", 0, 2), platform("P2", "2", 0, 10))
    assert _boards(a, "P1") == [] and _boards(a, "P2") == []


def test_boards_that_contradict_each_other_drop_their_direction(tmp_path: Path) -> None:
    o = OsmXml()
    o.rect(-100, 0, 100, 4, {**PLATFORM, "ref": "1"})
    # travelling east, the 6-coach board comes before the 4-coach one: impossible
    track(o, -2, {-50: board("6"), 0: board("4"), 50: board("8", "backward")})
    a = _build(tmp_path, o, platform("P1", "1", 0, 2))
    assert _boards(a, "P1") == _approx([(150, [8], "decreasing", None)])


def test_a_board_for_both_directions_counts_for_each() -> None:
    def sb(pos: float, carriages: list[int], direction: str) -> StopBoard:
        return StopBoard.model_validate(
            {"position_m": pos, "carriages": carriages, "direction": direction}
        )

    assert boards._ordered([sb(10, [4], "increasing"), sb(30, [6, 8], "increasing")])
    assert not boards._ordered([sb(10, [4, 8], "increasing"), sb(30, [6], "increasing")])
    assert boards._ordered([sb(10, [8], "decreasing"), sb(30, [6], "decreasing")])
    assert not boards._ordered([sb(10, [6], "decreasing"), sb(30, [6], "decreasing")])


def test_stop_board_table_and_coverage_columns(tmp_path: Path) -> None:
    o = OsmXml()
    o.rect(-100, 0, 100, 4, {**PLATFORM, "ref": "1"})
    o.rect(-100, 30, 100, 34, {**PLATFORM, "ref": "2"})
    track(o, -2, {20: board("4;6"), -30: board("8", "backward")})
    a = _build(tmp_path, o, platform("P1", "1", 0, 2), platform("P2", "2", 0, 32))
    out = tables.render_tables([a], {"stoparea:test": "tst"})
    rows = list(csv.DictReader(io.StringIO(out[tables.STOP_BOARDS])))
    assert [(r["platform"], r["position_m"], r["carriages"], r["direction"]) for r in rows] == [
        ("1", "70.0", "8", "decreasing"),
        ("1", "120.0", "4;6", "increasing"),
    ]
    assert rows[0]["station"] == "tst" and rows[0]["complex_id"] == "stoparea:test"
    assert rows[0]["track_ref"] == ""
    (cov,) = csv.DictReader(io.StringIO(out[tables.COVERAGE]))
    assert (cov["stop_boards"], cov["platforms_with_boards"]) == ("2", "1")


# --- access points and axes --------------------------------------------------------------------


def test_access_kind_prefers_moving_stairs_then_stairs_then_lifts() -> None:
    kind = build.access_kind
    assert kind({SegmentKind.ESCALATOR, SegmentKind.STAIRS}) == AccessPointKind.ESCALATOR
    assert kind({SegmentKind.STAIRS, SegmentKind.WALK}) == AccessPointKind.STAIRS
    assert kind({SegmentKind.LIFT, SegmentKind.WALK}) == AccessPointKind.LIFT
    assert kind({SegmentKind.WALK, SegmentKind.CROSSING}) == AccessPointKind.WALK
    assert kind({SegmentKind.PLATFORM}) == AccessPointKind.WALK


def _two_exits(o: OsmXml) -> None:
    """Platform 1 (y 0..5) has stairs down at x=-80 and x=60 to a tunnel at y=20; platform 2
    (y 40..45) has one stair up from the tunnel at x=0."""
    o.rect(-100, 0, 100, 5, {**PLATFORM, "ref": "1"})
    o.rect(-100, 40, 100, 45, {**PLATFORM, "ref": "2"})
    tw, tc, te = o.node(-80, 20), o.node(0, 20), o.node(60, 20)
    o.way([tw, tc, te], TUNNEL)
    down = {"highway": "steps", "incline": "down", "step_count": "20"}
    o.way([o.node(-80, 2.5), tw], down)
    o.way([o.node(60, 2.5), te], down)
    o.way([tc, o.node(0, 42.5)], {"highway": "steps", "incline": "up", "step_count": "20"})


def test_access_points_have_a_kind_and_platforms_their_axis(tmp_path: Path) -> None:
    o = OsmXml()
    _two_exits(o)
    o.way([o.node(-40, 2.5), o.node(-40, -30)], {"highway": "footway"})  # a walk off it
    a = _build(tmp_path, o, platform("A", "1", 0, 2), platform("B", "2", 0, 42))
    (p1,) = [p for p in a.platforms if p.platform_id == "A"]
    assert [ap.position_m for ap in p1.access_points] == pytest.approx([20, 60, 160], abs=0.5)
    assert [ap.kind for ap in p1.access_points] == [
        AccessPointKind.STAIRS,
        AccessPointKind.WALK,
        AccessPointKind.STAIRS,
    ]
    assert p1.axis_start is not None and p1.axis_end is not None and p1.length_m is not None
    start, end = p1.axis_start, p1.axis_end
    assert distance_m(start.lat, start.lon, end.lat, end.lon) == pytest.approx(p1.length_m, abs=0.2)
    west = latlon(-100, 2.5)
    assert distance_m(start.lat, start.lon, *west) < 1.0  # position 0 is the west end
    for ap in p1.access_points:  # positions are distances from axis_start
        assert distance_m(start.lat, start.lon, ap.lat, ap.lon) == pytest.approx(
            ap.position_m, abs=0.5
        )


def _terminus(o: OsmXml) -> None:
    """Utrecht-like: island A (faces '1' y 0..4, '2' y 4..8) and island B (faces '3' y 18..22,
    '4' y 22..26) with tracks 1-4 beside them; tracks 1-3 end at buffer stops at x=98. A head
    area (ref 4, x 100..160) beyond them shares outline nodes with all four faces. A tunnel
    (x=0, y -10..60) has stairs up to island A (x=10), island B (x=-20) and platform 5
    (x=10, y 40..44), and a branch to stairs up to the head (x=140)."""
    a = [o.node(-100, y) for y in (0, 4, 8)]
    b = [o.node(100, y) for y in (0, 4, 8)]
    c = [o.node(-100, y) for y in (18, 22, 26)]
    d = [o.node(100, y) for y in (18, 22, 26)]
    o.way([a[0], b[0], b[1], a[1], a[0]], {**PLATFORM, "ref": "1"})
    o.way([a[1], b[1], b[2], a[2], a[1]], {**PLATFORM, "ref": "2"})
    o.way([c[0], d[0], d[1], c[1], c[0]], {**PLATFORM, "ref": "3"})
    o.way([c[1], d[1], d[2], c[2], c[1]], {**PLATFORM, "ref": "4"})
    h0, h1 = o.node(160, 0), o.node(160, 26)
    o.way([b[0], h0, h1, d[2], d[1], d[0], b[2], b[1], b[0]], {**PLATFORM, "ref": "4"})
    o.rect(-100, 40, 100, 44, {**PLATFORM, "ref": "5"})
    for y in (-2, 10, 16):
        track(o, y, x1=98)
    track(o, 28, x1=200)
    ta, tb, t5 = o.node(0, 2), o.node(0, 20), o.node(0, 42)
    o.way([o.node(0, -10), ta, tb, t5, o.node(0, 60)], TUNNEL)
    up = {"highway": "steps", "incline": "up", "step_count": "20"}
    for bottom, x, y in ((ta, 10, 2), (tb, -20, 20), (t5, 10, 42)):
        o.way([bottom, o.node(x, y)], up)
    th = o.node(130, 13)
    o.way([tb, th], TUNNEL)
    o.way([th, o.node(140, 13)], up)


def test_a_platform_is_reached_only_where_no_track_lies_between(tmp_path: Path) -> None:
    o = OsmXml()
    _terminus(o)
    a = _build(
        tmp_path,
        o,
        platform("P1", "1", 0, 2),
        platform("P3", "3", 0, 20),
        platform("P5", "5", 0, 42),
    )
    by_id = {p.platform_id: p for p in a.platforms}
    p1, p3 = by_id["P1"], by_id["P3"]
    assert p1.length_m == pytest.approx(200, abs=0.5)
    # its own stairs, and the head's stairs 40 m beyond its end (where no train of track 1
    # stands); not island B's stairs at 80 m, across tracks 2 and 3
    assert [ap.position_m for ap in p1.access_points] == pytest.approx([110, 240], abs=0.5)
    assert [ap.position_m for ap in p3.access_points] == pytest.approx([80, 240], abs=0.5)
    own, head = p1.access_points
    assert distance_m(own.lat, own.lon, *latlon(10, 2)) < 0.5
    assert distance_m(head.lat, head.lon, *latlon(140, 13)) < 0.5
    (pair,) = [p for p in a.pairs if (p.from_platform_id, p.to_platform_id) == ("P1", "P5")]
    # from its own stairs, although island B's are nearer platform 5
    assert [pair.paths[0].from_position_m, pair.paths[0].to_position_m] == pytest.approx(
        [110, 110], abs=0.5
    )
    assert {p.from_position_m for p in pair.paths} <= {ap.position_m for ap in p1.access_points}


def test_a_section_before_the_platform_has_negative_positions(tmp_path: Path) -> None:
    o = OsmXml()
    w0, w1, mid0, mid1 = o.node(-100, 0), o.node(-100, 4), o.node(0, 0), o.node(0, 4)
    e0, e1 = o.node(100, 0), o.node(100, 4)
    o.way([mid0, e0, e1, mid1, mid0], {**PLATFORM, "ref": "1a"})
    o.way([w0, mid0, mid1, w1, w0], {**PLATFORM, "ref": "1b"})
    o.way([o.node(-50, 2), o.node(-50, -30)], {"highway": "footway"})  # off section 1b
    o.way([o.node(50, 2), o.node(50, -30)], {"highway": "footway"})  # off section 1a
    a = _build(tmp_path, o, platform("A", "1a", 50, 2), platform("B", "1b", -50, 2))
    by_id = {p.platform_id: p for p in a.platforms}
    assert by_id["A"].length_m == pytest.approx(100, abs=0.5)
    assert [ap.position_m for ap in by_id["A"].access_points] == pytest.approx([-50, 50], abs=0.5)
    assert [ap.position_m for ap in by_id["B"].access_points] == pytest.approx([50, 150], abs=0.5)


# --- paths per access group ---------------------------------------------------------------------


def test_each_access_group_gets_its_own_path_after_the_pairs_own(tmp_path: Path) -> None:
    o = OsmXml()
    _two_exits(o)
    a = _build(tmp_path, o, platform("A", "1", 0, 2), platform("B", "2", 0, 42))
    (pair,) = [p for p in a.pairs if (p.from_platform_id, p.to_platform_id) == ("A", "B")]
    east, west = pair.paths
    assert [east.from_position_m, east.to_position_m] == pytest.approx([160, 100], abs=0.5)
    assert [west.from_position_m, west.to_position_m] == pytest.approx([20, 100], abs=0.5)
    assert west.horizontal_m == pytest.approx(east.horizontal_m + 20, abs=0.5)
    for profile in quality.PROFILES:  # every default profile keeps the pair's own best path
        assert quality.best_path(pair.paths, profile) is east
    # platform 2 has one exit: nothing to add
    (back,) = [p for p in a.pairs if (p.from_platform_id, p.to_platform_id) == ("B", "A")]
    (only,) = back.paths
    assert [only.from_position_m, only.to_position_m] == pytest.approx([100, 160], abs=0.5)


def test_same_platform_paths_have_no_positions(tmp_path: Path) -> None:
    o = OsmXml()
    _two_exits(o)
    a = _build(tmp_path, o, platform("A", "1", -50, 2), platform("A2", "1", 50, 3))
    (pair,) = [p for p in a.pairs if (p.from_platform_id, p.to_platform_id) == ("A", "A2")]
    (path,) = pair.paths
    assert path.segments[0].kind == SegmentKind.PLATFORM
    assert (path.from_position_m, path.to_position_m) == (None, None)


def test_a_path_that_is_never_faster_from_any_door_is_dominated() -> None:
    def path(horizontal: float, start: float, end: float) -> PathFeatures:
        return PathFeatures(
            horizontal_m=horizontal,
            stairs_up_rise_m=0,
            stairs_down_rise_m=0,
            geometry=GeometrySource.OSM,
            from_position_m=start,
            to_position_m=end,
        )

    def s(p: PathFeatures) -> tuple[float, ...]:
        return build._seconds(p)

    near, far = path(50, 100, 100), path(80, 110, 100)
    # 30 m more path for a start 10 m away: never worth it
    assert build._dominates(near, s(near), far, s(far))
    # a start 100 m away saves walking along the platform from doors near it
    away = path(80, 200, 100)
    assert not build._dominates(near, s(near), away, s(away))
    no_position = path(80, 110, 100).model_copy(update={"from_position_m": None})
    assert not build._dominates(near, s(near), no_position, s(no_position))


# --- loading -----------------------------------------------------------------------------------


def test_loading_shares_equal_segments(tmp_path: Path) -> None:
    o = OsmXml()
    _two_exits(o)
    a = _build(tmp_path, o, platform("A", "1", 0, 2), platform("B", "2", 0, 42))
    path = build.write_artefact(a, tmp_path / "stations")
    (loaded,) = load_station_artefacts(tmp_path / "stations").values()
    assert loaded == StationArtefact.model_validate_json(path.read_text(encoding="utf-8")) == a
    (pair,) = [p for p in loaded.pairs if (p.from_platform_id, p.to_platform_id) == ("A", "B")]
    east, west = pair.paths
    assert east.segments[-1] == west.segments[-1]  # the same stair up to platform 2
    assert east.segments[-1] is west.segments[-1]
