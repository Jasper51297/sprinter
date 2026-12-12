"""Target complexes and their GTFS platforms, read from a timetable snapshot.

Complex ids, platform stop ids, codes and coordinates come from the snapshot (decision D11:
a complex is one interchange, train + metro). The station builder never invents platforms.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from sprinter_contracts.common import Mode
from sprinter_contracts.modes import load_mode_config
from sprinter_data.snapshot.arrow_io import read_snapshot
from sprinter_data.snapshot.build import ensure_snapshot

REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_FIXTURE = "tt2027_20261214"
# Complexes (IFF codes) that the extract, survey and build CLIs handle when no --stations is given.
TARGET_CODES: tuple[str, ...] = ("ut", "asd", "asdz", "rtd", "gvc", "amf", "sdm")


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


class TargetError(ValueError):
    """A requested station is not in the snapshot."""


def load_targets(snapshot_dir: Path, codes: list[str] | tuple[str, ...]) -> list[TargetComplex]:
    """Complexes with the given IFF codes (or complex ids), in the order asked."""
    _, tables = read_snapshot(snapshot_dir)
    complexes = tables["complexes"].to_pylist()
    platforms = tables["platforms"].to_pylist()
    by_key: dict[str, int] = {}
    for i, c in enumerate(complexes):
        by_key[c["complex_id"]] = i
        if c["iff_code"]:
            by_key[c["iff_code"]] = i
    result: list[TargetComplex] = []
    for code in codes:
        idx = by_key.get(code)
        if idx is None:
            raise TargetError(f"station {code!r} is not a complex in {snapshot_dir.name}")
        c = complexes[idx]
        plats = tuple(
            GtfsPlatform(p["platform_id"], p["code"], Mode(p["mode"]), p["lat"], p["lon"])
            for p in platforms
            if p["complex_idx"] == idx
        )
        result.append(
            TargetComplex(c["complex_id"], c["name"], c["iff_code"], c["lat"], c["lon"], plats)
        )
    return result


def fixture_snapshot(fixture: str = DEFAULT_FIXTURE, repo_root: Path = REPO_ROOT) -> Path:
    """Build (or reuse) the runtime snapshot of a frozen fixture and return its directory."""
    gtfs = repo_root / "data" / "fixtures" / "timetables" / fixture / "gtfs.zip"
    out = repo_root / "data" / "runtime" / "snapshots" / fixture
    ensure_snapshot(gtfs, out, load_mode_config(repo_root / "config" / "modes.yaml"))
    return out
