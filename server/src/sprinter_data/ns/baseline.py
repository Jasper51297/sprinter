"""``make verify-record``: record NS planner answers for definition-of-done #3.

Draws seeded-random station pairs from the rail complexes (with an NS code) of a fixture, each
with a seeded departure time between 06:00 and 21:00 local on one of the fixture's service
dates. Calls NS trips v3 once per pair (train-only, paced, 429-aware), normalises each answer to
the ``BaselineRecording`` contract and writes it to
``data/baseline-recordings/<from>-<to>-<YYYYMMDDHHMM>.json``.

Only Dutch stations NS knows are drawn (one ``/api/v2/stations`` call), because the fixture also
contains foreign stations served by international trains. The NS API cannot plan in the past, so
only service dates from today on are drawn, and a fixture whose dates have all passed is
refused.

Usage:
    SPRINTER_ENV_FILE=/path/to/.env uv run python -m sprinter_data.ns.baseline \\
        [--fixture tt2027_20261214] [--count 50] [--seed 20261214]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from datetime import time as dtime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from sprinter_contracts.baseline import BaselineItinerary, BaselineRecording
from sprinter_contracts.modes import load_mode_config
from sprinter_data.settings import REPO_ROOT, SettingsError, load_settings
from sprinter_data.snapshot.arrow_io import SnapshotTables, read_snapshot
from sprinter_data.snapshot.build import ensure_snapshot

from .client import NsApiError, NsClient, ns_epoch

AMS = ZoneInfo("Europe/Amsterdam")
FIRST_MINUTE = 6 * 60  # 06:00
LAST_MINUTE = 21 * 60  # 21:00 (inclusive)
# Trip statuses for which NS itself says the plan does not work.
UNUSABLE_STATUSES = frozenset({"CANCELLED", "CHANGE_NOT_POSSIBLE", "NOT_POSSIBLE"})


@dataclass(frozen=True)
class Query:
    from_station: str  # lowercase IFF code, as in the fixture
    to_station: str
    departure: datetime  # timezone-aware, Europe/Amsterdam

    @property
    def file_name(self) -> str:
        return f"{self.from_station}-{self.to_station}-{self.departure:%Y%m%d%H%M}.json"


def rail_station_codes(tables: SnapshotTables) -> list[str]:
    """Lowercase NS codes of complexes that have at least one rail platform, sorted."""
    complexes = tables["complexes"].to_pylist()
    platforms = tables["platforms"].to_pylist()
    rail = {p["complex_idx"] for p in platforms if p["mode"] == "rail"}
    codes = {
        str(c["iff_code"]).lower() for i, c in enumerate(complexes) if i in rail and c["iff_code"]
    }
    return sorted(codes)


def dutch_ns_codes(stations_body: Any) -> set[str]:
    """Lowercase codes of Dutch stations from an ``/api/v2/stations`` answer."""
    payload = stations_body.get("payload", []) if isinstance(stations_body, dict) else []
    return {
        str(s["code"]).lower()
        for s in payload
        if isinstance(s, dict) and s.get("land") == "NL" and s.get("code")
    }


def draw_queries(
    stations: Sequence[str], service_dates: Sequence[date], seed: int
) -> Iterator[Query]:
    """An endless, deterministic stream of distinct (pair, time) queries."""
    if len(stations) < 2 or not service_dates:
        raise ValueError("need at least two stations and one service date")
    rng = random.Random(seed)  # noqa: S311 - sampling, not security
    seen: set[tuple[str, str]] = set()
    while True:
        a, b = rng.sample(list(stations), 2)
        day = service_dates[rng.randrange(len(service_dates))]
        minute = rng.randint(FIRST_MINUTE, LAST_MINUTE)
        if (a, b) in seen:
            continue
        seen.add((a, b))
        departure = datetime.combine(day, dtime(minute // 60, minute % 60), tzinfo=AMS)
        yield Query(a, b, departure)


def normalise_trips(body: Any) -> list[BaselineItinerary]:
    """Planned train-only itineraries from a trips v3 answer, sorted by departure.

    Skipped: trips NS marks as not possible, trips with a cancelled leg, and trips with any
    public-transport leg that is not a train (e.g. a replacement bus). Walking legs are ignored.
    """
    trips = body.get("trips", []) if isinstance(body, dict) else []
    out: dict[tuple[int, int, tuple[str, ...]], BaselineItinerary] = {}
    for trip in trips:
        if not isinstance(trip, dict) or trip.get("status") in UNUSABLE_STATUSES:
            continue
        legs = [leg for leg in trip.get("legs", []) if isinstance(leg, dict)]
        transit = [leg for leg in legs if leg.get("travelType") == "PUBLIC_TRANSIT"]
        if not transit or any(leg.get("cancelled") for leg in legs):
            continue
        products = [leg.get("product") or {} for leg in transit]
        if any(p.get("type") != "TRAIN" or not p.get("number") for p in products):
            continue
        try:
            departure = ns_epoch(transit[0]["origin"]["plannedDateTime"])
            arrival = ns_epoch(transit[-1]["destination"]["plannedDateTime"])
        except (KeyError, TypeError, ValueError):
            continue
        numbers = [str(p["number"]) for p in products]
        transfers = trip.get("transfers")
        itinerary = BaselineItinerary(
            departure=departure,
            arrival=arrival,
            train_numbers=numbers,
            transfers=transfers if isinstance(transfers, int) else len(numbers) - 1,
        )
        out.setdefault((departure, arrival, tuple(numbers)), itinerary)
    return [out[k] for k in sorted(out)]


def make_recording(query: Query, body: Any, *, fixture: str, recorded_at: int) -> BaselineRecording:
    return BaselineRecording(
        recorded_at=recorded_at,
        fixture=fixture,
        from_station=query.from_station,
        to_station=query.to_station,
        query_time=int(query.departure.timestamp()),
        itineraries=normalise_trips(body),
    )


def write_recording(out_dir: Path, query: Query, recording: BaselineRecording) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / query.file_name
    path.write_text(
        json.dumps(recording.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return path


@dataclass
class RecordResult:
    written: int = 0
    already_present: int = 0
    empty: int = 0
    errors: int = 0


async def record(
    client: NsClient,
    queries: Iterator[Query],
    *,
    fixture: str,
    out_dir: Path,
    count: int,
    max_attempts: int,
    now: Any = time.time,
) -> RecordResult:
    """Record until ``count`` recordings exist (new or already on disk) or attempts run out."""
    result = RecordResult()
    attempts = 0
    consecutive_errors = 0
    while result.written + result.already_present < count and attempts < max_attempts:
        query = next(queries)
        attempts += 1
        if (out_dir / query.file_name).exists():
            result.already_present += 1
            continue
        label = f"{query.from_station}->{query.to_station} {query.departure:%Y-%m-%d %H:%M}"
        try:
            response = await client.trips(
                query.from_station.upper(), query.to_station.upper(), query.departure
            )
        except NsApiError as exc:
            result.errors += 1
            consecutive_errors += 1
            print(f"  skip {label}: HTTP {exc.status}", file=sys.stderr)
            if exc.status in (401, 403) or consecutive_errors >= 5:
                raise
            continue
        consecutive_errors = 0
        recording = make_recording(query, response.json, fixture=fixture, recorded_at=int(now()))
        if not recording.itineraries:
            result.empty += 1
            print(f"  skip {label}: no train-only itinerary", file=sys.stderr)
            continue
        write_recording(out_dir, query, recording)
        result.written += 1
        done = result.written + result.already_present
        print(f"[{done}/{count}] {label}: {len(recording.itineraries)} itineraries")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Record NS trips v3 answers as baselines.")
    parser.add_argument("--fixture", default="tt2027_20261214")
    parser.add_argument("--count", type=int, default=50)
    parser.add_argument("--seed", type=int, default=20261214)
    parser.add_argument("--interval", type=float, default=1.5, help="seconds between NS calls")
    parser.add_argument("--fixtures", type=Path, default=REPO_ROOT / "data/fixtures/timetables")
    parser.add_argument("--snapshots", type=Path, default=REPO_ROOT / "data/runtime/snapshots")
    parser.add_argument("--modes", type=Path, default=REPO_ROOT / "config/modes.yaml")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "data/baseline-recordings")
    args = parser.parse_args(argv)

    try:
        key = load_settings().require_ns_key()
    except SettingsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    snapshot_dir = args.snapshots / args.fixture
    ensure_snapshot(
        args.fixtures / args.fixture / "gtfs.zip", snapshot_dir, load_mode_config(args.modes)
    )
    manifest, tables = read_snapshot(snapshot_dir)
    dates = [
        datetime.strptime(d, "%Y%m%d").replace(tzinfo=UTC).date() for d in manifest.service_dates
    ]
    today = datetime.now(AMS).date()
    if max(dates) < today:
        print(f"error: {args.fixture} lies in the past; NS cannot plan it", file=sys.stderr)
        return 2
    dates = [d for d in dates if d >= today]

    async def _go() -> RecordResult:
        async with NsClient(key, min_interval_s=args.interval) as client:
            stations = await client.get("/api/v2/stations", {})
            dutch = dutch_ns_codes(stations.json)
            candidates = [c for c in rail_station_codes(tables) if c in dutch]
            print(f"{len(candidates)} Dutch rail stations in {args.fixture}; seed {args.seed}")
            return await record(
                client,
                draw_queries(candidates, dates, args.seed),
                fixture=args.fixture,
                out_dir=args.out,
                count=args.count,
                max_attempts=args.count * 3,
            )

    try:
        result = asyncio.run(_go())
    except NsApiError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except httpx.HTTPError as exc:
        print(f"error: {type(exc).__name__} talking to the NS API", file=sys.stderr)
        return 1
    print(
        f"recordings: {result.written} new, {result.already_present} already present, "
        f"{result.empty} without a train-only itinerary, {result.errors} errors"
    )
    return 0 if result.written + result.already_present >= args.count else 1


if __name__ == "__main__":
    raise SystemExit(main())
