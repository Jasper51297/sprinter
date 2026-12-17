"""Target complexes and their GTFS platforms, read from a timetable snapshot.

Complex ids, platform stop ids, codes and coordinates come from the snapshot (decisions D11
and D31: a complex is one interchange of train, metro and tram). The station builder never
invents platforms.
Without a list of stations, the targets are every complex with at least ``MIN_PLATFORMS``
platforms (decision D29); a complex with one platform has no platform pair to map.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from sprinter_contracts.common import Mode
from sprinter_contracts.modes import load_mode_config
from sprinter_data.snapshot.arrow_io import read_snapshot
from sprinter_data.snapshot.build import ensure_snapshot

REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_FIXTURE = "tt2027_20261214-tram"
MIN_PLATFORMS = 2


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
    """A requested station is not in the snapshot."""


def parse_stations(arg: str | None) -> list[str] | None:
    """The ``--stations`` argument of the CLIs: comma-separated IFF codes or complex ids;
    None (every target) when empty."""
    codes = [s.strip() for s in (arg or "").split(",") if s.strip()]
    return codes or None


def load_targets(
    snapshot_dir: Path, codes: list[str] | tuple[str, ...] | None = None
) -> list[TargetComplex]:
    """Complexes with the given IFF codes (or complex ids), in the order asked; without codes,
    every complex with at least ``MIN_PLATFORMS`` platforms, in snapshot order."""
    _, tables = read_snapshot(snapshot_dir)
    complexes = tables["complexes"].to_pylist()
    by_complex: dict[int, list[GtfsPlatform]] = {}
    for p in tables["platforms"].to_pylist():
        by_complex.setdefault(p["complex_idx"], []).append(
            GtfsPlatform(p["platform_id"], p["code"], Mode(p["mode"]), p["lat"], p["lon"])
        )
    if codes is None:
        chosen = [i for i in range(len(complexes)) if len(by_complex.get(i, ())) >= MIN_PLATFORMS]
    else:
        by_key: dict[str, int] = {}
        for i, c in enumerate(complexes):
            by_key[c["complex_id"]] = i
            if c["iff_code"]:
                by_key[c["iff_code"]] = i
        chosen = []
        for code in codes:
            idx = by_key.get(code)
            if idx is None:
                raise TargetError(f"station {code!r} is not a complex in {snapshot_dir.name}")
            chosen.append(idx)
    result: list[TargetComplex] = []
    for idx in chosen:
        c = complexes[idx]
        plats = tuple(by_complex.get(idx, ()))
        result.append(
            TargetComplex(c["complex_id"], c["name"], c["iff_code"], c["lat"], c["lon"], plats)
        )
    return result


def station_codes(snapshot_dir: Path) -> dict[str, str]:
    """Complex id -> IFF code of every complex that has one."""
    _, tables = read_snapshot(snapshot_dir)
    return {
        c["complex_id"]: c["iff_code"] for c in tables["complexes"].to_pylist() if c["iff_code"]
    }


def fixture_snapshot(fixture: str = DEFAULT_FIXTURE, repo_root: Path = REPO_ROOT) -> Path:
    """Build (or reuse) the runtime snapshot of a frozen fixture and return its directory."""
    gtfs = repo_root / "data" / "fixtures" / "timetables" / fixture / "gtfs.zip"
    out = repo_root / "data" / "runtime" / "snapshots" / fixture
    ensure_snapshot(gtfs, out, load_mode_config(repo_root / "config" / "modes.yaml"))
    return out
