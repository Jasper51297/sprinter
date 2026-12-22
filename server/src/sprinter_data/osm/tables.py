"""The station artefacts as readable tables (``data/stations/*.csv``, decisions D29, D30).

- ``transfer-times.csv``: one row per ordered platform pair of every artefact that a station map
  routes (``quality.routes_pair``: every pair but two bus stops), mapped or not;
- ``coverage.csv``: one row per artefact;
- ``stop-boards.csv``: one row per stop board of every platform.

They are computed from the artefacts alone, plus the IFF code of each complex from the
timetable snapshot, so ``render_tables`` on the committed artefacts reproduces the committed
tables. The column meanings are in ``data/stations/README.md``.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterable, Mapping
from pathlib import Path

from sprinter_contracts.station import SafetyFlag, StationArtefact, StationPlatform

from .quality import (
    PROFILES,
    RUNNING,
    Gate,
    Mark,
    best_path,
    flags,
    marks,
    parse_gate_note,
    routed_pair_count,
    routes_pair,
    walking_s,
)

TRANSFER_TIMES = "transfer-times.csv"
COVERAGE = "coverage.csv"
STOP_BOARDS = "stop-boards.csv"
_NUMBER = re.compile(r"(\d+)")

TRANSFER_COLUMNS = (
    "station",
    "name",
    "from",
    "to",
    "from_id",
    "to_id",
    "geometry",
    "reason",
    "horizontal_m",
    "stairs_up_m",
    "stairs_down_m",
    "escalators",
    "lifts",
    "flags",
    *(f"{p.id}_s" for p in PROFILES),
)
COVERAGE_COLUMNS = (
    "station",
    "name",
    "complex_id",
    "coverage",
    "platforms",
    "mapped",
    "pairs",
    "routed",
    "rise_estimated",
    "rise_estimated_share",
    "direction_unknown",
    "lift_only",
    "level_crossing",
    "tram_tracks",
    *(f"gate_{g.value.replace('-', '_')}" for g in Gate),
    "stop_boards",
    "platforms_with_boards",
)
STOP_BOARD_COLUMNS = (
    "station",
    "name",
    "complex_id",
    "platform",
    "position_m",
    "carriages",
    "direction",
    "track_ref",
)


def label(p: StationPlatform) -> str:
    """As ``GtfsPlatform.label``: the platform code, or mode and stop id without a code."""
    return p.code if p.code is not None else f"{p.mode.value} {p.platform_id}"


def _platform_order(p: StationPlatform) -> tuple[object, ...]:
    """Natural order: rail codes by number (2 < 10, 5 < 5a), then platforms without a code."""
    if p.code is None:
        return (1, (), p.platform_id)
    parts = tuple(int(x) if x.isdigit() else x for x in _NUMBER.split(p.code.casefold()) if x)
    key = tuple((0, x) if isinstance(x, int) else (1, x) for x in parts)
    return (0, key, p.platform_id)


def _num(x: float, nd: int = 1) -> str:
    return f"{round(x + 0.0, nd):.{nd}f}"


def _station_order(a: StationArtefact) -> tuple[str, str]:
    return (a.name.casefold(), a.complex_id)


def _reasons(a: StationArtefact) -> dict[tuple[str, ...], Gate]:
    out: dict[tuple[str, ...], Gate] = {}
    for note in a.notes:
        parsed = parse_gate_note(note)
        if parsed is not None:
            out[parsed[1]] = parsed[0]
    return out


def transfer_rows(a: StationArtefact, code: str) -> list[dict[str, str]]:
    platforms = sorted(a.platforms, key=_platform_order)
    pairs = {(p.from_platform_id, p.to_platform_id): p for p in a.pairs}
    reasons = _reasons(a)
    unmapped = set(a.unmapped_platforms)
    rows = []
    for x in platforms:
        for y in platforms:
            if x is y or not routes_pair(x.mode, y.mode):
                continue
            ids = (x.platform_id, y.platform_id)
            row = dict.fromkeys(TRANSFER_COLUMNS, "")
            row |= {
                "station": code,
                "name": a.name,
                "from": label(x),
                "to": label(y),
                "from_id": x.platform_id,
                "to_id": y.platform_id,
            }
            pair = pairs.get(ids)
            if pair is None:
                gate = (
                    reasons.get(ids)
                    or reasons.get((x.platform_id,))
                    or reasons.get((y.platform_id,))
                )
                row["geometry"] = "heuristic"
                if gate is not None:
                    row["reason"] = f"gate-{gate.value}"
                elif unmapped & set(ids):
                    row["reason"] = "unmapped"
                else:
                    row["reason"] = "no-path"
                rows.append(row)
                continue
            best = best_path(pair.paths, RUNNING)
            row |= {
                "geometry": str(best.geometry),
                "horizontal_m": _num(best.horizontal_m),
                "stairs_up_m": _num(best.stairs_up_rise_m, 2),
                "stairs_down_m": _num(best.stairs_down_rise_m, 2),
                "escalators": str(len(best.escalators)),
                "lifts": str(best.lifts),
                "flags": ";".join(flags(best)),
            }
            for profile in PROFILES:
                chosen = best_path(pair.paths, profile)
                seconds = walking_s(chosen, profile, a.on_platform_default_m)
                row[f"{profile.id}_s"] = _num(seconds)
            rows.append(row)
    return rows


def coverage_row(a: StationArtefact, code: str) -> dict[str, str]:
    n = len(a.platforms)
    best = [best_path(p.paths, RUNNING) for p in a.pairs]
    estimated = sum(1 for p in best if Mark.RISE_ESTIMATED in marks(p))
    gates = {g: 0 for g in Gate}
    for note in a.notes:
        parsed = parse_gate_note(note)
        if parsed is not None:
            gates[parsed[0]] += 1
    row = {
        "station": code,
        "name": a.name,
        "complex_id": a.complex_id,
        "coverage": str(a.coverage),
        "platforms": str(n),
        "mapped": str(n - len(a.unmapped_platforms)),
        "pairs": str(routed_pair_count([p.mode for p in a.platforms])),
        "routed": str(len(a.pairs)),
        "rise_estimated": str(estimated),
        "rise_estimated_share": f"{estimated / len(best):.2f}" if best else "",
        "direction_unknown": str(sum(1 for p in best if Mark.DIRECTION_UNKNOWN in marks(p))),
        "lift_only": str(sum(1 for p in best if p.lifts)),
        "level_crossing": str(sum(1 for p in best if SafetyFlag.LEVEL_CROSSING in p.safety_flags)),
        "tram_tracks": str(sum(1 for p in best if SafetyFlag.TRAM_TRACKS in p.safety_flags)),
    }
    for g, count in gates.items():
        row[f"gate_{g.value.replace('-', '_')}"] = str(count)
    row["stop_boards"] = str(sum(len(p.stop_boards) for p in a.platforms))
    row["platforms_with_boards"] = str(sum(1 for p in a.platforms if p.stop_boards))
    return row


def stop_board_rows(a: StationArtefact, code: str) -> list[dict[str, str]]:
    """Platforms in natural order, each platform's boards as the artefact lists them."""
    rows = []
    for p in sorted(a.platforms, key=_platform_order):
        for board in p.stop_boards:
            rows.append(
                {
                    "station": code,
                    "name": a.name,
                    "complex_id": a.complex_id,
                    "platform": label(p),
                    "position_m": _num(board.position_m),
                    "carriages": ";".join(str(c) for c in board.carriages),
                    "direction": board.direction,
                    "track_ref": board.track_ref or "",
                }
            )
    return rows


def _csv(columns: Iterable[str], rows: Iterable[Mapping[str, str]]) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(columns), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def render_tables(artefacts: Iterable[StationArtefact], codes: Mapping[str, str]) -> dict[str, str]:
    """File name -> CSV text. ``codes``: complex id -> IFF code; a complex without one is
    named by its complex id."""
    ordered = sorted(artefacts, key=_station_order)
    transfer: list[dict[str, str]] = []
    coverage: list[dict[str, str]] = []
    boards: list[dict[str, str]] = []
    for a in ordered:
        code = codes.get(a.complex_id) or a.complex_id
        transfer += transfer_rows(a, code)
        coverage.append(coverage_row(a, code))
        boards += stop_board_rows(a, code)
    return {
        TRANSFER_TIMES: _csv(TRANSFER_COLUMNS, transfer),
        COVERAGE: _csv(COVERAGE_COLUMNS, coverage),
        STOP_BOARDS: _csv(STOP_BOARD_COLUMNS, boards),
    }


def write_tables(
    out_dir: Path, artefacts: Iterable[StationArtefact], codes: Mapping[str, str]
) -> list[Path]:
    written = []
    for name, text in render_tables(artefacts, codes).items():
        path = out_dir / name
        path.write_text(text, encoding="utf-8")
        written.append(path)
    return written
