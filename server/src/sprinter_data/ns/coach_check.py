"""``make coach-check``: how well the stop-board rule predicts where trains stop (decision D30).

For a few stations where NS publishes train positions, it takes the next departures (NS
departures), asks NS Virtual Train for each train's composition and platform items there, places
the train by NS's items (aligned to the station map) and by the stop-board rule, and compares the
two positions of the front. It prints, per station, how many trains had each kind of position
and how many NS alignments were refused (too few items agreeing, or an ambiguous fit), then the
median difference and the share within 10 m. With ``--detail`` it also prints each comparison:
the difference in metres, the train's coaches, its direction along the platform's axis and how
many NS items agreed with the map. It needs the NS key, today's trains in the timetable
snapshot, and station maps with access-point kinds and stop boards.

Prints numbers only: never the key, train numbers or answers. Writes nothing. At most
``--trains`` trains per station, with 1.5 s between calls. ``--stations``, ``--trains`` and
``--snapshot`` default to the environment's ``COACH_STATIONS``, ``COACH_TRAINS`` and
``COACH_SNAPSHOT`` (``make coach-check`` passes ``STATIONS``, ``TRAINS`` and ``SNAPSHOT`` that
way, without the shell reading them).

**Today's trains.** NS answers with a train's length only for today's trains, so the snapshot
must hold today's service date. Without ``--snapshot`` the tool takes the snapshot the worker
put in service, ``runtime/snapshots/current.json`` in the data directory
(``SPRINTER_DATA_DIR``), as the API does; failing that, the first snapshot under
``runtime/snapshots`` whose manifest lists today. The worker builds a snapshot of the coming
days every night. On the server, copy its current snapshot directory out of the data volume
(the directory ``/data/runtime/snapshots/current.json`` names) and pass that copy with
``--snapshot`` (``make coach-check SNAPSHOT=/path/to/copy``). A fixture snapshot holds only its
own dates.

Usage: SPRINTER_ENV_FILE=/path/to/.env uv run python -m sprinter_data.ns.coach_check
       [--stations ut,ehv,shl] [--trains 4] [--snapshot DIR] [--detail]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from sprinter_contracts.station import StationArtefact, StationPlatform
from sprinter_data.settings import SettingsError, load_settings
from sprinter_data.verify.load import load_snapshot, load_station_artefacts
from sprinter_engine.transfer.geometry import base_number
from sprinter_engine.transfer.vehicle import fit_published, stop_board_front, travel_direction
from sprinter_engine.types import TimetableSnapshot

from .client import STATION_CODE, TRAIN_NUMBER, NsApiError, NsClient
from .virtual_train import parse_virtual_train

AMS = ZoneInfo("Europe/Amsterdam")
STATIONS = ("ut", "ehv", "shl")
"""Stations where NS published positions when sampled on 2026-12-15."""
WITHIN_M = 10.0


@dataclass(frozen=True, slots=True)
class Comparison:
    difference_m: float
    coaches: int
    direction: int
    agreeing: int


@dataclass
class Tally:
    trains: int = 0
    composition: int = 0
    ns_items: int = 0
    """Answers with a drawing direction and platform items (an alignment was tried)."""
    ns_position: int = 0
    rejected_few: int = 0
    rejected_ambiguous: int = 0
    board_position: int = 0
    comparisons: list[Comparison] = field(default_factory=list)

    @property
    def differences(self) -> list[float]:
        return [c.difference_m for c in self.comparisons]


SNAPSHOT_DIR = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
"""A snapshot directory name in ``current.json`` (``fullmatch``)."""


def current_snapshot(snapshots: Path) -> Path | None:
    """The snapshot the worker put in service: the directory ``current.json`` names, when it is
    a plain name with a manifest."""
    try:
        pointer = json.loads((snapshots / "current.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    name = pointer.get("dir") if isinstance(pointer, dict) else None
    if not isinstance(name, str) or not SNAPSHOT_DIR.fullmatch(name):
        return None
    folder = snapshots / name
    return folder if (folder / "manifest.json").is_file() else None


def snapshot_for(snapshots: Path, today: str) -> Path | None:
    """A snapshot directory under ``snapshots`` whose manifest lists ``today``."""
    for manifest in sorted(snapshots.glob("*/manifest.json")):
        try:
            dates = json.loads(manifest.read_text(encoding="utf-8")).get("service_dates", [])
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(dates, list) and today in dates:
            return manifest.parent
    return None


def departures_of(body: Any) -> list[tuple[str, str | None]]:
    """(train number, track) of each departure in an ``/api/v2/departures`` answer."""
    payload = body.get("payload", {}) if isinstance(body, dict) else {}
    out: list[tuple[str, str | None]] = []
    for dep in payload.get("departures", []) if isinstance(payload, dict) else []:
        if not isinstance(dep, dict):
            continue
        product = dep.get("product")
        number = product.get("number") if isinstance(product, dict) else None
        track = dep.get("actualTrack") or dep.get("plannedTrack")
        if isinstance(number, str) and TRAIN_NUMBER.fullmatch(number):
            out.append((number, track if isinstance(track, str) else None))
    return out


def _platform(
    snapshot: TimetableSnapshot,
    stations: dict[str, StationArtefact],
    complex_idx: int,
    track: str | None,
) -> tuple[int, StationPlatform] | None:
    artefact = stations.get(snapshot.complexes[complex_idx].id)
    if artefact is None or track is None:
        return None
    for i, p in enumerate(snapshot.platforms):
        if p.complex_idx == complex_idx and p.code is not None and p.code.lower() == track.lower():
            mapped = next((m for m in artefact.platforms if m.platform_id == p.id), None)
            if mapped is not None:
                return i, mapped
    for i, p in enumerate(snapshot.platforms):
        if p.complex_idx == complex_idx and base_number(p.code) == base_number(track):
            mapped = next((m for m in artefact.platforms if m.platform_id == p.id), None)
            if mapped is not None:
                return i, mapped
    return None


def _event(snapshot: TimetableSnapshot, number: str, today: str, complex_idx: int) -> int | None:
    events = snapshot.events
    for trip in snapshot.trips:
        if trip.train_number != number or trip.service_date != today:
            continue
        for e in range(trip.first_event, trip.first_event + trip.event_count - 1):
            if snapshot.platforms[int(events.platform_idx[e])].complex_idx == complex_idx:
                return e
    return None


async def check_station(
    client: NsClient,
    snapshot: TimetableSnapshot,
    stations: dict[str, StationArtefact],
    code: str,
    trains: int,
    today: str,
) -> Tally:
    tally = Tally()
    complex_idx = next(
        (i for i, c in enumerate(snapshot.complexes) if (c.iff_code or "").lower() == code), None
    )
    if complex_idx is None:
        return tally
    deps = await client.departures(code.upper())
    for number, track in departures_of(deps.json)[:trains]:
        tally.trains += 1
        try:
            response = await client.virtual_train(number, code)
        except NsApiError:
            continue
        vt = parse_virtual_train(response.json)
        if vt is None:
            continue
        tally.composition += 1
        event = _event(snapshot, number, today, complex_idx)
        found = _platform(snapshot, stations, complex_idx, vt.track or track)
        if event is None or found is None:
            continue
        _, platform = found
        direction = travel_direction(snapshot, event, platform)
        if direction is None:
            continue
        coaches = sum(u.coaches for u in vt.composition.units)
        fit = fit_published(vt.items, vt.composition, direction, platform.access_points)
        if vt.items and vt.composition.rijrichting is not None:
            tally.ns_items += 1
            if fit.front_m is None and fit.ambiguous:
                tally.rejected_ambiguous += 1
            elif fit.front_m is None:
                tally.rejected_few += 1
        board_front = stop_board_front(platform, direction, coaches)
        tally.ns_position += fit.front_m is not None
        tally.board_position += board_front is not None
        if fit.front_m is not None and board_front is not None:
            tally.comparisons.append(
                Comparison(abs(fit.front_m - board_front), coaches, direction, fit.agreeing)
            )
    return tally


def report(tallies: dict[str, Tally], detail: bool = False) -> list[str]:
    lines = [
        "station  trains  composition  NS items  NS position  refused (few/ambiguous)  "
        "stop-board position  compared"
    ]
    differences: list[float] = []
    for code, t in tallies.items():
        lines.append(
            f"{code:<8} {t.trains:>6}  {t.composition:>11}  {t.ns_items:>8}  {t.ns_position:>11}  "
            f"{t.rejected_few:>10} / {t.rejected_ambiguous:<9}  {t.board_position:>19}  "
            f"{len(t.comparisons):>8}"
        )
        differences += t.differences
    if detail:
        lines.append("station  difference (m)  coaches  direction  NS items agreeing")
        for code, t in tallies.items():
            for c in sorted(t.comparisons, key=lambda c: c.difference_m):
                lines.append(
                    f"{code:<8} {c.difference_m:>14.1f}  {c.coaches:>7}  {c.direction:>+9}  "
                    f"{c.agreeing:>17}"
                )
    if differences:
        within = sum(1 for d in differences if d <= WITHIN_M) / len(differences)
        lines.append(
            f"front of the train, NS vs stop boards: median {median(differences):.1f} m, "
            f"{within:.0%} within {WITHIN_M:.0f} m (n = {len(differences)})"
        )
    else:
        lines.append("no train had both positions: nothing to compare")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--stations", default=os.environ.get("COACH_STATIONS") or None)
    parser.add_argument("--trains", default=os.environ.get("COACH_TRAINS") or None)
    parser.add_argument("--snapshot", type=Path, default=os.environ.get("COACH_SNAPSHOT") or None)
    parser.add_argument("--detail", action="store_true")
    args = parser.parse_args(argv)
    stations_arg = args.stations or ",".join(STATIONS)
    codes = [c.strip().lower() for c in stations_arg.split(",") if c.strip()]
    trains_arg = str(args.trains or 4)
    trains = int(trains_arg) if trains_arg.isascii() and trains_arg.isdigit() else 0
    if not codes or not all(STATION_CODE.fullmatch(c) for c in codes) or not 1 <= trains <= 20:
        print("error: stations are NS codes (ut,ehv) and trains is 1-20", file=sys.stderr)
        return 2
    try:
        settings = load_settings()
        key = settings.require_ns_key()
    except SettingsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    today = datetime.now(UTC).astimezone(AMS).strftime("%Y%m%d")
    snapshots = settings.paths.snapshots
    folder = args.snapshot or current_snapshot(snapshots) or snapshot_for(snapshots, today)
    if folder is None:
        print("error: no snapshot with today's trains (make cases, or --snapshot)", file=sys.stderr)
        return 2
    snapshot = load_snapshot(folder)
    if today not in snapshot.service_dates:
        print("error: the snapshot has no trains for today", file=sys.stderr)
        return 2
    stations = load_station_artefacts(settings.paths.stations)

    async def run() -> dict[str, Tally]:
        out: dict[str, Tally] = {}
        async with NsClient(key, min_interval_s=1.5) as client:
            for code in codes:
                out[code] = await check_station(client, snapshot, stations, code, trains, today)
        return out

    try:
        tallies = asyncio.run(run())
    except NsApiError as exc:
        print(f"error: NS answered HTTP {exc.status}", file=sys.stderr)
        return 1
    except httpx.HTTPError as exc:
        print(f"error: {type(exc).__name__} talking to the NS API", file=sys.stderr)
        return 1
    print("\n".join(report(tallies, args.detail)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
