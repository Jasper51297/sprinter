"""List the trains calling at a station in a fixture: the quickest way to write a case.

Usage:
    uv run python -m sprinter_data.cases.lookup --fixture tt2027_20261214 --date 2026-12-14 \
        --station rtd --time 8:03 [--window 20] [--train 5015]
"""

from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

from sprinter_contracts.modes import load_mode_config
from sprinter_data.gtfs.timeutil import gtfs_time_to_epoch

from .index import FixtureIndex, ResolveError, StopEvent
from .resolve import REPO_ROOT, Resolver


def find_calls(
    index: FixtureIndex,
    station: str,
    day: date,
    fixture: str,
    time: str | None = None,
    window_min: int = 20,
    train: str | None = None,
) -> tuple[str, list[StopEvent]]:
    sd = index.check_date(day, fixture)
    complex_idx = index.station(station)
    calls = index.calls(complex_idx, sd)
    if train is not None:
        calls = [ev for ev in calls if ev.train_number == train]
    if time is not None:
        centre = gtfs_time_to_epoch(day, time)
        calls = [
            ev
            for ev in calls
            if abs(ev.arrival - centre) <= window_min * 60
            or abs(ev.departure - centre) <= window_min * 60
        ]
    calls.sort(key=lambda ev: (ev.arrival, ev.departure, ev.platform_code or ""))
    return index.complex_names[complex_idx], calls


def format_calls(station: str, calls: list[StopEvent]) -> str:
    lines = [f"{station}: {len(calls)} calls", "  arr    dep    plat  train   product      route"]
    for ev in calls:
        arr = ev.local(ev.arrival) if ev.can_alight else "  -  "
        dep = ev.local(ev.departure) if ev.can_board else "  -  "
        lines.append(
            f"  {arr}  {dep}  {(ev.platform_code or 'M'):<4}  {(ev.train_number or ''):<6}  "
            f"{(ev.product or ''):<11}  {ev.origin_name} -> {ev.destination_name}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="List trains at a station in a fixture.")
    parser.add_argument("--fixture", required=True)
    parser.add_argument("--date", required=True, type=date.fromisoformat, help="YYYY-MM-DD")
    parser.add_argument("--station", required=True, help="name or NS code")
    parser.add_argument("--time", default=None, help="HH:MM local (may exceed 24:00)")
    parser.add_argument("--window", type=int, default=20, help="minutes either side of --time")
    parser.add_argument("--train", default=None)
    parser.add_argument("--fixtures", type=Path, default=REPO_ROOT / "data/fixtures/timetables")
    parser.add_argument("--snapshots", type=Path, default=REPO_ROOT / "data/runtime/snapshots")
    args = parser.parse_args(argv)
    resolver = Resolver(
        args.fixtures, args.snapshots, load_mode_config(REPO_ROOT / "config/modes.yaml")
    )
    try:
        index = resolver.index(args.fixture)
        name, calls = find_calls(
            index, args.station, args.date, args.fixture, args.time, args.window, args.train
        )
    except ResolveError as exc:
        print(f"error: {exc}")
        return 1
    print(format_calls(name, calls))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
