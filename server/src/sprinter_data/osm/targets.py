"""Target complexes and their GTFS platforms, from the targets file or a timetable snapshot.

Complex ids, platform stop ids, codes and coordinates come from a snapshot (decisions D11, D31
and D32: a complex is one interchange of train, metro, tram and bus). The station builder never
invents platforms.

The targets are every complex with at least ``MIN_PLATFORMS`` platforms of which at least one
is a train, metro or tram platform (decisions D29 and D32); a complex with one platform has no
platform pair to map, and bus-only complexes use the engine's street heuristic.

The station builder reads them from the targets file (``TARGETS_FILE``): one row per platform
of each target, written by ``write_targets`` from a snapshot of the full GTFS-NL feed, with a
``provenance.json`` beside it that records the feed's sha256 and service dates. The file keeps
the targets reproducible without the feed, which is too large to commit. ``--fixture`` reads
the targets from a frozen fixture's snapshot instead.

Usage (writes the targets file from the full feed; ``make station-targets``):
    uv run python -m sprinter_data.osm.targets --gtfs FEED.zip --dates 20261214,20261215
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from sprinter_contracts.common import Mode
from sprinter_contracts.modes import load_mode_config
from sprinter_data.gtfs.timeutil import parse_service_date
from sprinter_data.snapshot.arrow_io import read_snapshot
from sprinter_data.snapshot.build import BUILDER_VERSION, build_snapshot, ensure_snapshot

REPO_ROOT = Path(__file__).resolve().parents[4]
TARGETS_DIR = REPO_ROOT / "data" / "fixtures" / "station-targets"
TARGETS_FILE = TARGETS_DIR / "targets.csv"
PROVENANCE = "provenance.json"
MIN_PLATFORMS = 2
COLUMNS = (
    "complex_id", "complex_name", "iff_code", "complex_lat", "complex_lon", "platform_id",
    "code", "mode", "lat", "lon",
)  # fmt: skip


def known_position(lat: float, lon: float) -> bool:
    """GTFS-NL gives (0, 0) for a stop whose position it does not know (stations abroad)."""
    return not (lat == 0 and lon == 0)


@dataclass(frozen=True)
class GtfsPlatform:
    platform_id: str
    code: str | None
    mode: Mode
    lat: float
    lon: float

    @property
    def label(self) -> str:
        return self.code if self.code is not None else f"{self.mode.value} {self.platform_id}"


@dataclass(frozen=True)
class TargetComplex:
    complex_id: str
    name: str
    iff_code: str | None
    lat: float
    lon: float
    platforms: tuple[GtfsPlatform, ...]

    @property
    def file_stem(self) -> str:
        """Artefact / clip file name: the complex id with ':' replaced by '_'."""
        return self.complex_id.replace(":", "_")

    @property
    def code(self) -> str:
        """The station's IFF code; the complex id for a complex without one (metro and tram)."""
        return self.iff_code or self.complex_id


class TargetError(ValueError):
    """A requested station is not a target complex, or the targets file is unusable."""


def parse_stations(arg: str | None) -> list[str] | None:
    """The ``--stations`` argument of the CLIs: comma-separated IFF codes or complex ids;
    None (every target) when empty."""
    codes = [s.strip() for s in (arg or "").split(",") if s.strip()]
    return codes or None


def is_target(platforms: Sequence[GtfsPlatform]) -> bool:
    """At least ``MIN_PLATFORMS`` platforms, at least one of them not a bus stop."""
    return len(platforms) >= MIN_PLATFORMS and any(p.mode != Mode.BUS for p in platforms)


def _choose(
    complexes: Sequence[TargetComplex], codes: Sequence[str] | None, source: str
) -> list[TargetComplex]:
    """The complexes with the given IFF codes (or complex ids), in the order asked; without
    codes, every target (``is_target``), in the given order."""
    if codes is None:
        return [c for c in complexes if is_target(c.platforms)]
    by_key: dict[str, TargetComplex] = {}
    for c in complexes:
        by_key[c.complex_id] = c
        if c.iff_code:
            by_key[c.iff_code] = c
    chosen = []
    for code in codes:
        found = by_key.get(code)
        if found is None:
            raise TargetError(f"station {code!r} is not a complex in {source}")
        chosen.append(found)
    return chosen


def snapshot_complexes(snapshot_dir: Path) -> list[TargetComplex]:
    """Every complex of a snapshot with its platforms, in snapshot order."""
    _, tables = read_snapshot(snapshot_dir)
    by_complex: dict[int, list[GtfsPlatform]] = {}
    for p in tables["platforms"].to_pylist():
        by_complex.setdefault(p["complex_idx"], []).append(
            GtfsPlatform(p["platform_id"], p["code"], Mode(p["mode"]), p["lat"], p["lon"])
        )
    return [
        TargetComplex(
            c["complex_id"],
            c["name"],
            c["iff_code"],
            c["lat"],
            c["lon"],
            tuple(by_complex.get(i, ())),
        )
        for i, c in enumerate(tables["complexes"].to_pylist())
    ]


def load_targets(
    snapshot_dir: Path, codes: list[str] | tuple[str, ...] | None = None
) -> list[TargetComplex]:
    """Complexes of a snapshot with the given IFF codes (or complex ids), in the order asked;
    without codes, every target (``is_target``), in snapshot order."""
    return _choose(snapshot_complexes(snapshot_dir), codes, snapshot_dir.name)


def station_codes(snapshot_dir: Path) -> dict[str, str]:
    """Complex id -> IFF code of every complex of a snapshot that has one."""
    return target_codes(snapshot_complexes(snapshot_dir))


def target_codes(complexes: Sequence[TargetComplex]) -> dict[str, str]:
    """Complex id -> IFF code of every complex that has one."""
    return {c.complex_id: c.iff_code for c in complexes if c.iff_code}


def render_targets(complexes: Sequence[TargetComplex]) -> str:
    """The targets file: one row per platform of each target (``is_target``), in the given
    order. Coordinates are written as Python writes floats, so they read back unchanged."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(COLUMNS)
    for c in complexes:
        if not is_target(c.platforms):
            continue
        for p in c.platforms:
            writer.writerow(
                [
                    c.complex_id, c.name, c.iff_code or "", repr(c.lat), repr(c.lon),
                    p.platform_id, p.code if p.code is not None else "", p.mode.value,
                    repr(p.lat), repr(p.lon),
                ]
            )  # fmt: skip
    return out.getvalue()


def read_targets(
    path: Path = TARGETS_FILE, codes: list[str] | tuple[str, ...] | None = None
) -> list[TargetComplex]:
    """The targets of a targets file (``render_targets``) with the given IFF codes (or complex
    ids), in the order asked; without codes, all of them, in file order. An empty code or IFF
    code is none."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise TargetError(f"{path} is missing: run `make station-targets`") from exc
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows or tuple(rows[0]) != COLUMNS:
        raise TargetError(f"{path}: want the columns {', '.join(COLUMNS)}")
    complexes: dict[str, TargetComplex] = {}
    platforms: dict[str, list[GtfsPlatform]] = {}
    try:
        for row in rows:
            cid = row["complex_id"]
            if cid not in complexes:
                complexes[cid] = TargetComplex(
                    cid,
                    row["complex_name"],
                    row["iff_code"] or None,
                    float(row["complex_lat"]),
                    float(row["complex_lon"]),
                    (),
                )
                platforms[cid] = []
            platforms[cid].append(
                GtfsPlatform(
                    row["platform_id"],
                    row["code"] or None,
                    Mode(row["mode"]),
                    float(row["lat"]),
                    float(row["lon"]),
                )
            )
    except ValueError as exc:
        raise TargetError(f"{path}: {exc}") from exc
    found = [
        TargetComplex(c.complex_id, c.name, c.iff_code, c.lat, c.lon, tuple(platforms[cid]))
        for cid, c in complexes.items()
    ]
    return _choose(found, codes, path.name)


def write_targets(snapshot_dir: Path, out_dir: Path, provenance: dict[str, object]) -> Path:
    """Write the targets of a snapshot to ``out_dir/targets.csv`` and ``provenance`` (with the
    number of targets and platforms added) to ``out_dir/provenance.json``."""
    complexes = load_targets(snapshot_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / TARGETS_FILE.name
    path.write_text(render_targets(complexes), encoding="utf-8")
    counts: dict[str, int] = {"targets": len(complexes)}
    for mode in Mode:
        n = sum(1 for c in complexes for p in c.platforms if p.mode == mode)
        if n:
            counts[f"{mode.value}_platforms"] = n
    record = {**provenance, "counts": counts}
    (out_dir / PROVENANCE).write_text(
        json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return path


def fixture_snapshot(fixture: str, repo_root: Path = REPO_ROOT) -> Path:
    """Build (or reuse) the runtime snapshot of a frozen fixture and return its directory."""
    gtfs = repo_root / "data" / "fixtures" / "timetables" / fixture / "gtfs.zip"
    out = repo_root / "data" / "runtime" / "snapshots" / fixture
    ensure_snapshot(gtfs, out, load_mode_config(repo_root / "config" / "modes.yaml"))
    return out


def choose_targets(
    fixture: str | None, targets_file: Path, codes: list[str] | None
) -> list[TargetComplex]:
    """The CLIs' targets: from a fixture's snapshot when one is named, else from the targets
    file."""
    if fixture:
        return load_targets(fixture_snapshot(fixture), codes)
    return read_targets(targets_file, codes)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write the station-map targets from a feed.")
    parser.add_argument("--gtfs", type=Path, required=True, help="the full GTFS-NL zip")
    parser.add_argument("--dates", required=True, help="comma-separated YYYYMMDD")
    parser.add_argument("--out", type=Path, default=TARGETS_DIR)
    parser.add_argument("--modes", type=Path, default=REPO_ROOT / "config" / "modes.yaml")
    parser.add_argument("--workdir", type=Path, default=None)
    args = parser.parse_args(argv)
    dates = [parse_service_date(d.strip()) for d in args.dates.split(",") if d.strip()]
    with tempfile.TemporaryDirectory(dir=args.workdir) as tmp:
        report = build_snapshot(
            args.gtfs,
            Path(tmp) / "snapshot",
            modes=load_mode_config(args.modes),
            dates=dates,
            workdir=args.workdir,
        )
        source = report.manifest.source
        path = write_targets(
            Path(tmp) / "snapshot",
            args.out,
            {
                "source": source.name,
                "source_sha256": source.sha256,
                "feed_version": source.feed_version,
                "service_dates": report.manifest.service_dates,
                "snapshot_builder_version": BUILDER_VERSION,
                "rule": "complexes with at least 2 platforms, at least one of them not a bus stop",
                "licence": "CC0-1.0 (GTFS-NL via OVapi)",
            },
        )
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
