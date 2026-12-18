"""Clip the Netherlands extract to the surroundings of each target complex, with pyosmium.

For every complex, keep the OSM elements within ``CLIP_RADIUS_M`` of its centre or of any of
its GTFS train, metro and tram platforms (``ClipTarget.for_complex``), completed so the clip is
self-contained:

1. nodes inside the radius (one Python pass over the nodes, grid-indexed);
2. ways that use any of those nodes, and relations that reference them (libosmium, C++);
3. of the relations, only multipolygons and public-transport stop areas are kept (never route
   relations), and multipolygon member ways are completed;
4. every node those ways need, even outside the radius, so way geometry is whole.

All targets are selected together: each element is indexed once with the targets it belongs
to, so the passes cost the same for one target as for hundreds. The clips are written in
batches of ``WRITER_BATCH`` (one pass over the extract per batch). The output depends only on
the extract and the targets.

Each clip is written to ``<out>/<complex_id with ':' -> '_'>.osm.pbf``, with a
``manifest.json`` that ties the clips to the source extract (sha256, timestamp).

Usage:
    uv run python -m sprinter_data.osm.extract [--stations rtd,ut] [--pbf FILE] [--out DIR]
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

import osmium
from pydantic import BaseModel, ConfigDict

from sprinter_contracts.common import Mode

from .download import DEFAULT_DIR, PBF_NAME, DownloadError, OsmSource, read_source_info
from .geo import LAT_M, LON_M_AT_EQUATOR, distance_m
from .targets import (
    TARGETS_FILE,
    TargetComplex,
    choose_targets,
    known_position,
    parse_stations,
)

CLIP_RADIUS_M = 400.0
CLIP_VERSION = "1"
CELL_DEG = 0.001  # grid of the near-node pass: about 111 m north-south, 69 m east-west
WRITER_BATCH = 128  # clip files open at once (macOS shells allow 256 open files by default)
WRITER_BUFFER = 256 * 1024  # bytes per clip writer; a clip is a few MB
DEFAULT_CLIP_DIR = DEFAULT_DIR / "stations"
MANIFEST = "manifest.json"
_KEEP_RELATION_TAGS = {
    ("type", "multipolygon"),
    ("public_transport", "stop_area"),
    ("public_transport", "stop_area_group"),
}


@dataclass(frozen=True)
class ClipTarget:
    key: str
    complex_id: str
    anchors: tuple[tuple[float, float], ...]
    radius_m: float = CLIP_RADIUS_M

    @classmethod
    def for_complex(cls, c: TargetComplex, radius_m: float = CLIP_RADIUS_M) -> ClipTarget:
        """Anchors: the complex centre and every train, metro and tram platform, where GTFS
        gives a position. Bus stops are no anchor, so a complex has the same clip with or
        without its bus stops, and what is built for its other platforms does not change when
        buses are added (stop boards depend on the tracks a clip holds)."""
        anchors = [(c.lat, c.lon), *((p.lat, p.lon) for p in c.platforms if p.mode != Mode.BUS)]
        known = [a for a in anchors if known_position(*a)]
        return cls(c.file_stem, c.complex_id, tuple(dict.fromkeys(known)), radius_m)

    def bbox(self) -> tuple[float, float, float, float]:
        if not self.anchors:
            raise ValueError(f"{self.complex_id}: no known position to clip around")
        lats = [a[0] for a in self.anchors]
        lons = [a[1] for a in self.anchors]
        dlat = self.radius_m / LAT_M
        dlon = self.radius_m / (LON_M_AT_EQUATOR * math.cos(math.radians(sum(lats) / len(lats))))
        return min(lats) - dlat, max(lats) + dlat, min(lons) - dlon, max(lons) + dlon

    def contains(self, lat: float, lon: float) -> bool:
        return any(distance_m(lat, lon, a, b) <= self.radius_m for a, b in self.anchors)


class ClipEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    complex_id: str
    file: str
    radius_m: float
    anchors: list[tuple[float, float]]
    nodes: int
    ways: int
    relations: int


class ClipManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    clip_version: str
    source: OsmSource
    clips: dict[str, ClipEntry]


def _cells(t: ClipTarget) -> Iterable[tuple[int, int]]:
    if not t.anchors:
        return
    lat0, lat1, lon0, lon1 = t.bbox()
    for i in range(int(lat0 / CELL_DEG), int(lat1 / CELL_DEG) + 1):
        for j in range(int(lon0 / CELL_DEG), int(lon1 / CELL_DEG) + 1):
            yield i, j


def _cell_inside(t: ClipTarget, cell: tuple[int, int]) -> bool:
    """True when the whole grid cell lies within the radius of one anchor (a disc holds a
    rectangle when it holds its four corners); 1 m to spare for the projection."""
    i, j = cell
    corners = [((i + di) * CELL_DEG, (j + dj) * CELL_DEG) for di in (0, 1) for dj in (0, 1)]
    return any(
        all(distance_m(lat, lon, a, b) <= t.radius_m - 1.0 for lat, lon in corners)
        for a, b in t.anchors
    )


Owners = tuple[int, ...]  # indexes into the targets, ascending


class _Owners:
    """Element id -> the targets it belongs to. Equal tuples are shared, so the index of a
    few million elements stays small."""

    def __init__(self) -> None:
        self.of: dict[int, Owners] = {}
        self._interned: dict[Owners, Owners] = {}

    def intern(self, owners: Iterable[int]) -> Owners:
        key = tuple(sorted(set(owners)))
        return self._interned.setdefault(key, key)

    def add(self, element: int, owners: Owners) -> None:
        old = self.of.get(element)
        if old is None:
            self.of[element] = owners
        elif not set(owners) <= set(old):
            self.of[element] = self.intern((*old, *owners))

    def copy(self) -> _Owners:
        other = _Owners()
        other.of = dict(self.of)
        other._interned = dict(self._interned)
        return other

    def count(self, n_targets: int) -> list[int]:
        counts = [0] * n_targets
        for owners in self.of.values():
            for i in owners:
                counts[i] += 1
        return counts


class _NearNodes(osmium.SimpleHandler):
    """Nodes within the radius of each target. The only pass that sees every node in Python,
    so it does as little as possible per node: one grid lookup, and a distance test only in
    cells on the edge of a target's circle."""

    def __init__(self, targets: Sequence[ClipTarget]) -> None:
        super().__init__()
        self.targets = targets
        self.near = _Owners()
        full: dict[tuple[int, int], list[int]] = {}
        edge: dict[tuple[int, int], list[int]] = {}
        for i, t in enumerate(targets):
            for cell in _cells(t):
                (full if _cell_inside(t, cell) else edge).setdefault(cell, []).append(i)
        self.cells: dict[tuple[int, int], tuple[Owners, Owners]] = {
            cell: (self.near.intern(full.get(cell, ())), tuple(sorted(edge.get(cell, ()))))
            for cell in sorted(full.keys() | edge.keys())
        }

    def node(self, n: osmium.osm.Node) -> None:
        loc = n.location
        if not loc.valid():
            return
        lat, lon = loc.lat, loc.lon
        hit = self.cells.get((int(lat / CELL_DEG), int(lon / CELL_DEG)))
        if hit is None:
            return
        inside, edge = hit
        if edge:
            extra = [i for i in edge if self.targets[i].contains(lat, lon)]
            if extra:
                self.near.of[n.id] = self.near.intern((*inside, *extra))
                return
        if inside:
            self.near.of[n.id] = inside


def _near_nodes(pbf: Path, targets: Sequence[ClipTarget]) -> _Owners:
    handler = _NearNodes(targets)
    handler.apply_file(str(pbf))
    return handler.near


def _keep_relation(tags: dict[str, str]) -> bool:
    return any(tags.get(k) == v for k, v in _KEEP_RELATION_TAGS)


def _select(pbf: Path, targets: Sequence[ClipTarget]) -> tuple[_Owners, _Owners, _Owners]:
    """(nodes, ways, relations) of every clip, each element with the targets it belongs to."""
    near = _near_nodes(pbf, targets)
    tracker = osmium.IdTracker()
    for nid in near.of:
        tracker.add_node(nid)
    tracker.complete_forward_references(str(pbf), relation_depth=0)

    nodes, ways, rels = near.copy(), _Owners(), _Owners()
    member_ways: dict[int, set[int]] = {}
    proc = osmium.FileProcessor(str(pbf), osmium.osm.WAY | osmium.osm.RELATION)
    for obj in proc.with_filter(tracker.id_filter()):
        if isinstance(obj, osmium.osm.Way):
            refs = [n.ref for n in obj.nodes]
            hit: set[int] = set()
            for r in refs:
                hit.update(near.of.get(r, ()))
            if hit:
                owners = nodes.intern(hit)
                ways.add(obj.id, owners)
                for r in refs:
                    nodes.add(r, owners)
        elif isinstance(obj, osmium.osm.Relation):
            tags = {tag.k: tag.v for tag in obj.tags}
            if not _keep_relation(tags):
                continue
            members = [(m.type, m.ref) for m in obj.members]
            hit = set()
            for kind, ref in members:
                if kind == "w":
                    hit.update(ways.of.get(ref, ()))
                elif kind == "n":
                    hit.update(near.of.get(ref, ()))
            if not hit:
                continue
            rels.add(obj.id, rels.intern(hit))
            if tags.get("type") == "multipolygon":
                for kind, ref in members:
                    if kind == "w":
                        missing = hit - set(ways.of.get(ref, ()))
                        if missing:
                            member_ways.setdefault(ref, set()).update(missing)

    if member_ways:
        wf = osmium.filter.IdFilter(member_ways)
        wf.enable_for(osmium.osm.WAY)
        for way in osmium.FileProcessor(str(pbf), osmium.osm.WAY).with_filter(wf):
            if isinstance(way, osmium.osm.Way):
                owners = ways.intern(member_ways[way.id])
                ways.add(way.id, owners)
                for n in way.nodes:
                    nodes.add(n.ref, owners)
    return nodes, ways, rels


def _write_batch(
    pbf: Path,
    batch: Sequence[int],
    paths: dict[int, Path],
    owners: tuple[_Owners, _Owners, _Owners],
) -> None:
    """One pass over the extract that writes the clips of ``batch`` (target indexes)."""
    nodes, ways, rels = owners
    wanted = set(batch)
    ids = osmium.IdTracker()
    for index, add in ((nodes, ids.add_node), (ways, ids.add_way), (rels, ids.add_relation)):
        for element, who in index.of.items():
            if not wanted.isdisjoint(who):
                add(element)
    writers = {
        i: osmium.SimpleWriter(
            osmium.io.File(str(paths[i]), "pbf"), bufsz=WRITER_BUFFER, overwrite=True
        )
        for i in batch
    }
    try:
        for obj in osmium.FileProcessor(str(pbf)).with_filter(ids.id_filter()):
            if isinstance(obj, osmium.osm.Node):
                index = nodes
            elif isinstance(obj, osmium.osm.Way):
                index = ways
            elif isinstance(obj, osmium.osm.Relation):
                index = rels
            else:
                continue
            for i in index.of.get(obj.id, ()):
                writer = writers.get(i)
                if writer is not None:
                    writer.add(obj)
    finally:
        for writer in writers.values():
            writer.close()


def clip(pbf: Path, targets: Sequence[ClipTarget], out_dir: Path) -> dict[str, ClipEntry]:
    """Write one clip per target; returns what was written.

    Element selection takes three passes over the extract whatever the number of targets;
    writing takes one more pass per ``WRITER_BATCH`` targets, so no more files than that are
    open at once.
    """
    owners = _select(pbf, targets)
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = {i: out_dir / f"{t.key}.osm.pbf.tmp" for i, t in enumerate(targets)}
    order = list(range(len(targets)))
    for start in range(0, len(order), WRITER_BATCH):
        _write_batch(pbf, order[start : start + WRITER_BATCH], tmp, owners)
    counts = [index.count(len(targets)) for index in owners]
    entries: dict[str, ClipEntry] = {}
    for i, t in enumerate(targets):
        final_path = out_dir / f"{t.key}.osm.pbf"
        tmp[i].replace(final_path)
        entries[t.complex_id] = ClipEntry(
            complex_id=t.complex_id,
            file=final_path.name,
            radius_m=t.radius_m,
            anchors=list(t.anchors),
            nodes=counts[0][i],
            ways=counts[1][i],
            relations=counts[2][i],
        )
    return entries


def read_manifest(clip_dir: Path) -> ClipManifest:
    path = clip_dir / MANIFEST
    if not path.exists():
        raise FileNotFoundError(f"{path} is missing: run `make stations` (clips the OSM extract)")
    return ClipManifest.model_validate_json(path.read_text(encoding="utf-8"))


def write_manifest(clip_dir: Path, manifest: ClipManifest) -> None:
    (clip_dir / MANIFEST).write_text(
        json.dumps(manifest.model_dump(mode="json"), indent=2, sort_keys=True) + "\n", "utf-8"
    )


def ensure_clips(
    targets: Sequence[TargetComplex],
    *,
    pbf: Path = DEFAULT_DIR / PBF_NAME,
    clip_dir: Path = DEFAULT_CLIP_DIR,
    force: bool = False,
) -> ClipManifest:
    """Clip the targets that have no up-to-date clip yet (same source, version and anchors).

    Up-to-date clips are reused even when the country extract has been deleted since.
    """
    try:
        source: OsmSource | None = read_source_info(pbf)
    except DownloadError:
        source = None
    try:
        manifest: ClipManifest | None = read_manifest(clip_dir)
    except FileNotFoundError:
        manifest = None
    if manifest is not None and (
        manifest.clip_version != CLIP_VERSION
        or (source is not None and manifest.source.sha256 != source.sha256)
    ):
        manifest = None
    clips = dict(manifest.clips) if manifest else {}
    todo = []
    for c in targets:
        t = ClipTarget.for_complex(c)
        entry = clips.get(c.complex_id)
        if (
            force
            or entry is None
            or entry.anchors != list(t.anchors)
            or not (clip_dir / entry.file).exists()
        ):
            todo.append(t)
    if source is None:
        if manifest is not None and not todo:
            return manifest
        return ClipManifest(clip_version=CLIP_VERSION, source=read_source_info(pbf), clips={})
    if todo:
        clips.update(clip(pbf, todo, clip_dir))
    result = ClipManifest(clip_version=CLIP_VERSION, source=source, clips=clips)
    if todo or manifest is None:
        write_manifest(clip_dir, result)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Clip the OSM extract around target stations.")
    parser.add_argument(
        "--stations", default="", help="IFF codes or complex ids; default: every target"
    )
    parser.add_argument("--pbf", type=Path, default=DEFAULT_DIR / PBF_NAME)
    parser.add_argument("--out", type=Path, default=DEFAULT_CLIP_DIR)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--targets", type=Path, default=TARGETS_FILE, help="targets file")
    parser.add_argument(
        "--fixture", default=None, help="take the targets from this fixture's snapshot instead"
    )
    args = parser.parse_args(argv)
    targets = choose_targets(args.fixture, args.targets, parse_stations(args.stations))
    manifest = ensure_clips(targets, pbf=args.pbf, clip_dir=args.out, force=args.force)
    for e in manifest.clips.values():
        print(f"{e.complex_id}: {e.file} nodes={e.nodes} ways={e.ways} relations={e.relations}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
