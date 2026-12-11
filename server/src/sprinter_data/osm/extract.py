"""Clip the Netherlands extract to the surroundings of each target complex, with pyosmium.

For every complex, keep the OSM elements within ``CLIP_RADIUS_M`` of its centre or of any of
its GTFS platforms, completed so the clip is self-contained:

1. nodes inside the radius (one Python pass over the nodes, grid-indexed);
2. ways that use any of those nodes, and relations that reference them (libosmium, C++);
3. of the relations, only multipolygons and public-transport stop areas are kept (never route
   relations), and multipolygon member ways are completed;
4. every node those ways need, even outside the radius, so way geometry is whole.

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

from .download import DEFAULT_DIR, PBF_NAME, DownloadError, OsmSource, read_source_info
from .geo import LAT_M, LON_M_AT_EQUATOR, distance_m
from .targets import TARGET_CODES, TargetComplex, fixture_snapshot, load_targets

CLIP_RADIUS_M = 400.0
CLIP_VERSION = "1"
CELL_DEG = 0.01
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
        anchors = [(c.lat, c.lon), *((p.lat, p.lon) for p in c.platforms)]
        return cls(c.file_stem, c.complex_id, tuple(dict.fromkeys(anchors)), radius_m)

    def bbox(self) -> tuple[float, float, float, float]:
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
    lat0, lat1, lon0, lon1 = t.bbox()
    for i in range(int(lat0 / CELL_DEG), int(lat1 / CELL_DEG) + 1):
        for j in range(int(lon0 / CELL_DEG), int(lon1 / CELL_DEG) + 1):
            yield i, j


def _near_nodes(pbf: Path, targets: Sequence[ClipTarget]) -> dict[str, set[int]]:
    grid: dict[tuple[int, int], list[ClipTarget]] = {}
    for t in targets:
        for cell in _cells(t):
            grid.setdefault(cell, []).append(t)
    near: dict[str, set[int]] = {t.key: set() for t in targets}
    for n in osmium.FileProcessor(str(pbf), osmium.osm.NODE):
        if not isinstance(n, osmium.osm.Node):
            continue
        loc = n.location
        if not loc.valid():
            continue
        lat, lon = loc.lat, loc.lon
        hits = grid.get((int(lat / CELL_DEG), int(lon / CELL_DEG)))
        if hits:
            for t in hits:
                if t.contains(lat, lon):
                    near[t.key].add(n.id)
    return near


def _keep_relation(tags: dict[str, str]) -> bool:
    return any(tags.get(k) == v for k, v in _KEEP_RELATION_TAGS)


def clip(pbf: Path, targets: Sequence[ClipTarget], out_dir: Path) -> dict[str, ClipEntry]:
    """Write one clip per target; returns what was written."""
    near = _near_nodes(pbf, targets)
    tracker = osmium.IdTracker()
    for ids in near.values():
        for nid in ids:
            tracker.add_node(nid)
    tracker.complete_forward_references(str(pbf), relation_depth=0)

    ways: dict[str, set[int]] = {t.key: set() for t in targets}
    nodes: dict[str, set[int]] = {t.key: set(near[t.key]) for t in targets}
    rels: dict[str, set[int]] = {t.key: set() for t in targets}
    member_ways: dict[int, set[str]] = {}
    proc = osmium.FileProcessor(str(pbf), osmium.osm.WAY | osmium.osm.RELATION)
    for obj in proc.with_filter(tracker.id_filter()):
        if isinstance(obj, osmium.osm.Way):
            refs = [n.ref for n in obj.nodes]
            for t in targets:
                if any(r in near[t.key] for r in refs):
                    ways[t.key].add(obj.id)
                    nodes[t.key].update(refs)
        elif isinstance(obj, osmium.osm.Relation):
            tags = {tag.k: tag.v for tag in obj.tags}
            if not _keep_relation(tags):
                continue
            members = [(m.type, m.ref) for m in obj.members]
            for t in targets:
                if any(
                    (kind == "w" and ref in ways[t.key]) or (kind == "n" and ref in near[t.key])
                    for kind, ref in members
                ):
                    rels[t.key].add(obj.id)
                    if tags.get("type") == "multipolygon":
                        for kind, ref in members:
                            if kind == "w" and ref not in ways[t.key]:
                                member_ways.setdefault(ref, set()).add(t.key)

    if member_ways:
        wf = osmium.filter.IdFilter(member_ways)
        wf.enable_for(osmium.osm.WAY)
        for way in osmium.FileProcessor(str(pbf), osmium.osm.WAY).with_filter(wf):
            if isinstance(way, osmium.osm.Way):
                refs = [n.ref for n in way.nodes]
                for key in member_ways[way.id]:
                    ways[key].add(way.id)
                    nodes[key].update(refs)

    final = osmium.IdTracker()
    for key in nodes:
        for nid in nodes[key]:
            final.add_node(nid)
        for wid in ways[key]:
            final.add_way(wid)
        for rid in rels[key]:
            final.add_relation(rid)

    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = {t.key: out_dir / f"{t.key}.osm.pbf.tmp" for t in targets}
    writers = {
        k: osmium.SimpleWriter(osmium.io.File(str(p), "pbf"), overwrite=True)
        for k, p in tmp.items()
    }
    try:
        for obj in osmium.FileProcessor(str(pbf)).with_filter(final.id_filter()):
            if isinstance(obj, osmium.osm.Node):
                for key, writer in writers.items():
                    if obj.id in nodes[key]:
                        writer.add_node(obj)
            elif isinstance(obj, osmium.osm.Way):
                for key, writer in writers.items():
                    if obj.id in ways[key]:
                        writer.add_way(obj)
            elif isinstance(obj, osmium.osm.Relation):
                for key, writer in writers.items():
                    if obj.id in rels[key]:
                        writer.add_relation(obj)
    finally:
        for writer in writers.values():
            writer.close()
    entries: dict[str, ClipEntry] = {}
    for t in targets:
        final_path = out_dir / f"{t.key}.osm.pbf"
        tmp[t.key].replace(final_path)
        entries[t.complex_id] = ClipEntry(
            complex_id=t.complex_id,
            file=final_path.name,
            radius_m=t.radius_m,
            anchors=list(t.anchors),
            nodes=len(nodes[t.key]),
            ways=len(ways[t.key]),
            relations=len(rels[t.key]),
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
    parser.add_argument("--stations", default=",".join(TARGET_CODES))
    parser.add_argument("--pbf", type=Path, default=DEFAULT_DIR / PBF_NAME)
    parser.add_argument("--out", type=Path, default=DEFAULT_CLIP_DIR)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    targets = load_targets(fixture_snapshot(), [s.strip() for s in args.stations.split(",")])
    manifest = ensure_clips(targets, pbf=args.pbf, clip_dir=args.out, force=args.force)
    for e in manifest.clips.values():
        print(f"{e.complex_id}: {e.file} nodes={e.nodes} ways={e.ways} relations={e.relations}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
