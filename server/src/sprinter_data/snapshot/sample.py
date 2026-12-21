"""The contract sample snapshot: a tiny synthetic network in the snapshot format.

A test regenerates the committed copy byte for byte, and the reader, realtime, worker, NS and
API tests load it. It covers the cases that break readers: a null platform code (metro), a trip
running past midnight (GTFS time > 24:00), ``-1`` sentinels, and a trip-specific "not allowed"
change rule.

The generator also writes ``expected.json``: values computed directly from the source rows
(never read back from Arrow), which the tests compare against what the reader returns.

Usage: uv run python -m sprinter_data.snapshot.sample [--out DIR]
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path
from typing import Any

from sprinter_contracts.modes import load_mode_config
from sprinter_contracts.snapshot import SnapshotSource
from sprinter_data.gtfs.timeutil import gtfs_time_to_epoch, service_day_origin
from sprinter_data.snapshot.arrow_io import write_snapshot

REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_OUT = REPO_ROOT / "data" / "fixtures" / "snapshots" / "contract-sample"
SERVICE_DATE = date(2026, 12, 11)
SD = "20261211"

# Platforms in sorted order; their position is their platform_idx.
PLATFORMS = [
    # platform_id, complex_idx, code, mode, lat, lon
    ("asd-4", 0, "4", "rail", 52.3789, 4.9005),
    ("asd-m", 0, None, "metro", 52.3780, 4.9010),
    ("asdz-m", 1, None, "metro", 52.3390, 4.8730),
    ("ut-11a", 2, "11a", "rail", 52.0890, 5.1095),
    ("ut-5a", 2, "5a", "rail", 52.0896, 5.1102),
]
P = {pid: i for i, (pid, *_rest) in enumerate(PLATFORMS)}

# trip_id, gtfs_trip_id, route_idx, train, realtime_id, headsign, product, stops
TRIPS: list[tuple[str, str, int, str | None, str | None, str | None, str | None, list[Any]]] = [
    (
        f"T_IC3567@{SD}", "T_IC3567", 0, "3567", "IFF:IC:3567", "Amsterdam Centraal", "Intercity",
        [("ut-5a", "23:50:00", "23:52:00"), ("asd-4", "24:17:00", "24:17:00")],
    ),
    (
        f"T_IC3570@{SD}", "T_IC3570", 0, "3570", "IFF:IC:3570", "Amsterdam Centraal", "Intercity",
        [("ut-11a", "14:34:00", "14:34:00"), ("asd-4", "15:00:00", "15:00:00")],
    ),
    (
        f"T_M52@{SD}", "T_M52", 1, None, "GVB:52:1", "Station Zuid", None,
        [("asd-m", "24:25:00", "24:25:00"), ("asdz-m", "24:37:00", "24:37:00")],
    ),
]  # fmt: skip


def build_columns() -> dict[str, dict[str, list[Any]]]:
    complexes: dict[str, list[Any]] = {
        "complex_id": ["stoparea:asd", "stoparea:asdz", "stoparea:ut"],
        "name": ["Amsterdam Centraal", "Amsterdam Zuid", "Utrecht Centraal"],
        "lat": [52.3791, 52.3390, 52.0894],
        "lon": [4.9003, 4.8730, 5.1100],
        "iff_code": ["asd", "asdz", "ut"],
        "standard_change_s": [300, -1, 240],
    }
    platforms: dict[str, list[Any]] = {
        "platform_id": [p[0] for p in PLATFORMS],
        "complex_idx": [p[1] for p in PLATFORMS],
        "code": [p[2] for p in PLATFORMS],
        "mode": [p[3] for p in PLATFORMS],
        "lat": [p[4] for p in PLATFORMS],
        "lon": [p[5] for p in PLATFORMS],
    }
    routes: dict[str, list[Any]] = {
        "route_id": ["R_IC", "R_M52"],
        "agency_id": ["NS", "GVB"],
        "short_name": ["IC", "52"],
        "long_name": ["Intercity", None],
        "mode": ["rail", "metro"],
    }
    trips: dict[str, list[Any]] = {k: [] for k in (
        "trip_id", "gtfs_trip_id", "route_idx", "service_date", "train_number",
        "realtime_trip_id", "headsign", "product", "first_event", "event_count",
    )}  # fmt: skip
    events: dict[str, list[Any]] = {k: [] for k in (
        "trip_idx", "seq", "platform_idx", "arrival", "departure", "pickup", "drop_off",
        "timepoint",
    )}  # fmt: skip
    for t_idx, (tid, gtid, r_idx, train, rt, head, product, stops) in enumerate(TRIPS):
        trips["trip_id"].append(tid)
        trips["gtfs_trip_id"].append(gtid)
        trips["route_idx"].append(r_idx)
        trips["service_date"].append(SD)
        trips["train_number"].append(train)
        trips["realtime_trip_id"].append(rt)
        trips["headsign"].append(head)
        trips["product"].append(product)
        trips["first_event"].append(len(events["trip_idx"]))
        trips["event_count"].append(len(stops))
        for seq, (pid, arr, dep) in enumerate(stops, start=1):
            events["trip_idx"].append(t_idx)
            events["seq"].append(seq)
            events["platform_idx"].append(P[pid])
            events["arrival"].append(gtfs_time_to_epoch(SERVICE_DATE, arr))
            events["departure"].append(gtfs_time_to_epoch(SERVICE_DATE, dep))
            events["pickup"].append(1 if seq == len(stops) else 0)
            events["drop_off"].append(1 if seq == 1 else 0)
            events["timepoint"].append(1)
    change_rules: dict[str, list[Any]] = {
        # asd-4 -> asd-m: train 3567 to metro 52 explicitly not allowed; then a generic
        # ut-5a -> ut-11a rule with a minimum time.
        "from_platform_idx": [P["asd-4"], P["ut-5a"]],
        "to_platform_idx": [P["asd-m"], P["ut-11a"]],
        "from_trip_idx": [0, -1],
        "to_trip_idx": [2, -1],
        "transfer_type": [3, 2],
        "min_transfer_time_s": [-1, 180],
    }
    complex_names: dict[str, list[Any]] = {
        # GVB's metro stop area at Amsterdam Centraal is called "Centraal Station".
        "complex_idx": [0],
        "name": ["Centraal Station"],
    }
    return {
        "complexes": complexes,
        "complex_names": complex_names,
        "platforms": platforms,
        "routes": routes,
        "trips": trips,
        "stop_events": events,
        "change_rules": change_rules,
    }


def expected_values(columns: dict[str, dict[str, list[Any]]]) -> dict[str, Any]:
    """Facts a reader must reproduce, computed from the source rows."""
    return {
        "row_counts": {name: len(next(iter(cols.values()))) for name, cols in columns.items()},
        "platform_codes": columns["platforms"]["code"],
        "standard_change_s": columns["complexes"]["standard_change_s"],
        "other_names": {
            columns["complexes"]["complex_id"][i]: [
                n
                for j, n in enumerate(columns["complex_names"]["name"])
                if columns["complex_names"]["complex_idx"][j] == i
            ]
            for i in range(len(columns["complexes"]["complex_id"]))
        },
        "train_numbers": columns["trips"]["train_number"],
        "event_arrivals": columns["stop_events"]["arrival"],
        "event_departures": columns["stop_events"]["departure"],
        "change_rule_from_trip": columns["change_rules"]["from_trip_idx"],
        "ic3567_arrival_asd_local": "2026-12-12T00:17:00+01:00",
    }


def write_sample(out_dir: Path) -> None:
    columns = build_columns()
    arrivals = columns["stop_events"]["arrival"]
    departures = columns["stop_events"]["departure"]
    write_snapshot(
        out_dir,
        snapshot_id="contract-sample-v1",
        created_at=gtfs_time_to_epoch(SERVICE_DATE, "12:00:00"),
        service_dates=[SD],
        valid_from=min(service_day_origin(SERVICE_DATE), *arrivals),
        valid_to=max(departures),
        source=SnapshotSource(name="contract-sample (synthetic)", sha256="0" * 64),
        modes=load_mode_config(REPO_ROOT / "config" / "modes.yaml"),
        attribution=["Synthetic test data, no real timetable."],
        columns=columns,
    )
    (out_dir / "expected.json").write_text(
        json.dumps(expected_values(columns), indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write the contract sample snapshot.")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    write_sample(args.out)
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
