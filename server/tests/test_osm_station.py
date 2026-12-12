"""Station builder on small synthetic stations (OSM XML written in tmp_path).

Each station is a floor plan in local metres (x east along the tracks, y north).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from osm_fixtures import OsmXml, platform, target
from sprinter_contracts.common import Mode
from sprinter_contracts.station import (
    Coverage,
    GeometrySource,
    PathFeatures,
    SafetyFlag,
    SegmentKind,
    StationArtefact,
)
from sprinter_data.osm import build
from sprinter_data.osm.graph import _conveying, build_graph
from sprinter_data.osm.model import load_osm
from sprinter_data.osm.overrides import StationOverrides, load_overrides
from sprinter_data.osm.profiles import DEFAULT_PROFILES, PROFILES_BY_ID
from sprinter_data.osm.targets import TargetComplex

PLATFORM = {"railway": "platform", "public_transport": "platform", "train": "yes"}
TUNNEL = {"highway": "footway", "tunnel": "yes", "layer": "-1"}


def island_station(o: OsmXml, *, escalator: str | None = None, steps_b: int = 30) -> dict[str, int]:
    """Two islands over a passenger tunnel (Rotterdam-like):

    - island A: 'Spoor 6' (y 0..5) and 'Spoor 7' (y 5..10) drawn as two areas sharing an edge;
    - island B: one area ref '13;14' (y 40..50);
    - a tunnel footway at x=0 under both (its nodes lie inside the platforms in 2D!);
    - 30-step stairs from the tunnel up to a dangling top inside each island;
    - optionally an escalator tunnel -> island B (``conveying`` given).
    """
    ids: dict[str, int] = {}
    a0, a1, a2, a3 = o.node(-100, 0), o.node(100, 0), o.node(100, 5), o.node(-100, 5)
    a4, a5 = o.node(100, 10), o.node(-100, 10)
    ids["spoor6"] = o.way([a0, a1, a2, a3, a0], {**PLATFORM, "ref": "6", "area": "yes"})
    ids["spoor7"] = o.way([a3, a2, a4, a5, a3], {**PLATFORM, "ref": "7", "area": "yes"})
    ids["b"], _ = o.rect(-100, 40, 100, 50, {**PLATFORM, "ref": "13;14"})
    t0, ta, tb, te, t1 = (o.node(0, y) for y in (-10, 3, 45, 47, 60))
    ids["tunnel"] = o.way([t0, ta, tb, te, t1], TUNNEL)
    sa, sb = o.node(10, 3), o.node(10, 45)
    ids["stairs_a"] = o.way([ta, sa], {"highway": "steps", "incline": "up", "step_count": "30"})
    stairs_b = {"highway": "steps", "incline": "up", "step_count": str(steps_b)}
    ids["stairs_b"] = o.way([tb, sb], stairs_b)
    ids["tunnel_a"], ids["top_a"] = ta, sa
    if escalator is not None:
        eb = o.node(-8, 47)
        tags = {"highway": "steps", "incline": "up", "conveying": escalator}
        ids["escalator"] = o.way([te, eb], tags)
    return ids


def island_target(complex_id: str = "stoparea:test") -> TargetComplex:
    return target(
        platform("P6", "6", 0, 2),
        platform("P7", "7", 0, 8),
        platform("P14", "14", 0, 47),
        complex_id=complex_id,
    )


def _build(
    tmp_path: Path, o: OsmXml, t: TargetComplex, ov: StationOverrides | None = None
) -> build.StationReport:
    return build.build_station(t, load_osm(o.write(tmp_path / "s.osm")), source=None, overrides=ov)


def _pair(r: build.StationReport, a: str, b: str) -> list[PathFeatures]:
    for p in r.artefact.pairs:
        if (p.from_platform_id, p.to_platform_id) == (a, b):
            return list(p.paths)
    raise AssertionError(f"no pair {a}->{b}")


def test_island_station_routes_through_the_tunnel(tmp_path: Path) -> None:
    o = OsmXml()
    island_station(o)
    r = _build(tmp_path, o, island_target())
    a = r.artefact
    assert a.coverage == Coverage.OSM_ROUTED and a.unmapped_platforms == []
    assert {m.platform.code: m.how for m in r.matches} == {"6": "ref", "7": "ref", "14": "ref"}
    (path,) = _pair(r, "P6", "P14")
    assert path.stairs_down_rise_m == pytest.approx(30 * 0.17)
    assert path.stairs_up_rise_m == pytest.approx(30 * 0.17)
    assert path.horizontal_m == pytest.approx(42.0, abs=0.2)  # tunnel only: stairs excluded
    kinds = [s.kind for s in path.segments]
    assert kinds == [SegmentKind.STAIRS, SegmentKind.WALK, SegmentKind.STAIRS]
    assert path.segments[0].rise_m < 0 < path.segments[2].rise_m
    assert "30 steps" in (path.segments[0].label or "")
    assert path.geometry == GeometrySource.OSM
    # the tunnel runs under the platforms but its nodes never stand on them
    p6 = next(p for p in a.platforms if p.platform_id == "P6")
    assert [ap.position_m for ap in p6.access_points] == [pytest.approx(110.0)]
    assert any(n.startswith("Map data © OpenStreetMap contributors") for n in a.notes)


def test_two_faces_of_an_island_are_one_platform(tmp_path: Path) -> None:
    o = OsmXml()
    island_station(o)
    r = _build(tmp_path, o, island_target())
    (path,) = _pair(r, "P7", "P6")
    assert path.horizontal_m == pytest.approx(10.0, abs=0.5)  # max(10, GTFS distance 6 m)
    assert path.segments[0].kind == SegmentKind.PLATFORM
    assert "one island" in (path.segments[0].label or "")
    # platform 7 has no stairs of its own: it borrows island A's access point
    assert _pair(r, "P7", "P14")[0].stairs_up_rise_m > 0


def test_escalator_is_only_used_in_its_running_direction(tmp_path: Path) -> None:
    o = OsmXml()
    island_station(o, escalator="forward")
    r = _build(tmp_path, o, island_target())
    up = _pair(r, "P6", "P14")
    assert any(e.direction == "up" for p in up for e in p.escalators)
    relaxed = PROFILES_BY_ID[DEFAULT_PROFILES[0].id]
    assert up[0] == min(up, key=relaxed.path_time_s)
    down = _pair(r, "P14", "P6")
    assert all(not p.escalators for p in down)  # it runs up only: walk down the stairs


def test_reversible_escalator_works_both_ways(tmp_path: Path) -> None:
    o = OsmXml()
    island_station(o, escalator="reversible", steps_b=60)  # a long stair: take the escalator
    r = _build(tmp_path, o, island_target())
    down = _pair(r, "P14", "P6")
    escalators = [e for p in down for e in p.escalators]
    assert escalators and escalators[0].direction == "down"
    seg = next(s for p in down for s in p.segments if s.kind == SegmentKind.ESCALATOR)
    assert "running direction unknown" in (seg.label or "")


@pytest.mark.parametrize(
    ("tags", "expected"),
    [
        ({"conveying": "forward"}, "forward"),
        ({"conveying": "backward"}, "backward"),
        ({"conveying": "yes", "oneway": "yes"}, "forward"),  # common NL tagging
        ({"conveying": "yes", "oneway": "-1"}, "backward"),
        ({"conveying": "yes"}, "reversible"),
        ({"conveying": "reversible"}, "reversible"),
        ({}, "no"),
        ({"conveying": "maybe"}, "no"),
    ],
)
def test_conveying(tags: dict[str, str], expected: str) -> None:
    assert _conveying(tags, None) == expected


def bridge_or_detour(o: OsmXml) -> None:
    """Two linear platforms 20 m apart: a short footbridge with 29 steps up and down, or a
    flat walk of 62 m round their ends. Slow climbers take the bridge, fast runners the
    detour."""
    p1, _ = o.line([(-50, 0), (0, 0), (50, 0)], {**PLATFORM, "ref": "1"})
    p2, _ = o.line([(-50, 20), (0, 20), (50, 20)], {**PLATFORM, "ref": "2"})
    nodes = {w: n for w, n, _ in o.ways}
    a, b = nodes[p1][1], nodes[p2][1]
    top_a, top_b = o.node(0, 4), o.node(0, 16)
    steps = {"highway": "steps", "incline": "up", "step_count": "29"}
    o.way([a, top_a], steps)
    o.way([top_a, top_b], {"highway": "footway", "bridge": "yes", "layer": "1"})
    o.way([b, top_b], steps)
    end_a, end_b = nodes[p1][2], nodes[p2][2]
    mid1, mid2 = o.node(71, 0), o.node(71, 20)
    o.way([end_a, mid1, mid2, end_b], {"highway": "footway"})


def test_profiles_pick_different_paths(tmp_path: Path) -> None:
    o = OsmXml()
    bridge_or_detour(o)
    t = target(platform("A", "1", 0, 0), platform("B", "2", 0, 20))
    r = _build(tmp_path, o, t)
    paths = _pair(r, "A", "B")
    assert len(paths) == 2
    stairs, flat = paths
    assert stairs.stairs_up_rise_m == pytest.approx(29 * 0.17)
    assert flat.stairs_up_rise_m == 0 and flat.horizontal_m == pytest.approx(62, abs=0.5)
    by = {p.id.value: p for p in DEFAULT_PROFILES}
    assert by["relaxed"].path_time_s(stairs) < by["relaxed"].path_time_s(flat)
    assert by["sprint"].path_time_s(flat) < by["sprint"].path_time_s(stairs)
    found = r.found[("A", "B")]
    assert [f.profile_ids for f in found] == [("relaxed", "brisk"), ("running", "sprint")]


def lift_station(o: OsmXml, *, with_stairs: bool) -> None:
    """Platform A at street level; platform B up on a viaduct (level 1), reached by a lift
    (elevator node joining a level-0 and a level-1 footway) and optionally by stairs."""
    o.rect(-50, 0, 50, 6, {**PLATFORM, "ref": "1", "level": "0"})
    o.rect(-50, 30, 50, 36, {**PLATFORM, "ref": "2", "level": "1"})
    lift = o.node(0, 18, {"highway": "elevator"})
    a, b = o.node(0, 3), o.node(0, 33)
    o.way([a, o.node(0, 10), lift], {"highway": "footway", "level": "0"})
    o.way([lift, o.node(0, 25), b], {"highway": "footway", "level": "1"})
    if with_stairs:
        s0, s1 = o.node(20, 3), o.node(20, 33)
        o.way([s0, o.node(20, 12)], {"highway": "footway", "level": "0"})
        o.way([o.node(20, 12)], {})  # a stray one-node way is ignored
        o.way([s0, s1], {"highway": "steps", "level": "0;1"})


def test_lift_only_when_there_is_no_other_way(tmp_path: Path) -> None:
    o = OsmXml()
    lift_station(o, with_stairs=False)
    t = target(platform("A", "1", 0, 3), platform("B", "2", 0, 33))
    r = _build(tmp_path, o, t)
    (path,) = _pair(r, "A", "B")
    assert path.lifts == 1
    assert [s.kind for s in path.segments].count(SegmentKind.LIFT) == 1
    assert r.graph.stats["lifts"] == 1


def test_stairs_beat_the_lift(tmp_path: Path) -> None:
    o = OsmXml()
    lift_station(o, with_stairs=True)
    t = target(platform("A", "1", 0, 3), platform("B", "2", 0, 33))
    r = _build(tmp_path, o, t)
    paths = _pair(r, "A", "B")
    assert all(p.lifts == 0 for p in paths)
    seg = next(s for s in paths[0].segments if s.kind == SegmentKind.STAIRS)
    assert seg.rise_m == pytest.approx(4.5)  # one level, direction from the levels
    assert "direction from levels" in (seg.label or "")


def test_disconnected_and_unmapped_platforms_are_reported(tmp_path: Path) -> None:
    o = OsmXml()
    island_station(o)
    o.rect(-100, 80, 100, 90, {**PLATFORM, "ref": "20"})  # mapped, but nothing reaches it
    t = target(
        platform("P6", "6", 0, 2),
        platform("P14", "14", 0, 47),
        platform("P20", "20", 0, 85),
        platform("P30", "30", 0, 120),  # no OSM platform at all
    )
    r = _build(tmp_path, o, t)
    a = r.artefact
    assert a.coverage == Coverage.OSM_PARTIAL
    assert a.unmapped_platforms == ["P30"]
    assert ("P6", "P20") in r.missing_pairs and ("P30", "P6") in r.missing_pairs
    assert {(p.from_platform_id, p.to_platform_id) for p in a.pairs} == {
        ("P6", "P14"),
        ("P14", "P6"),
    }
    assert any("not connected" in n for n in a.notes)
    assert any("no OSM path" in n for n in a.notes)
    assert any("no OSM platform with ref 30" in n for n in a.notes)


def test_nothing_routable_is_heuristic(tmp_path: Path) -> None:
    o = OsmXml()
    o.rect(-100, 0, 100, 10, {**PLATFORM, "ref": "1"})
    r = _build(tmp_path, o, target(platform("A", "1", 0, 5), platform("B", "9", 0, 50)))
    assert r.artefact.coverage == Coverage.HEURISTIC
    assert r.artefact.pairs == []


def test_sections_and_whole_platforms(tmp_path: Path) -> None:
    o = OsmXml()
    o.rect(-150, 0, 150, 10, {**PLATFORM, "ref": "5a;5b"})
    o.rect(-150, 40, 150, 50, {**PLATFORM, "ref": "8"})
    t = target(
        platform("P5", "5", 0, 5),
        platform("P5a", "5a", -75, 5),
        platform("P5b", "5b", 75, 5),
        platform("P8a", "8a", -75, 45),
    )
    r = _build(tmp_path, o, t)
    how = {m.platform.code: m.how for m in r.matches}
    assert how == {
        "5": "ref (OSM sections)",
        "5a": "ref",
        "5b": "ref",
        "8a": "ref (GTFS section of OSM platform)",
    }
    (along,) = _pair(r, "P5a", "P5b")
    assert along.horizontal_m == pytest.approx(150, abs=1)  # GTFS stop distance, same platform


def test_metro_matched_by_mode_and_proximity(tmp_path: Path) -> None:
    o = OsmXml()
    island_station(o)
    # an untagged platform area over the metro tunnel is a tram stop at street level
    o.rect(-20, -60, 20, -55, {"public_transport": "platform", "railway": "platform"})
    o.line([(-50, -50), (50, -50)], {"railway": "tram"})
    metro = {**PLATFORM, "train": "no", "subway": "yes", "level": "-2", "layer": "-2"}
    m = o.rect(-40, -70, 40, -62, metro)[1]
    o.line([(-50, -66), (50, -66)], {"railway": "subway", "tunnel": "yes", "layer": "-2"})
    o.way([o.nodes[-1][0] - 1, m[0]], {"highway": "footway", "tunnel": "yes", "layer": "-2"})
    t = target(platform("P6", "6", 0, 2), platform("M1", None, 0, -60, Mode.METRO))
    r = _build(tmp_path, o, t)
    (match,) = [x for x in r.matches if x.platform.platform_id == "M1"]
    assert match.features[0].tags.get("subway") == "yes"
    assert match.how.startswith("nearest metro platform")
    tram = next(f for f in r.graph.platforms if f.mode == Mode.TRAM)
    assert "subway" not in tram.tags
    assert any("matched by mode and proximity" in n for n in r.artefact.notes)


def test_level_crossing_is_flagged_and_unmarked_track_is_not_crossed(tmp_path: Path) -> None:
    o = OsmXml()
    o.rect(-50, 0, 50, 5, {**PLATFORM, "ref": "1"})
    o.rect(-50, 20, 50, 25, {**PLATFORM, "ref": "2"})
    xing = o.node(40, 12, {"railway": "crossing"})
    plain = o.node(-40, 12)
    o.line([(-60, 12), (60, 12)], {"railway": "rail"})
    track = o.ways[-1]
    o.ways[-1] = (track[0], [track[1][0], plain, xing, track[1][1]], track[2])
    o.way([o.node(40, 3), xing, o.node(40, 22)], {"highway": "footway"})
    o.way([o.node(-40, 3), plain, o.node(-40, 22)], {"highway": "footway"})
    r = _build(tmp_path, o, target(platform("A", "1", 0, 2), platform("B", "2", 0, 22)))
    (path,) = _pair(r, "A", "B")
    assert path.safety_flags == [SafetyFlag.LEVEL_CROSSING]
    assert any(s.kind == SegmentKind.CROSSING for s in path.segments)
    assert any("without railway=crossing" in i for i in r.graph.issues)


def test_overlong_paths_are_rejected(tmp_path: Path) -> None:
    o = OsmXml()
    a = o.rect(-10, 0, 10, 5, {**PLATFORM, "ref": "1"})[1]
    b = o.rect(-10, 30, 10, 35, {**PLATFORM, "ref": "2"})[1]
    o.way([a[0], o.node(-10, -450), o.node(-11, 480), b[3]], {"highway": "footway"})
    r = _build(tmp_path, o, target(platform("A", "1", 0, 2), platform("B", "2", 0, 32)))
    assert r.artefact.pairs == []
    assert r.rejected_paths and "> 800 m" in r.rejected_paths[0]


def test_paths_with_too_many_lift_rides_are_rejected(tmp_path: Path) -> None:
    o = OsmXml()
    a = o.rect(-10, 0, 10, 5, {**PLATFORM, "ref": "1"})[1]
    b = o.rect(-10, 70, 10, 75, {**PLATFORM, "ref": "2"})[1]
    prev, level = a[3], 0
    for i in range(6):  # six lifts in a row, alternating level 0 / 1
        lift = o.node(0, 10 + 10 * i, {"highway": "elevator"})
        o.way([prev, lift], {"highway": "footway", "level": str(level)})
        prev, level = lift, 1 - level
    o.way([prev, b[0]], {"highway": "footway", "level": str(level)})
    r = _build(tmp_path, o, target(platform("A", "1", 0, 2), platform("B", "2", 0, 72)))
    assert r.artefact.pairs == []
    assert any("lift rides > 5" in x for x in r.rejected_paths)


def test_multipolygon_platform(tmp_path: Path) -> None:
    o = OsmXml()
    n = [o.node(-50, 0), o.node(50, 0), o.node(50, 6), o.node(-50, 6)]
    w1 = o.way([n[0], n[1], n[2]], {})
    w2 = o.way([n[2], n[3], n[0]], {})
    o.relation(
        [("w", w1, "outer"), ("w", w2, "outer")], {"type": "multipolygon", **PLATFORM, "ref": "3"}
    )
    o.relation([("w", 999999, "outer")], {"type": "multipolygon", **PLATFORM, "ref": "4"})
    o.rect(-50, 30, 50, 36, {**PLATFORM, "ref": "5"})
    o.way([n[1], o.node(60, 15), o.node(50, 30)], {"highway": "footway"})
    o.ways[-1] = (o.ways[-1][0], [*o.ways[-1][1][:-1], o.ways[-2][1][1]], o.ways[-1][2])
    r = _build(tmp_path, o, target(platform("C", "3", 0, 3), platform("E", "5", 0, 33)))
    assert any("no closed ring" in i for i in r.graph.issues)
    assert (
        next(m for m in r.matches if m.platform.code == "3").features[0].key.startswith("relation/")
    )
    assert _pair(r, "C", "E")[0].horizontal_m > 0


# --- overrides ---------------------------------------------------------------------------------


def _write_overrides(tmp_path: Path, body: str, name: str = "stoparea_test.yaml") -> Path:
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return path


def test_overrides_fix_refs_links_and_measurements(tmp_path: Path) -> None:
    o = OsmXml()
    ids = island_station(o)
    lone = o.rect(-100, 80, 100, 90, {**PLATFORM, "ref": "twenty"})
    ov_path = _write_overrides(
        tmp_path,
        f"""
complex_id: "stoparea:test"
on_platform_default_m: 35
notes: [measured on 2026-12-07]
platforms:
  - gtfs: "20"
    osm: [way/{lone[0]}]
  - gtfs: "7"
    unmapped: true
ways:
  - osm: way/{ids["stairs_a"]}
    rise_m: 6.0
    safety_flags: [crowded]
links:
  - from: node/{ids["top_a"]}
    to: node/{lone[1][0]}
    length_m: 150
    label: corridor the mapper missed
""",
    )
    ov = load_overrides(ov_path, "stoparea:test")
    t = target(
        platform("P6", "6", 0, 2),
        platform("P7", "7", 0, 8),
        platform("P14", "14", 0, 47),
        platform("P20", "20", 0, 85),
    )
    r = _build(tmp_path, o, t, ov)
    a = r.artefact
    assert a.on_platform_default_m == 35
    assert "measured on 2026-12-07" in a.notes
    assert "P7" in a.unmapped_platforms
    (to14,) = _pair(r, "P6", "P14")
    assert to14.stairs_down_rise_m == pytest.approx(6.0)
    assert to14.safety_flags == [SafetyFlag.CROWDED]
    assert to14.geometry == GeometrySource.OSM_MANUAL
    (to20,) = _pair(r, "P6", "P20")
    assert to20.horizontal_m == pytest.approx(150)
    assert to20.segments[-1].label == "corridor the mapper missed"
    assert to20.geometry == GeometrySource.OSM_MANUAL


def test_overrides_exclude_and_redirect_vertical_ways(tmp_path: Path) -> None:
    o = OsmXml()
    ids = island_station(o, escalator="forward")
    ov = StationOverrides.model_validate(
        {
            "complex_id": "stoparea:test",
            "exclude": [f"way/{ids['stairs_b']}"],
            "ways": [{"osm": f"way/{ids['escalator']}", "conveying": "backward", "incline": "up"}],
        }
    )
    r = _build(tmp_path, o, island_target(), ov)
    # stairs B excluded; the overridden escalator runs from the platform down into the tunnel
    down = _pair(r, "P14", "P6")
    assert [e.direction for p in down for e in p.escalators] == ["down"]
    assert ("P6", "P14") in r.missing_pairs  # no way up to island B is left


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("complex_id: stoparea:other\n", "does not match"),
        ("- just a list\n", "mapping"),
        ("complex_id: stoparea:test\nsurprise: 1\n", "surprise"),
        ("complex_id: stoparea:test\nplatforms: [{gtfs: '1'}]\n", "either `osm`"),
        ("complex_id: stoparea:test\nways: [{osm: way/1}, {osm: way/1}]\n", "duplicate"),
        (
            "complex_id: stoparea:test\nlinks: [{from: node/1, to: node/2, kind: stairs}]\n",
            "rise_m",
        ),
        ("complex_id: stoparea:test\nexclude: [street/5]\n", "pattern"),
    ],
)
def test_bad_overrides_are_errors(tmp_path: Path, body: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        load_overrides(_write_overrides(tmp_path, body), "stoparea:test")


def test_missing_overrides_file_is_empty(tmp_path: Path) -> None:
    ov = load_overrides(tmp_path / "nope.yaml", "stoparea:test")
    assert ov == StationOverrides(complex_id="stoparea:test")


def test_overrides_naming_unknown_things_fail_loudly(tmp_path: Path) -> None:
    o = OsmXml()
    island_station(o)
    bad_platform = StationOverrides.model_validate(
        {"complex_id": "stoparea:test", "platforms": [{"gtfs": "6", "osm": ["way/424242"]}]}
    )
    with pytest.raises(ValueError, match="not OSM platforms"):
        _build(tmp_path, o, island_target(), bad_platform)
    bad_link = StationOverrides.model_validate(
        {"complex_id": "stoparea:test", "links": [{"from": "node/1", "to": "node/424242"}]}
    )
    with pytest.raises(ValueError, match="not in the OSM clip"):
        _build(tmp_path, o, island_target(), bad_link)


# --- vertical inference -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("steps_tags", "low", "high", "rise", "note"),
    [
        ({"incline": "down"}, {}, {}, -4.0, "rise estimated from length"),
        ({"incline": "-20%", "step_count": "10"}, {}, {}, -1.7, "10 steps"),
        ({}, {"level": "-1"}, {"level": "0"}, 4.5, "direction from levels"),
        ({"level": "-1;0"}, {"level": "-1"}, {}, 4.5, "rise from levels"),
        ({}, {"tunnel": "yes"}, {}, 4.0, "direction from layers"),
        ({}, {}, {}, 4.0, "direction unknown"),
    ],
)
def test_stair_direction_and_rise(
    tmp_path: Path,
    steps_tags: dict[str, str],
    low: dict[str, str],
    high: dict[str, str],
    rise: float,
    note: str,
) -> None:
    """A stair from a lower footway (first node) to an upper footway (last node), 8 m long."""
    o = OsmXml()
    a, b = o.node(0, 0), o.node(8, 0)
    o.way([o.node(-10, 0), a], {"highway": "footway", **low})
    o.way([b, o.node(18, 0)], {"highway": "footway", **high})
    stairs = o.way([a, b], {"highway": "steps", **steps_tags})
    g = build_graph(load_osm(o.write(tmp_path / "s.osm")), (51.9244, 4.469))
    (edge,) = [e for e in g.adj[a] if e.source == f"way/{stairs}"]
    assert edge.rise_m == pytest.approx(rise, abs=0.01)
    assert note in (edge.note or "")


def test_street_stair_over_an_underground_platform_does_not_reach_it(tmp_path: Path) -> None:
    o = OsmXml()
    metro = {**PLATFORM, "train": "no", "subway": "yes", "level": "-2", "layer": "-2"}
    o.rect(-40, -5, 40, 5, metro)
    # a street-level stair whose ends and a mid-flight node lie above the metro platform
    o.way([o.node(-30, 0), o.node(0, 1), o.node(30, 0)], {"highway": "steps", "incline": "down"})
    g = build_graph(load_osm(o.write(tmp_path / "s.osm")), (51.9244, 4.469))
    assert g.platforms[0].nodes == set()


# --- output and CLI -----------------------------------------------------------------------------


def test_artefact_json_is_line_per_pair_and_round_trips(tmp_path: Path) -> None:
    o = OsmXml()
    island_station(o)
    r = _build(tmp_path, o, island_target())
    path = build.write_artefact(r.artefact, tmp_path / "stations")
    assert path.name == "stoparea_test.json"
    text = path.read_text(encoding="utf-8")
    assert StationArtefact.model_validate_json(text) == r.artefact
    pair_lines = [ln for ln in text.splitlines() if ln.startswith('  {"from_platform_id"')]
    assert len(pair_lines) == len(r.artefact.pairs)
    assert json.loads(text)["complex_id"] == "stoparea:test"
    assert "pairs 6/6 routed" in build.summary_line(r)


def test_main_builds_requested_stations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from sprinter_data.osm import download, extract, survey

    o = OsmXml()
    island_station(o)
    clips = tmp_path / "clips"
    clips.mkdir()
    o.write(clips / "stoparea_test.osm")
    t = island_target()
    source = download.OsmSource(
        file="nl.osm.pbf",
        url=None,
        bytes=1,
        sha256="a" * 64,
        md5="b" * 32,
        osm_timestamp="2026-12-10T21:21:06Z",
    )
    manifest = extract.ClipManifest(
        clip_version=extract.CLIP_VERSION,
        source=source,
        clips={
            t.complex_id: extract.ClipEntry(
                complex_id=t.complex_id,
                file="stoparea_test.osm",
                radius_m=400,
                anchors=[],
                nodes=1,
                ways=1,
                relations=0,
            )
        },
    )
    for mod in (build, survey):
        monkeypatch.setattr(mod, "fixture_snapshot", lambda *a: tmp_path)
        monkeypatch.setattr(mod, "load_targets", lambda snap, codes: [t])
        monkeypatch.setattr(mod, "ensure_clips", lambda targets, **kw: manifest)
    out = tmp_path / "stations"
    args = ["--stations", "tst", "--clips", str(clips), "--overrides", str(tmp_path)]
    assert build.main([*args, "--out", str(out)]) == 0
    artefact = StationArtefact.model_validate_json((out / "stoparea_test.json").read_text())
    assert artefact.osm_timestamp == "2026-12-10T21:21:06Z"
    assert artefact.source_sha256 == "a" * 64
    assert "osm-routed" in capsys.readouterr().out
    assert survey.main(args) == 0
    md = capsys.readouterr().out
    assert "### Teststad Centraal (tst, `stoparea:test`)" in md
    assert "| P14 | 14 | rail |" in md
    assert "stairs: 2 (incline: 2, step_count: 2, level: 0)" in md
