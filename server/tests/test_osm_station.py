"""Station builder on small synthetic stations (OSM XML written in tmp_path).

Each station is a floor plan in local metres (x east along the tracks, y north).
"""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

import pytest

from osm_fixtures import ORIGIN, OsmXml, platform, target
from sprinter_contracts.common import Mode
from sprinter_contracts.station import (
    Coverage,
    GeometrySource,
    PathFeatures,
    SafetyFlag,
    SegmentKind,
    StationArtefact,
    StationPlatform,
)
from sprinter_data.osm import build, extract, graph, quality, tables
from sprinter_data.osm.graph import _conveying, build_graph
from sprinter_data.osm.model import load_osm
from sprinter_data.osm.overrides import StationOverrides, load_overrides
from sprinter_data.osm.profiles import DEFAULT_PROFILES, PROFILES_BY_ID
from sprinter_data.osm.targets import GtfsPlatform, TargetComplex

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


def test_a_stair_that_ends_at_a_lift_door_reaches_the_platform(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Leiden-like: the only stairs from the tunnel to island B end at the elevator node on
    its edge; the stair, not a lift ride, connects them."""
    o = OsmXml()
    ids = island_station(o)
    o.ways = [w for w in o.ways if w[0] != ids["stairs_b"]]
    lift = o.node(20, 40, {"highway": "elevator"})
    i = next(i for i, w in enumerate(o.ways) if w[0] == ids["b"])
    wid, nodes, tags = o.ways[i]
    o.ways[i] = (wid, [nodes[0], lift, *nodes[1:]], tags)  # on the edge y=40
    tunnel_nodes = next(w[1] for w in o.ways if w[0] == ids["tunnel"])
    tunnel_end = o.node(20, 30)
    o.way([tunnel_nodes[2], tunnel_end], TUNNEL)  # from the tunnel under island B
    o.way([tunnel_end, lift], {"highway": "steps", "incline": "up", "step_count": "20"})
    r = _build(tmp_path, o, island_target())
    (path,) = _pair(r, "P6", "P14")
    assert path.lifts == 0 and path.stairs_up_rise_m == pytest.approx(20 * 0.17)
    monkeypatch.setattr(graph._Builder, "_landings", lambda self, *a: [])
    (without,) = _pair(_build(tmp_path, o, island_target()), "P6", "P14")
    assert without.lifts == 1  # what the stair's own port at the lift node gives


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


def test_a_platform_without_a_gtfs_position_is_unmapped(tmp_path: Path) -> None:
    o = OsmXml()
    island_station(o)
    nowhere = GtfsPlatform("P13", "13", Mode.RAIL, 0.0, 0.0)  # GTFS-NL: position unknown
    r = _build(tmp_path, o, target(platform("P6", "6", 0, 2), nowhere))
    assert r.artefact.unmapped_platforms == ["P13"]
    assert any(
        "P13" not in n and "13: unmapped: GTFS gives no position" in n for n in r.artefact.notes
    )
    assert extract.ClipTarget.for_complex(target(nowhere)).anchors == (ORIGIN,)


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


# --- plausibility gates (decision D29) ----------------------------------------------------------


def test_rail_platform_matched_far_from_its_gtfs_stop_is_left_to_the_heuristic(
    tmp_path: Path,
) -> None:
    o = OsmXml()
    a = o.rect(-50, 0, 50, 6, {**PLATFORM, "ref": "1"})[1]
    b = o.rect(-50, 200, 50, 206, {**PLATFORM, "ref": "2"})[1]
    o.way([a[2], b[1]], {"highway": "footway"})
    t = target(platform("A", "1", 0, 3), platform("B", "2", 0, 120))  # B: 80 m off
    r = _build(tmp_path, o, t)
    assert r.artefact.unmapped_platforms == ["B"]
    assert r.artefact.pairs == [] and r.artefact.coverage == Coverage.HEURISTIC
    assert r.gates == [(quality.Gate.PLATFORM_FAR, ("B",))]
    (note,) = [n for n in r.artefact.notes if n.startswith("gate ")]
    assert "80 m from the GTFS stop" in note
    assert quality.parse_gate_note(note) == (quality.Gate.PLATFORM_FAR, ("B",))
    near = _build(tmp_path, o, target(platform("A", "1", 0, 3), platform("B", "2", 0, 160)))
    assert near.gates == [] and len(near.artefact.pairs) == 2  # 40 m off: within the limit


def test_a_path_far_beyond_the_straight_line_is_rejected(tmp_path: Path) -> None:
    o = OsmXml()
    a = o.rect(-50, 0, 50, 6, {**PLATFORM, "ref": "1"})[1]
    b = o.rect(-50, 20, 50, 26, {**PLATFORM, "ref": "2"})[1]
    # the only connection leaves the station 200 m westwards and comes back
    o.way([a[0], o.node(-250, 0), o.node(-250, 26), b[3]], {"highway": "footway"})
    r = _build(tmp_path, o, target(platform("A", "1", 0, 3), platform("B", "2", 0, 23)))
    assert r.artefact.pairs == []
    assert sorted(r.gates) == [
        (quality.Gate.DETOUR, ("A", "B")),
        (quality.Gate.DETOUR, ("B", "A")),
    ]
    notes = [n for n in r.artefact.notes if n.startswith("gate detour: 1 -> 2: ")]
    assert len(notes) == 1 and "straight line" in notes[0]
    assert not any("have no OSM path" in n for n in r.artefact.notes)  # gated, not missing
    # the same walk without the detour is kept
    o2 = OsmXml()
    a = o2.rect(-50, 0, 50, 6, {**PLATFORM, "ref": "1"})[1]
    b = o2.rect(-50, 20, 50, 26, {**PLATFORM, "ref": "2"})[1]
    o2.way([a[0], o2.node(-60, 13), b[3]], {"highway": "footway"})
    r2 = _build(tmp_path, o2, target(platform("A", "1", 0, 3), platform("B", "2", 0, 23)))
    assert r2.gates == [] and len(r2.artefact.pairs) == 2


def test_a_change_too_slow_for_one_station_is_rejected(tmp_path: Path) -> None:
    o = OsmXml()
    a = o.rect(-50, 0, 50, 6, {**PLATFORM, "ref": "1"})[1]
    b = o.rect(-50, 526, 50, 532, {**PLATFORM, "ref": "2"})[1]
    o.way([a[2], b[1]], {"highway": "footway"})  # 520 m straight: 162 s running
    r = _build(tmp_path, o, target(platform("A", "1", 0, 3), platform("B", "2", 0, 529)))
    assert r.artefact.pairs == []
    assert {rule for rule, _ in r.gates} == {quality.Gate.SLOW}
    assert any("best running path takes 162 s" in n for n in r.artefact.notes)


@pytest.mark.parametrize(
    ("mode", "tags"),
    [
        (Mode.TRAM, {"public_transport": "platform", "railway": "platform", "tram": "yes"}),
        (Mode.BUS, {"public_transport": "platform", "highway": "platform", "bus": "yes"}),
    ],
)
def test_a_walk_to_a_street_stop_may_take_longer(
    tmp_path: Path, mode: Mode, tags: dict[str, str]
) -> None:
    """With a tram or bus stop on either side, the slow gate's limit is GATE_RUNNING_STREET_S:
    tram stops of a station lie up to 320 m from it (decision D31), bus stops up to 400 m
    (decision D32)."""
    o = OsmXml()
    a = o.rect(-50, 0, 50, 6, {**PLATFORM, "ref": "1"})[1]
    b = o.rect(-50, 526, 50, 532, tags)[1]
    o.way([a[2], b[1]], {"highway": "footway"})  # 520 m straight: 162 s running
    t = target(platform("A", "1", 0, 3), platform("S", None, 0, 529, mode))
    r = _build(tmp_path, o, t)
    assert r.gates == [] and len(r.artefact.pairs) == 2


@pytest.mark.parametrize(
    ("a", "b", "limit"),
    [
        (Mode.RAIL, Mode.RAIL, quality.GATE_RUNNING_S),
        (Mode.RAIL, Mode.METRO, quality.GATE_RUNNING_S),
        (Mode.METRO, Mode.METRO, quality.GATE_RUNNING_S),
        (Mode.RAIL, Mode.TRAM, quality.GATE_RUNNING_STREET_S),
        (Mode.TRAM, Mode.METRO, quality.GATE_RUNNING_STREET_S),
        (Mode.TRAM, Mode.TRAM, quality.GATE_RUNNING_STREET_S),
        (Mode.RAIL, Mode.BUS, quality.GATE_RUNNING_STREET_S),
        (Mode.METRO, Mode.BUS, quality.GATE_RUNNING_STREET_S),
        (Mode.TRAM, Mode.BUS, quality.GATE_RUNNING_STREET_S),
    ],
)
def test_the_slow_limit_depends_on_whether_a_street_stop_is_involved(
    a: Mode, b: Mode, limit: float
) -> None:
    assert quality.running_limit_s(a, b) == quality.running_limit_s(b, a) == limit
    assert (quality.GATE_RUNNING_S, quality.GATE_RUNNING_STREET_S) == (120.0, 240.0)


def bus_station(o: OsmXml) -> None:
    """Track 1 with a long platform reached by ramps at both ends from a street at y = -20,
    and two bus platforms beside that street (y = -32 to -28), west and east, 20 m apart."""
    a = o.rect(-100, 0, 100, 6, {**PLATFORM, "ref": "1"})[1]
    street = {x: o.node(x, -20) for x in (-150.0, -95.0, -30.0, -10.0, 10.0, 30.0, 95.0, 150.0)}
    o.way(list(street.values()), {"highway": "footway"})
    o.way([street[-95.0], a[0]], {"highway": "footway"})
    o.way([street[95.0], a[1]], {"highway": "footway"})
    bus = {"public_transport": "platform", "highway": "platform", "bus": "yes"}
    for x0 in (-30.0, 10.0):
        corner = o.rect(x0, -32, x0 + 20, -28, bus)[1]
        o.way([corner[3], street[x0]], {"highway": "footway"})
        o.way([corner[2], street[x0 + 20]], {"highway": "footway"})


def test_bus_stops_are_routed_to_trains_but_not_to_each_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Decision D32: a station map routes the changes between its bus stops and its train,
    metro and tram platforms, with the pair's own candidates only (no paths per access group,
    decision D30); a change between two bus stops is left to the engine's street heuristic, and
    the map is still complete (osm-routed)."""
    o = OsmXml()
    bus_station(o)
    t = target(
        platform("P1", "1", 0, 3),
        platform("BA", "A", -20, -30, Mode.BUS),
        platform("BB", "B", 20, -30, Mode.BUS),
    )
    r = _build(tmp_path, o, t)
    a = r.artefact
    routed = {(p.from_platform_id, p.to_platform_id) for p in a.pairs}
    assert routed == {("P1", "BA"), ("BA", "P1"), ("P1", "BB"), ("BB", "P1")}
    assert a.coverage == Coverage.OSM_ROUTED
    for pair in a.pairs:
        best = {pair.paths.index(quality.best_path(pair.paths, p)) for p in quality.PROFILES}
        assert len(pair.paths) == max(best) + 1  # own candidates only
    assert quality.routed_pair_count([p.mode for p in a.platforms]) == 4
    rows = _rows(tables.render_tables([a], {a.complex_id: "tst"})[tables.TRANSFER_TIMES])
    assert {(row["from_id"], row["to_id"]) for row in rows} == routed
    (cov,) = _rows(tables.render_tables([a], {a.complex_id: "tst"})[tables.COVERAGE])
    assert (cov["pairs"], cov["routed"]) == ("4", "4")
    assert quality.group_paths_for(Mode.RAIL, Mode.TRAM)
    assert not quality.group_paths_for(Mode.RAIL, Mode.BUS)
    assert not quality.group_paths_for(Mode.BUS, Mode.METRO)
    # Track 1 has two access groups (its ramps), so with paths per group it would have more.
    monkeypatch.setattr(build, "group_paths_for", lambda a, b: True)
    grouped = _build(tmp_path, o, t).artefact
    assert sum(len(p.paths) for p in grouped.pairs) > sum(len(p.paths) for p in a.pairs)


@pytest.mark.parametrize(
    ("modes", "count"),
    [
        ([Mode.RAIL, Mode.RAIL], 2),
        ([Mode.RAIL, Mode.BUS], 2),
        ([Mode.BUS, Mode.BUS], 0),
        ([Mode.RAIL, Mode.BUS, Mode.BUS, Mode.TRAM], 10),
    ],
)
def test_routed_pair_count_leaves_out_pairs_of_bus_stops(modes: list[Mode], count: int) -> None:
    assert quality.routed_pair_count(modes) == count


def test_a_lift_ride_does_not_count_towards_the_slow_gate(tmp_path: Path) -> None:
    o = OsmXml()
    lift_station(o, with_stairs=False)
    r = _build(tmp_path, o, target(platform("A", "1", 0, 3), platform("B", "2", 0, 33)))
    assert r.gates == [] and len(r.artefact.pairs) == 2
    assert any("only connected by a lift" in n for n in r.artefact.notes)


def test_a_road_level_crossing_is_walkable_and_flagged(tmp_path: Path) -> None:
    o = OsmXml()
    a = o.rect(-50, 0, 50, 5, {**PLATFORM, "ref": "1"})[1]
    b = o.rect(-50, 20, 50, 25, {**PLATFORM, "ref": "2"})[1]
    xing = o.node(60, 12, {"railway": "level_crossing"})
    rail = o.line([(-70, 12), (70, 12)], {"railway": "rail"})
    o.ways[-1] = (rail[0], [rail[1][0], xing, rail[1][1]], {"railway": "rail"})
    o.way([a[1], o.node(60, 2), xing, o.node(60, 22), b[2]], {"highway": "residential"})
    r = _build(tmp_path, o, target(platform("A", "1", 0, 2), platform("B", "2", 0, 22)))
    (path,) = _pair(r, "A", "B")
    assert path.safety_flags == [SafetyFlag.LEVEL_CROSSING]
    assert any("level crossing (legal; flagged" in n for n in r.artefact.notes)


def _street_over(
    tmp_path: Path, crossings: list[tuple[dict[str, str] | None, dict[str, str]]]
) -> build.StationReport:
    """Platforms 1 (y 0..5) and 2 (y 40..45), joined only by a street at x = 60 that crosses
    each ``(track tags, node tags)`` in turn at a node so tagged, on a track along y (none
    when the track tags are None: a crossing node with no mapped track)."""
    o = OsmXml()
    a = o.rect(-50, 0, 50, 5, {**PLATFORM, "ref": "1"})[1]
    b = o.rect(-50, 40, 50, 45, {**PLATFORM, "ref": "2"})[1]
    street = [a[1], o.node(60, 2)]
    for i, (track, node_tags) in enumerate(crossings):
        y = 12 + 10 * i
        xing = o.node(60, y, node_tags)
        if track is not None:
            o.way([o.node(-70, y), xing, o.node(70, y)], track)
        street.append(xing)
    o.way([*street, o.node(60, 42), b[2]], {"highway": "residential"})
    return _build(tmp_path, o, target(platform("A", "1", 0, 2), platform("B", "2", 0, 42)))


LEVEL, TRAM = SafetyFlag.LEVEL_CROSSING, SafetyFlag.TRAM_TRACKS


@pytest.mark.parametrize(
    ("track", "node", "flags"),
    [
        # train tracks (decision M21): rail, light rail (sneltram, RandstadRail), metro
        ({"railway": "rail"}, {"railway": "crossing"}, [LEVEL]),
        ({"railway": "light_rail"}, {"railway": "level_crossing"}, [LEVEL]),
        ({"railway": "subway"}, {"railway": "crossing"}, [LEVEL]),
        # tram tracks only, tagged or not, even when the node says level_crossing
        ({"railway": "tram"}, {}, [TRAM]),
        ({"railway": "tram"}, {"railway": "level_crossing"}, [TRAM]),
        ({"railway": "tram"}, {"railway": "tram_level_crossing"}, [TRAM]),
        # a tram crossing mapped with barriers is a level crossing (decision M21)
        (
            {"railway": "tram"},
            {"railway": "tram_level_crossing", "crossing:barrier": "full"},
            [LEVEL],
        ),
        ({"railway": "tram"}, {"railway": "crossing", "crossing:barrier": "half"}, [LEVEL]),
        ({"railway": "tram"}, {"railway": "tram_crossing", "crossing:barrier": "no"}, [TRAM]),
        # no mapped track: a crossing tag counts as train tracks; a tram crossing tag needs its
        # tram track
        (None, {"railway": "crossing"}, [LEVEL]),
        (None, {"railway": "level_crossing"}, [LEVEL]),
        (None, {"railway": "tram_crossing"}, []),
        (None, {}, []),
    ],
)
def test_a_crossing_is_flagged_by_the_tracks_it_crosses(
    tmp_path: Path, track: dict[str, str] | None, node: dict[str, str], flags: list[SafetyFlag]
) -> None:
    r = _street_over(tmp_path, [(track, node)])
    for a, b in (("A", "B"), ("B", "A")):
        (path,) = _pair(r, a, b)
        assert path.safety_flags == flags
        crossings = [s for s in path.segments if s.kind == SegmentKind.CROSSING]
        assert [s.safety_flags for s in crossings] == ([flags] if flags else [])


def test_a_node_on_train_and_tram_tracks_is_a_level_crossing(tmp_path: Path) -> None:
    """Train tracks win over tram tracks at a node of both (``_crossing``'s order)."""
    o = OsmXml()
    a = o.rect(-50, 0, 50, 5, {**PLATFORM, "ref": "1"})[1]
    b = o.rect(-50, 40, 50, 45, {**PLATFORM, "ref": "2"})[1]
    xing = o.node(60, 20, {"railway": "level_crossing"})
    o.way([o.node(-70, 20), xing, o.node(70, 20)], {"railway": "rail"})
    o.way([o.node(60, -10), xing, o.node(60, 50)], {"railway": "tram"})
    o.way([a[1], o.node(60, 2), xing, o.node(60, 42), b[2]], {"highway": "residential"})
    r = _build(tmp_path, o, target(platform("A", "1", 0, 2), platform("B", "2", 0, 42)))
    for x, y in (("A", "B"), ("B", "A")):
        (path,) = _pair(r, x, y)
        assert path.safety_flags == [LEVEL]


def _footway_over(
    tmp_path: Path, track: dict[str, str], walk: dict[str, str]
) -> build.StationReport:
    """Platforms 1 (y 0..5) and 2 (y 40..45), joined only by a footway (tags ``walk`` added) at
    x = 60 that crosses a track along y = 20 without sharing a node with it."""
    o = OsmXml()
    a = o.rect(-50, 0, 50, 5, {**PLATFORM, "ref": "1"})[1]
    b = o.rect(-50, 40, 50, 45, {**PLATFORM, "ref": "2"})[1]
    o.way([o.node(-70, 20), o.node(70, 20)], track)
    o.way([a[1], o.node(60, 2), o.node(60, 42), b[2]], {"highway": "footway", **walk})
    return _build(tmp_path, o, target(platform("A", "1", 0, 2), platform("B", "2", 0, 42)))


@pytest.mark.parametrize(
    ("track", "walk", "flags"),
    [
        ({"railway": "rail"}, {}, [LEVEL]),
        ({"railway": "light_rail", "level": "0"}, {"level": "0"}, [LEVEL]),
        ({"railway": "tram"}, {}, [TRAM]),
        # not provably at grade together: a tunnel, a bridge, a layer or a level apart
        ({"railway": "rail", "tunnel": "yes", "layer": "-1"}, {}, []),
        ({"railway": "rail", "bridge": "yes", "layer": "1"}, {}, []),
        ({"railway": "rail", "layer": "1"}, {}, []),
        ({"railway": "rail"}, {"layer": "1"}, []),
        ({"railway": "rail"}, {"level": "1"}, []),
        ({"railway": "rail"}, {"level": "0;1"}, []),
        ({"railway": "rail", "disused": "yes"}, {}, []),
    ],
)
def test_a_walk_crossing_a_track_without_a_shared_node_is_flagged_at_grade_only(
    tmp_path: Path, track: dict[str, str], walk: dict[str, str], flags: list[SafetyFlag]
) -> None:
    """Decision M21: OSM may draw a walkway across tracks without a node where they meet. The
    walk keeps its kind, label and length; only its flags say what it crosses."""
    r = _footway_over(tmp_path, track, walk)
    for x, y in (("A", "B"), ("B", "A")):
        (path,) = _pair(r, x, y)
        assert path.safety_flags == flags
        assert [s.kind for s in path.segments] == [SegmentKind.WALK]
        (segment,) = path.segments
        assert segment.label is not None and segment.label.startswith("footway")
        assert segment.safety_flags == flags
        assert path.horizontal_m == pytest.approx(60.6, abs=0.05)  # the same in every case


def test_a_line_across_an_area_over_a_track_is_flagged(tmp_path: Path) -> None:
    """A straight line across a pedestrian area that a tram track crosses, with no shared node."""
    o = OsmXml()
    a = o.rect(-50, 0, 50, 5, {**PLATFORM, "ref": "1"})[1]
    b = o.rect(-50, 60, 50, 65, {**PLATFORM, "ref": "2"})[1]
    square = o.rect(40, 15, 80, 50, {"highway": "pedestrian", "area": "yes"})[1]
    o.way([o.node(0, 30), o.node(120, 30)], {"railway": "tram"})
    o.way([a[1], o.node(60, 10), square[0]], {"highway": "footway"})
    o.way([square[2], o.node(60, 58), b[2]], {"highway": "footway"})
    r = _build(tmp_path, o, target(platform("A", "1", 0, 2), platform("B", "2", 0, 62)))
    (path,) = _pair(r, "A", "B")
    assert path.safety_flags == [TRAM]
    flagged = [s for s in path.segments if s.safety_flags]
    assert [(s.kind, s.label, s.safety_flags) for s in flagged] == [
        (SegmentKind.WALK, "pedestrian area", [TRAM])
    ]


def test_a_walk_over_train_and_tram_tracks_carries_both_flags_and_the_tables_count_each(
    tmp_path: Path,
) -> None:
    both = _street_over(
        tmp_path, [({"railway": "tram"}, {}), ({"railway": "rail"}, {"railway": "crossing"})]
    )
    (path,) = _pair(both, "A", "B")
    assert path.safety_flags == [LEVEL, TRAM]
    tram = _street_over(tmp_path, [({"railway": "tram"}, {})]).artefact
    assert any("2 pairs' best running path crosses tram tracks (legal" in n for n in tram.notes)
    assert not any("level crossing" in n for n in tram.notes)
    renamed = both.artefact.model_copy(update={"complex_id": "x:y"})
    out = tables.render_tables([tram, renamed], {})
    rows = _rows(out[tables.TRANSFER_TIMES])
    flags = {(r["station"], r["from"], r["to"]): r["flags"] for r in rows}
    assert flags[("stoparea:test", "1", "2")] == "tram_tracks"
    assert flags[("x:y", "1", "2")] == "level_crossing;tram_tracks"
    cov = {
        r["station"]: (r["level_crossing"], r["tram_tracks"]) for r in _rows(out[tables.COVERAGE])
    }
    assert cov == {"stoparea:test": ("0", "2"), "x:y": ("2", "2")}


METRO = {"public_transport": "platform", "railway": "platform", "subway": "yes"}


def side_platform_metro(o: OsmXml, refs: tuple[str | None, str | None]) -> None:
    """Two side platforms 12 m apart with the tracks between them, joined by a footbridge."""
    a = o.rect(-60, 0, 60, 4, {**METRO, **({"ref": refs[0]} if refs[0] else {})})[1]
    b = o.rect(-60, 12, 60, 16, {**METRO, **({"ref": refs[1]} if refs[1] else {})})[1]
    for y in (6, 10):
        o.line([(-80, y), (80, y)], {"railway": "subway"})
    bridge = {"highway": "footway", "bridge": "yes", "layer": "1"}
    up_a, up_b = o.node(-55, 2), o.node(-55, 14)
    o.way([a[3], up_a], {"highway": "steps", "incline": "up", "step_count": "30"})
    o.way([up_a, up_b], bridge)
    o.way([b[0], up_b], {"highway": "steps", "incline": "up", "step_count": "30"})


def test_metro_stops_with_codes_match_platforms_by_ref(tmp_path: Path) -> None:
    o = OsmXml()
    side_platform_metro(o, ("1", "2"))
    # both GTFS stops lie between the platforms, nearer to platform 1
    t = target(platform("S1", "1", 0, 5, Mode.METRO), platform("S2", "2", 0, 6, Mode.METRO))
    r = _build(tmp_path, o, t)
    assert [m.how for m in r.matches] == ["ref 1, metro (1 m)", "ref 2, metro (6 m)"]
    (path,) = _pair(r, "S1", "S2")
    assert path.stairs_up_rise_m == pytest.approx(5.1) and r.gates == []


def test_metro_stops_that_gtfs_cannot_place_are_ambiguous(tmp_path: Path) -> None:
    o = OsmXml()
    side_platform_metro(o, (None, None))
    t = target(platform("S1", None, 0, 5, Mode.METRO), platform("S2", None, 0, 6, Mode.METRO))
    r = _build(tmp_path, o, t)
    assert r.artefact.unmapped_platforms == ["S1", "S2"] and r.artefact.pairs == []
    assert sorted(r.gates) == [
        (quality.Gate.PLATFORM_AMBIGUOUS, ("S1",)),
        (quality.Gate.PLATFORM_AMBIGUOUS, ("S2",)),
    ]
    assert any("Which stop is on which platform is unclear" in n for n in r.artefact.notes)
    # each stop on its own platform: clear
    clear = target(platform("S1", None, 0, 2, Mode.METRO), platform("S2", None, 0, 14, Mode.METRO))
    assert _build(tmp_path, o, clear).gates == []


def test_two_stops_on_one_island_are_not_ambiguous(tmp_path: Path) -> None:
    o = OsmXml()
    o.rect(-60, 0, 60, 10, METRO)  # island
    o.rect(-60, 60, 60, 64, METRO)  # another line's platform, 50 m away
    t = target(platform("S1", None, 0, 4, Mode.METRO), platform("S2", None, 0, 6, Mode.METRO))
    r = _build(tmp_path, o, t)
    assert r.gates == []
    assert _pair(r, "S1", "S2")[0].segments[0].kind == SegmentKind.PLATFORM


@pytest.mark.parametrize(
    ("tags", "modes"),
    [
        ({"subway": "yes"}, {Mode.METRO}),
        ({"light_rail": "yes"}, {Mode.METRO, Mode.TRAM}),  # sneltram, RandstadRail
        ({"subway": "yes", "tram": "yes"}, {Mode.METRO, Mode.TRAM}),
        ({"train": "yes"}, {Mode.RAIL}),
        ({"tram": "yes", "bus": "yes"}, {Mode.TRAM, Mode.BUS}),
        ({"highway": "platform"}, {Mode.BUS}),
        ({}, set()),
    ],
)
def test_platform_modes_are_every_mode_the_tags_allow(
    tags: dict[str, str], modes: set[Mode]
) -> None:
    base = {} if "highway" in tags else {"railway": "platform", "public_transport": "platform"}
    assert graph.platform_modes({**base, **tags}) == modes


def test_tram_stops_match_light_rail_platforms_and_tram_tracks(tmp_path: Path) -> None:
    """GTFS-NL runs Utrecht's sneltram and RandstadRail 3 and 4 as tram; OSM tags their
    platforms light_rail (Utrecht Centraal) or leaves them untagged beside a light-rail track.
    A tram stop matches either; a metro stop never matches a platform beside a tram track."""
    o = OsmXml()
    o.rect(-60, 0, 60, 4, {**METRO, "subway": "no", "light_rail": "yes"})
    o.rect(-60, 40, 60, 44, {"public_transport": "platform", "railway": "platform"})
    o.line([(-80, 47), (80, 47)], {"railway": "light_rail"})
    o.rect(-60, 80, 60, 84, {"public_transport": "platform", "railway": "platform"})
    o.line([(-80, 87), (80, 87)], {"railway": "tram"})
    t = target(
        platform("T1", None, 0, 2, Mode.TRAM),
        platform("T2", "B2", 0, 42, Mode.TRAM),
        platform("T3", None, 0, 82, Mode.TRAM),
    )
    r = _build(tmp_path, o, t)
    how = {m.platform.platform_id: m.how for m in r.matches}
    assert how == {
        "T1": "nearest tram platform (0 m)",
        "T2": "nearest tram platform (0 m)",
        "T3": "nearest tram platform (0 m)",
    }
    assert {f.modes for f in r.graph.platforms} == {
        frozenset({Mode.METRO, Mode.TRAM}),
        frozenset({Mode.TRAM}),
    }
    notes = r.artefact.notes
    assert any("tram T1: GTFS has no platform code for tram; matched by mode" in n for n in notes)
    assert not any("for metro" in n for n in notes)
    street = OsmXml()
    street.rect(-60, 0, 60, 4, {"public_transport": "platform", "railway": "platform"})
    street.line([(-80, 7), (80, 7)], {"railway": "tram"})
    t = target(platform("T", None, 0, 2, Mode.TRAM), platform("M", None, 0, 2, Mode.METRO))
    how = {m.platform.platform_id: m.how for m in _build(tmp_path, street, t).matches}
    assert how["M"] == "unmapped: no OSM metro platform within 150 m"


def test_tram_stops_that_gtfs_cannot_place_are_ambiguous(tmp_path: Path) -> None:
    """The platform-ambiguous gate is the same for every stop matched by proximity."""
    o = OsmXml()
    o.rect(-60, 0, 60, 4, {"public_transport": "platform", "railway": "platform", "tram": "yes"})
    o.rect(-60, 12, 60, 16, {"public_transport": "platform", "railway": "platform", "tram": "yes"})
    t = target(platform("T1", None, 0, 5, Mode.TRAM), platform("T2", None, 0, 6, Mode.TRAM))
    r = _build(tmp_path, o, t)
    assert r.artefact.unmapped_platforms == ["T1", "T2"]
    assert sorted(r.gates) == [
        (quality.Gate.PLATFORM_AMBIGUOUS, ("T1",)),
        (quality.Gate.PLATFORM_AMBIGUOUS, ("T2",)),
    ]


def test_a_bus_stop_at_the_other_platform_leaves_the_tram_stops_ambiguous(tmp_path: Path) -> None:
    """Bus stops and the other stops are gated apart (decision D32): trams share platforms with
    buses, so a bus stop matched to the platform across the street does not settle where the
    tram stops are, and the tram stops' verdict is the one without buses. The bus stops are
    gated among themselves: one on each platform is no ambiguity, two on one platform with the
    other matched to no bus stop are."""
    o = OsmXml()
    shared = {"public_transport": "platform", "railway": "platform", "tram": "yes", "bus": "yes"}
    o.rect(-60, 0, 60, 4, shared)
    o.rect(-60, 12, 60, 16, shared)
    trams = (platform("T1", None, 0, 5, Mode.TRAM), platform("T2", None, 0, 6, Mode.TRAM))
    buses = (platform("B1", None, 0, 3, Mode.BUS), platform("B2", None, 0, 13, Mode.BUS))
    without = _build(tmp_path, o, target(*trams))
    r = _build(tmp_path, o, target(*trams, *buses))
    assert (
        sorted(r.gates)
        == sorted(without.gates)
        == [
            (quality.Gate.PLATFORM_AMBIGUOUS, ("T1",)),
            (quality.Gate.PLATFORM_AMBIGUOUS, ("T2",)),
        ]
    )
    assert r.artefact.unmapped_platforms == ["T1", "T2"]
    assert not any(ids[0].startswith("B") for _, ids in r.gates)
    two_buses = _build(tmp_path, o, target(buses[0], platform("B3", None, 0, 2, Mode.BUS)))
    assert {ids for _, ids in two_buses.gates} == {("B1",), ("B3",)}
    assert any("matched to no bus stop" in n for n in two_buses.artefact.notes)


def test_a_negative_layer_at_ground_level_is_a_drawing_order(tmp_path: Path) -> None:
    """Sloterdijk-like: platforms under a viaduct carry layer=-1 with level=0; the footway on
    them has neither tag and still stands on them. A tunnel below them does not."""
    o = OsmXml()
    under = {**PLATFORM, "layer": "-1", "level": "0"}
    a = o.rect(-50, 0, 50, 5, {**under, "ref": "3"})[1]
    b = o.rect(-50, 20, 50, 25, {**under, "ref": "4"})[1]
    o.way([a[1], o.node(60, 12), b[2]], {"highway": "footway"})  # at grade around the end
    o.way([a[0], o.node(-60, 12), b[3]], {"highway": "footway", "layer": "-2"})  # below
    r = _build(tmp_path, o, target(platform("A", "3", 0, 2), platform("B", "4", 0, 22)))
    (path,) = _pair(r, "A", "B")
    assert path.segments[0].label == "footway" and path.horizontal_m == pytest.approx(32, abs=0.5)
    assert len(r.matches[0].nodes) == 1  # the tunnel end is not on the platform


def test_a_railway_platform_tagged_highway_platform_is_not_a_bus_platform() -> None:
    from sprinter_data.osm.graph import platform_mode

    tags = {"railway": "platform", "public_transport": "platform", "highway": "platform"}
    assert platform_mode(tags) is None  # the mode comes from the nearest track
    assert platform_mode({"highway": "platform"}) == Mode.BUS
    assert platform_mode({**tags, "bus": "yes"}) == Mode.BUS


def test_gate_notes_round_trip() -> None:
    note = quality.gate_note(quality.Gate.SLOW, "metro 12 -> 1-2", "too slow", ["12", "x:9"])
    assert note == "gate slow: metro 12 -> 1-2: too slow [12 -> x:9]"
    assert quality.parse_gate_note(note) == (quality.Gate.SLOW, ("12", "x:9"))
    assert quality.parse_gate_note("12 ordered platform pairs have no OSM path [x]") is None


# --- readable tables ---------------------------------------------------------------------------


def _rows(text: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(text)))


def test_transfer_times_table_has_every_ordered_pair_with_the_engines_seconds(
    tmp_path: Path,
) -> None:
    o = OsmXml()
    island_station(o)
    t = target(
        platform("P14", "14", 0, 47),
        platform("P6", "6", 0, 2),
        platform("P7", "7", 0, 8),
        platform("P30", "30", 0, 120),  # no OSM platform: unmapped
    )
    a = _build(tmp_path, o, t).artefact
    out = tables.render_tables([a], {"stoparea:test": "tst"})
    rows = _rows(out[tables.TRANSFER_TIMES])
    assert len(rows) == 4 * 3
    assert [(r["from"], r["to"]) for r in rows[:3]] == [("6", "7"), ("6", "14"), ("6", "30")]
    row = next(r for r in rows if (r["from"], r["to"]) == ("6", "14"))
    assert row["station"] == "tst" and row["name"] == "Teststad Centraal"
    assert (row["geometry"], row["reason"], row["flags"]) == ("osm", "", "")
    assert (row["horizontal_m"], row["stairs_up_m"], row["stairs_down_m"]) == (
        "42.0",
        "5.10",
        "5.10",
    )
    for p in quality.PROFILES:
        expected = (20 + 42.0) / p.flat_pace_mps + 5.1 / p.stair_up_mps + 5.1 / p.stair_down_mps
        assert float(row[f"{p.id}_s"]) == pytest.approx(expected, abs=0.051)
    unmapped = [r for r in rows if "30" in (r["from"], r["to"])]
    assert {(r["geometry"], r["reason"], r["running_s"]) for r in unmapped} == {
        ("heuristic", "unmapped", "")
    }
    (cov,) = _rows(out[tables.COVERAGE])
    assert cov == {
        "station": "tst",
        "name": "Teststad Centraal",
        "complex_id": "stoparea:test",
        "coverage": "osm-partial",
        "platforms": "4",
        "mapped": "3",
        "pairs": "12",
        "routed": "6",
        "rise_estimated": "0",
        "rise_estimated_share": "0.00",
        "direction_unknown": "0",
        "lift_only": "0",
        "level_crossing": "0",
        "tram_tracks": "0",
        "gate_platform_far": "0",
        "gate_platform_ambiguous": "0",
        "gate_sanity": "0",
        "gate_detour": "0",
        "gate_slow": "0",
        "stop_boards": "0",
        "platforms_with_boards": "0",
    }
    assert out[tables.STOP_BOARDS] == ",".join(tables.STOP_BOARD_COLUMNS) + "\n"


def test_tables_name_the_gate_and_the_flags(tmp_path: Path) -> None:
    o = OsmXml()
    a = o.rect(-50, 0, 50, 6, {**PLATFORM, "ref": "1"})[1]
    b = o.rect(-50, 20, 50, 26, {**PLATFORM, "ref": "2"})[1]
    o.way([a[0], o.node(-250, 0), o.node(-250, 26), b[3]], {"highway": "footway"})
    o.rect(-50, 200, 50, 206, {**PLATFORM, "ref": "3"})
    t = target(platform("A", "1", 0, 3), platform("B", "2", 0, 23), platform("C", "3", 0, 120))
    detour = _build(tmp_path, o, t).artefact
    o2 = OsmXml()
    lift_station(o2, with_stairs=False)
    lift = _build(
        tmp_path, o2, target(platform("A", "1", 0, 3), platform("B", "2", 0, 33), complex_id="x:y")
    ).artefact
    out = tables.render_tables([detour, lift], {})
    rows = _rows(out[tables.TRANSFER_TIMES])
    reasons = {(r["station"], r["from"], r["to"]): r["reason"] for r in rows}
    assert reasons[("stoparea:test", "1", "2")] == "gate-detour"
    assert reasons[("stoparea:test", "1", "3")] == "gate-platform-far"
    assert reasons[("stoparea:test", "3", "2")] == "gate-platform-far"
    assert reasons[("x:y", "1", "2")] == ""
    lift_row = next(r for r in rows if r["station"] == "x:y")
    assert lift_row["lifts"] == "1" and lift_row["flags"] == "lift_only"
    assert float(lift_row["running_s"]) > 90  # the lift ride's 90 s counts, as in the engine
    cov = {r["station"]: r for r in _rows(out[tables.COVERAGE])}
    assert (cov["stoparea:test"]["gate_detour"], cov["stoparea:test"]["gate_platform_far"]) == (
        "2",
        "1",
    )
    assert cov["x:y"]["lift_only"] == "2" and cov["stoparea:test"]["rise_estimated_share"] == ""


def test_platforms_are_listed_in_natural_order() -> None:
    def sp(pid: str, code: str | None, mode: Mode = Mode.RAIL) -> StationPlatform:
        return StationPlatform(platform_id=pid, code=code, mode=mode)

    platforms = [
        sp("m", None, Mode.METRO),
        sp("10", "10"),
        sp("5a", "5a"),
        sp("5", "5"),
        sp("2", "2"),
    ]
    ordered = sorted(platforms, key=tables._platform_order)
    assert [tables.label(p) for p in ordered] == ["2", "5", "5a", "10", "metro m"]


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
        monkeypatch.setattr(mod, "choose_targets", lambda fixture, path, codes: [t])
        monkeypatch.setattr(mod, "ensure_clips", lambda targets, **kw: manifest)
    out = tmp_path / "stations"
    gone = StationArtefact(
        complex_id="stoparea:gone",
        name="Zeeland Zuid",
        coverage=Coverage.HEURISTIC,
        builder_version="osm-0",
        on_platform_default_m=20,
        platforms=[],
        pairs=[],
    )
    build.write_artefact(gone, out)  # a former target: kept when building a subset
    args = ["--clips", str(clips), "--overrides", str(tmp_path), "--out", str(out), "--jobs", "1"]
    assert build.main([*args, "--stations", "tst"]) == 0
    artefact = StationArtefact.model_validate_json((out / "stoparea_test.json").read_text())
    assert artefact.osm_timestamp == "2026-12-10T21:21:06Z"
    assert artefact.source_sha256 == "a" * 64
    printed = capsys.readouterr().out
    assert "osm-routed" in printed and "pairs: 6 of 6 have OSM paths" in printed
    coverage = (out / "coverage.csv").read_text().splitlines()
    assert [row.split(",")[0] for row in coverage[1:]] == ["tst", "stoparea:gone"]
    assert len((out / "transfer-times.csv").read_text().splitlines()) == 1 + 6
    assert build.main(args) == 0  # every target: the former one is removed
    assert "removed stoparea_gone.json" in capsys.readouterr().out
    assert not (out / "stoparea_gone.json").exists()
    assert len((out / "coverage.csv").read_text().splitlines()) == 2
    assert (
        survey.main(["--stations", "tst", "--clips", str(clips), "--overrides", str(tmp_path)]) == 0
    )
    md = capsys.readouterr().out
    assert "### Teststad Centraal (tst, `stoparea:test`)" in md
    assert "| P14 | 14 | rail |" in md
    assert "stairs: 2 (incline: 2, step_count: 2, level: 0)" in md
