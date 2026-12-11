"""Build one StationArtefact per complex from its OSM clip.

Steps per complex:
1. pedestrian graph of the clip (``graph.py``), with the complex's overrides applied;
2. GTFS platform -> OSM platform(s): rail by ``platform_code`` vs OSM ``ref`` (sections and
   island refs handled in ``refs.py``); metro platforms have no GTFS code, so they take the
   nearest OSM metro platform (and the artefact notes say so);
3. for every ordered platform pair, up to four candidate paths (``paths.py``), sanity-checked;
4. ``data/stations/<complex_id with ':' -> '_'>.json``.

Usage:
    uv run python -m sprinter_data.osm.build [--stations rtd,ut] [--fixture tt2027_20261214]
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from sprinter_contracts.common import Mode
from sprinter_contracts.station import (
    AccessPoint,
    Coverage,
    GeometrySource,
    PathFeatures,
    PathSegment,
    PlatformPair,
    SegmentKind,
    StationArtefact,
    StationPlatform,
)

from .download import DEFAULT_DIR, PBF_NAME, DownloadError, OsmSource
from .extract import DEFAULT_CLIP_DIR, ensure_clips
from .geo import distance_m, extent_along, principal_axis
from .graph import PedestrianGraph, PlatformFeature, build_graph
from .model import OsmData, load_osm
from .overrides import StationOverrides, empty_overrides, load_overrides
from .paths import FoundPath, PathFinder, features
from .refs import match_quality
from .targets import (
    DEFAULT_FIXTURE,
    REPO_ROOT,
    TARGET_CODES,
    GtfsPlatform,
    TargetComplex,
    fixture_snapshot,
    load_targets,
)

# Bump when the output for the same inputs changes.
BUILDER_VERSION = "osm-1"
ON_PLATFORM_DEFAULT_M = 20.0  # docs/transfer-model.md HEURISTIC_ON_PLATFORM_M; nothing measured
MAX_PATH_M = 800.0
MAX_LIFTS = 5  # PathFeatures.lifts upper bound
SAME_PLATFORM_MIN_M = 10.0  # as the engine's heuristic for the same physical platform
RAIL_MATCH_M = 300.0
METRO_MATCH_M = 150.0
STATIONS_DIR = REPO_ROOT / "data" / "stations"
OVERRIDES_DIR = STATIONS_DIR / "overrides"
ATTRIBUTION = (
    "Map data © OpenStreetMap contributors, ODbL 1.0 (https://www.openstreetmap.org/copyright). "
    "This artefact is a derived database of OpenStreetMap."
)


@dataclass
class PlatformMatch:
    platform: GtfsPlatform
    features: list[PlatformFeature]
    how: str
    island: list[PlatformFeature] = field(default_factory=list)

    @property
    def nodes(self) -> set[int]:
        """Graph nodes on the platform, including the other faces of its island."""
        return {n for f in (self.island or self.features) for n in f.nodes}

    @property
    def island_keys(self) -> set[str]:
        return {f.key for f in (self.island or self.features)}

    @property
    def mapped(self) -> bool:
        return bool(self.features)


@dataclass
class StationReport:
    target: TargetComplex
    artefact: StationArtefact
    matches: list[PlatformMatch]
    missing_pairs: list[tuple[str, str]]
    rejected_paths: list[str]
    graph: PedestrianGraph
    found: dict[tuple[str, str], list[FoundPath]] = field(default_factory=dict)


# --- platform matching -----------------------------------------------------------------------


def match_platforms(
    target: TargetComplex, g: PedestrianGraph, ov: StationOverrides
) -> list[PlatformMatch]:
    by_key = {f.key: f for f in g.platforms}
    forced = {p.gtfs: p for p in ov.platforms}
    result: list[PlatformMatch] = []
    for p in target.platforms:
        here = g.proj.xy(p.lat, p.lon)
        po = forced.get(p.platform_id) or (forced.get(p.code) if p.code else None)
        if po is not None:
            if po.unmapped:
                result.append(PlatformMatch(p, [], "unmapped (override)"))
                continue
            missing = [k for k in po.osm if k not in by_key]
            if missing:
                raise ValueError(
                    f"{target.complex_id}: override for platform {po.gtfs!r} names {missing}, "
                    "which are not OSM platforms in the clip"
                )
            result.append(PlatformMatch(p, [by_key[k] for k in po.osm], "override"))
            continue
        if p.mode == Mode.RAIL and p.code:
            scored = [
                (match_quality(p.code, f.tokens), f)
                for f in g.platforms
                if f.mode in (Mode.RAIL, None) and f.distance_m(here) <= RAIL_MATCH_M
            ]
            best = max((q for q, _ in scored), default=0)
            if best == 0:
                result.append(PlatformMatch(p, [], f"unmapped: no OSM platform with ref {p.code}"))
                continue
            how = {3: "ref", 2: "ref (OSM sections)", 1: "ref (GTFS section of OSM platform)"}
            chosen = sorted((f for q, f in scored if q == best), key=lambda f: f.key)
            result.append(PlatformMatch(p, chosen, how[best]))
            continue
        near = sorted(
            (f.distance_m(here), f.key, f)
            for f in g.platforms
            if f.mode == p.mode and f.distance_m(here) <= METRO_MATCH_M
        )
        if not near:
            result.append(
                PlatformMatch(p, [], f"unmapped: no OSM {p.mode.value} platform within 150 m")
            )
            continue
        d, _, f = near[0]
        result.append(PlatformMatch(p, [f], f"nearest {p.mode.value} platform ({d:.0f} m)"))
    for m in result:
        keys = sorted({k for f in m.features for k in g.islands.get(f.key, {f.key})})
        m.island = [by_key[k] for k in keys]
    return result


# --- artefact pieces -------------------------------------------------------------------------


def _access_points(g: PedestrianGraph, m: PlatformMatch) -> tuple[list[AccessPoint], float | None]:
    if not m.features:
        return [], None
    pts = [p for f in m.features for p in f.points]
    origin, axis = principal_axis(pts)
    lo, hi = extent_along(pts, origin, axis)
    on = m.nodes
    aps: list[AccessPoint] = []
    for n in sorted(on):
        if not any(
            e.v not in on or e.kind not in (SegmentKind.PLATFORM, SegmentKind.WALK)
            for e in g.adj.get(n, ())
        ):
            continue
        x, y = g.xy[n]
        pos = (x - origin[0]) * axis[0] + (y - origin[1]) * axis[1] - lo
        lat, lon = g.latlon[n]
        osm = g.osm_node[n]
        ident = f"node/{osm}" if n == osm else f"node/{osm}@{g.level.get(n) or 'port'}"
        aps.append(
            AccessPoint(
                id=ident,
                position_m=round(max(0.0, pos), 1),
                lat=round(lat, 7),
                lon=round(lon, 7),
                level=g.level.get(n),
            )
        )
    aps.sort(key=lambda a: (a.position_m, a.id))
    return aps, round(hi - lo, 1) if hi > lo else None


def same_physical_platform(a: PlatformMatch, b: PlatformMatch) -> str | None:
    """A label when A and B stand on one physical platform: the same OSM platform, or areas
    of one island (two faces, or adjacent sections sharing an outline)."""
    kb = {f.key for f in b.features}
    for fa in a.features:
        if fa.key in kb:
            return fa.label
    if a.island_keys & b.island_keys:
        labels = sorted({f.label for f in [*a.features, *b.features]})
        return f"{' / '.join(labels)}, one island"
    return None


def same_platform_path(a: GtfsPlatform, b: GtfsPlatform, label: str) -> PathFeatures:
    d = max(SAME_PLATFORM_MIN_M, distance_m(a.lat, a.lon, b.lat, b.lon))
    return PathFeatures(
        horizontal_m=round(d, 1),
        stairs_up_rise_m=0,
        stairs_down_rise_m=0,
        geometry=GeometrySource.OSM,
        segments=[
            PathSegment(
                kind=SegmentKind.PLATFORM,
                length_m=round(d, 1),
                rise_m=0,
                label=f"same platform ({label}): along/across it, GTFS stop distance",
            )
        ],
    )


def _sane(g: PedestrianGraph, p: FoundPath) -> str | None:
    length = p.planar_length_m
    if length > MAX_PATH_M:
        return f"{length:.0f} m > {MAX_PATH_M:.0f} m"
    lifts = sum(1 for e in p.edges if e.kind == SegmentKind.LIFT)
    if lifts > MAX_LIFTS:
        return f"{lifts} lift rides > {MAX_LIFTS}"
    straight = math.dist(g.xy[p.start], g.xy[p.end])
    if length + 1.0 < straight:
        return f"{length:.0f} m shorter than the straight line {straight:.0f} m"
    return None


def build_station(
    target: TargetComplex,
    data: OsmData,
    *,
    source: OsmSource | None,
    overrides: StationOverrides | None = None,
) -> StationReport:
    ov = overrides if overrides is not None else empty_overrides(target.complex_id)
    g = build_graph(data, (target.lat, target.lon), ov)
    matches = match_platforms(target, g, ov)
    finder = PathFinder(g)

    platforms: list[StationPlatform] = []
    for m in matches:
        aps, length = _access_points(g, m)
        platforms.append(
            StationPlatform(
                platform_id=m.platform.platform_id,
                code=m.platform.code,
                mode=m.platform.mode,
                length_m=length,
                access_points=aps,
            )
        )

    pairs: list[PlatformPair] = []
    missing: list[tuple[str, str]] = []
    rejected: list[str] = []
    found_all: dict[tuple[str, str], list[FoundPath]] = {}
    mapped = [m for m in matches if m.mapped]
    for a in mapped:
        for b in mapped:
            if a is b:
                continue
            pid = (a.platform.platform_id, b.platform.platform_id)
            same = same_physical_platform(a, b)
            if same is not None:
                paths = [same_platform_path(a.platform, b.platform, same)]
            elif not (a.nodes and b.nodes):
                paths = []
            else:
                found = []
                for p in finder.candidates(a.nodes, b.nodes):
                    problem = _sane(g, p)
                    if problem:
                        rejected.append(f"{a.platform.label} -> {b.platform.label}: {problem}")
                    else:
                        found.append(p)
                found_all[pid] = found
                paths = []
                for p in found:
                    f = features(p.edges)
                    if f not in paths:
                        paths.append(f)
            if paths:
                pairs.append(
                    PlatformPair(from_platform_id=pid[0], to_platform_id=pid[1], paths=paths)
                )
            else:
                missing.append(pid)
    for m in matches:
        if not m.mapped:
            for other in matches:
                if other is not m:
                    missing.append((m.platform.platform_id, other.platform.platform_id))
                    missing.append((other.platform.platform_id, m.platform.platform_id))
    missing = sorted(set(missing))

    unmapped = sorted(m.platform.platform_id for m in matches if not m.mapped)
    if not pairs:
        coverage = Coverage.HEURISTIC
    elif missing or unmapped:
        coverage = Coverage.OSM_PARTIAL
    else:
        coverage = Coverage.OSM_ROUTED
    notes = [ATTRIBUTION, *_notes(matches, missing, rejected, g)]
    lift_only = sorted(
        (p.from_platform_id, p.to_platform_id) for p in pairs if all(x.lifts for x in p.paths)
    )
    if lift_only:
        labels = {m.platform.platform_id: m.platform.label for m in matches}
        shown = ", ".join(f"{labels[a]}->{labels[b]}" for a, b in lift_only[:12])
        more = f" (+{len(lift_only) - 12} more)" if len(lift_only) > 12 else ""
        notes.append(
            f"{len(lift_only)} pairs are only connected by a lift in OSM (risk unknown): "
            f"{shown}{more}."
        )
    notes += ov.notes
    artefact = StationArtefact(
        complex_id=target.complex_id,
        name=target.name,
        coverage=coverage,
        osm_timestamp=source.osm_timestamp if source else None,
        source_sha256=source.sha256 if source else None,
        builder_version=BUILDER_VERSION,
        on_platform_default_m=(
            ov.on_platform_default_m
            if ov.on_platform_default_m is not None
            else ON_PLATFORM_DEFAULT_M
        ),
        platforms=platforms,
        pairs=pairs,
        unmapped_platforms=unmapped,
        notes=notes,
    )
    return StationReport(target, artefact, matches, missing, rejected, g, found_all)


def _notes(
    matches: Sequence[PlatformMatch],
    missing: Sequence[tuple[str, str]],
    rejected: Sequence[str],
    g: PedestrianGraph,
) -> list[str]:
    notes = []
    for m in matches:
        if m.platform.code is None and m.mapped:
            notes.append(
                f"{m.platform.label}: GTFS has no platform code for metro; matched by mode and "
                f"proximity to {', '.join(f.key for f in m.features)} ({m.how})."
            )
        elif not m.mapped:
            notes.append(f"{m.platform.label}: {m.how}.")
        elif not m.nodes:
            notes.append(
                f"{m.platform.label}: OSM platform {', '.join(f.key for f in m.features)} is not "
                "connected to any mapped pedestrian way."
            )
    if missing:
        labels = {m.platform.platform_id: m.platform.label for m in matches}
        shown = ", ".join(f"{labels[a]}->{labels[b]}" for a, b in missing[:12])
        more = f" (+{len(missing) - 12} more)" if len(missing) > 12 else ""
        notes.append(
            f"{len(missing)} ordered platform pairs have no OSM path; the engine uses its "
            f"heuristic for them: {shown}{more}."
        )
    if rejected:
        notes.append(f"{len(rejected)} candidate paths failed the sanity checks and were dropped.")
    estimated = sum(1 for e in g.edges() if e.note and "estimated" in e.note)
    if estimated:
        notes.append(
            "Some stair/escalator rises are estimated from mapped length (no step_count or "
            "levels in OSM); see segment labels."
        )
    return notes


def artefact_path(out_dir: Path, complex_id: str) -> Path:
    return out_dir / f"{complex_id.replace(':', '_')}.json"


def dumps_artefact(artefact: StationArtefact) -> str:
    """JSON with one platform / pair / note per line: compact, yet diffs stay per pair."""
    data = artefact.model_dump(mode="json")

    def one(v: object) -> str:
        return json.dumps(v, ensure_ascii=False, separators=(",", ":"))

    lines = []
    for key, value in data.items():
        if isinstance(value, list) and value:
            items = ",\n".join(f"  {one(v)}" for v in value)
            lines.append(f" {one(key)}: [\n{items}\n ]")
        else:
            lines.append(f" {one(key)}: {one(value)}")
    return "{\n" + ",\n".join(lines) + "\n}\n"


def write_artefact(artefact: StationArtefact, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = artefact_path(out_dir, artefact.complex_id)
    path.write_text(dumps_artefact(artefact), encoding="utf-8")
    return path


def overrides_for(target: TargetComplex, overrides_dir: Path = OVERRIDES_DIR) -> StationOverrides:
    return load_overrides(overrides_dir / f"{target.file_stem}.yaml", target.complex_id)


def summary_line(r: StationReport) -> str:
    a = r.artefact
    n = len(a.platforms)
    return (
        f"{a.name} ({a.complex_id}): {a.coverage.value}; platforms {n - len(a.unmapped_platforms)}"
        f"/{n} mapped; pairs {len(a.pairs)}/{n * (n - 1)} routed; "
        f"{len(r.rejected_paths)} paths rejected"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build station artefacts from OSM.")
    parser.add_argument("--stations", default=",".join(TARGET_CODES))
    parser.add_argument("--fixture", default=DEFAULT_FIXTURE)
    parser.add_argument("--pbf", type=Path, default=DEFAULT_DIR / PBF_NAME)
    parser.add_argument("--clips", type=Path, default=DEFAULT_CLIP_DIR)
    parser.add_argument("--out", type=Path, default=STATIONS_DIR)
    parser.add_argument("--overrides", type=Path, default=OVERRIDES_DIR)
    args = parser.parse_args(argv)
    codes = [s.strip() for s in args.stations.split(",") if s.strip()]
    targets = load_targets(fixture_snapshot(args.fixture), codes)
    try:
        manifest = ensure_clips(targets, pbf=args.pbf, clip_dir=args.clips)
    except DownloadError as exc:
        print(f"stations: {exc}", file=sys.stderr)
        return 1
    for t in targets:
        clip = args.clips / manifest.clips[t.complex_id].file
        report = build_station(
            t,
            load_osm(clip),
            source=manifest.source,
            overrides=overrides_for(t, args.overrides),
        )
        path = write_artefact(report.artefact, args.out)
        shown = path.relative_to(REPO_ROOT) if path.is_relative_to(REPO_ROOT) else path
        print(f"{summary_line(report)} -> {shown}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
