"""Networks built with the engine's test DSL, written to disk as real snapshots (Arrow tables
plus station artefact JSON), for tests of the code that reads them: the snapshot adapter and the
verification command line."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from sprinter_contracts.snapshot import SnapshotSource
from sprinter_data.snapshot.arrow_io import write_snapshot
from sprinter_engine.testing import BuiltNetwork, network
from sprinter_engine.types import TimetableSnapshot


def varied_network() -> BuiltNetwork:
    """Rail and metro platforms in one complex, platform variants ('3a', '3b', '1-2'), walks with
    stairs, an escalator and a lift, official change rules of every type (one for a trip pair),
    a trip past midnight and a trip on the second service date."""
    return (
        network("20261214")
        .station("a", "A", ["1", "3a", "3b"], standard_change_s=120)
        .station("hub", "Hub", ["5", "14", None], standard_change_s=240)
        .station("b", "B", ["1", "1-2", None])
        .walk("hub", "5", "14", horizontal_m=90, stairs_up_rise_m=4, stairs_down_rise_m=4)
        .walk(
            "hub",
            "14",
            None,
            horizontal_m=40,
            stairs_down_rise_m=8,
            escalators=[{"length_m": 20, "rise_m": 6, "direction": "up"}],
            lifts=1,
        )
        .rule("hub", "5", "14", 2, min_s=150, from_trip="IC 1", to_trip="IC 2")
        .rule("hub", "14", "5", 0)
        .rule("a", "3a", "3b", 1)
        .rule("b", "1", "1-2", 3)
        .trip("IC 1", [("a", "3a", "07:59"), ("hub", "5", "08:03", "08:04"), ("b", "1", "08:30")])
        .trip("IC 2", [("b", "1-2", "08:00"), ("hub", "14", "08:05", "08:06"), ("a", "1", "08:40")])
        .trip("M 3", [("hub", None, "08:10"), ("b", None, "08:25")])
        .trip("SPR 4", [("a", "1", "23:50"), ("hub", "5", "24:10", "24:11"), ("b", "1", "24:40")])
        .trip("IC 5", [("hub", "14", "07:00"), ("b", "1", "07:30")], service_date="20261215")
        .build()
    )


def write_network(net: BuiltNetwork, out_dir: Path, name: str) -> tuple[Path, Path]:
    """Write ``net`` as an Arrow snapshot (rows sorted as the contract requires) plus its station
    artefacts, replacing any station JSON already in ``out_dir/name/stations``. Returns
    (snapshot dir, stations dir)."""
    snap = net.snapshot
    columns = _sorted_columns(snap)
    snapshot_dir = out_dir / name / "snapshot"
    stations_dir = out_dir / name / "stations"
    write_snapshot(
        snapshot_dir,
        snapshot_id=f"test-{name}",
        created_at=0,
        service_dates=list(snap.service_dates),
        valid_from=snap.valid_from,
        valid_to=snap.valid_to,
        source=SnapshotSource(name="test", sha256=hashlib.sha256(name.encode()).hexdigest()),
        modes=snap.modes,
        attribution=["synthetic test network"],
        columns=columns,
    )
    stations_dir.mkdir(parents=True, exist_ok=True)
    for old in stations_dir.glob("*.json"):
        old.unlink()
    for complex_id, artefact in net.stations.items():
        safe = complex_id.replace(":", "_")
        (stations_dir / f"{safe}.json").write_text(
            json.dumps(artefact.model_dump(mode="json"), indent=1), encoding="utf-8"
        )
    return snapshot_dir, stations_dir


def _sorted_columns(snap: TimetableSnapshot) -> dict[str, dict[str, list[Any]]]:
    c_order = sorted(range(len(snap.complexes)), key=lambda i: snap.complexes[i].id)
    c_new = {old: new for new, old in enumerate(c_order)}
    p_order = sorted(range(len(snap.platforms)), key=lambda i: snap.platforms[i].id)
    p_new = {old: new for new, old in enumerate(p_order)}
    r_order = sorted(range(len(snap.routes)), key=lambda i: snap.routes[i].id)
    r_new = {old: new for new, old in enumerate(r_order)}
    t_order = sorted(range(len(snap.trips)), key=lambda i: snap.trips[i].id)
    t_new = {old: new for new, old in enumerate(t_order)}
    ev = snap.events
    events: list[tuple[int, int, int, int, int, int, int]] = []
    trips: dict[str, list[Any]] = {
        k: []
        for k in (
            "trip_id",
            "gtfs_trip_id",
            "route_idx",
            "service_date",
            "train_number",
            "realtime_trip_id",
            "headsign",
            "product",
            "first_event",
            "event_count",
        )
    }
    for new_t, old_t in enumerate(t_order):
        t = snap.trips[old_t]
        trips["trip_id"].append(t.id)
        trips["gtfs_trip_id"].append(t.gtfs_trip_id)
        trips["route_idx"].append(r_new[t.route_idx])
        trips["service_date"].append(t.service_date)
        trips["train_number"].append(t.train_number)
        trips["realtime_trip_id"].append(t.realtime_trip_id)
        trips["headsign"].append(t.headsign)
        trips["product"].append(t.product)
        trips["first_event"].append(len(events))
        trips["event_count"].append(t.event_count)
        for e in range(t.first_event, t.first_event + t.event_count):
            events.append(
                (
                    new_t,
                    int(ev.seq[e]),
                    p_new[int(ev.platform_idx[e])],
                    int(ev.arrival[e]),
                    int(ev.departure[e]),
                    int(ev.pickup[e]),
                    int(ev.drop_off[e]),
                    int(ev.timepoint[e]),
                )
            )
    rules = sorted(
        (
            p_new[r.from_platform_idx],
            p_new[r.to_platform_idx],
            -1 if r.from_trip_idx is None else t_new[r.from_trip_idx],
            -1 if r.to_trip_idx is None else t_new[r.to_trip_idx],
            r.transfer_type,
            -1 if r.min_transfer_time_s is None else r.min_transfer_time_s,
        )
        for r in snap.change_rules
    )
    other_names = sorted(
        (c_new[i], name) for i, c in enumerate(snap.complexes) for name in set(c.other_names)
    )
    return {
        "complexes": {
            "complex_id": [snap.complexes[i].id for i in c_order],
            "name": [snap.complexes[i].name for i in c_order],
            "lat": [snap.complexes[i].lat for i in c_order],
            "lon": [snap.complexes[i].lon for i in c_order],
            "iff_code": [snap.complexes[i].iff_code for i in c_order],
            "standard_change_s": [
                -1
                if snap.complexes[i].standard_change_s is None
                else snap.complexes[i].standard_change_s
                for i in c_order
            ],
        },
        "complex_names": {
            "complex_idx": [i for i, _ in other_names],
            "name": [n for _, n in other_names],
        },
        "platforms": {
            "platform_id": [snap.platforms[i].id for i in p_order],
            "complex_idx": [c_new[snap.platforms[i].complex_idx] for i in p_order],
            "code": [snap.platforms[i].code for i in p_order],
            "mode": [snap.platforms[i].mode for i in p_order],
            "lat": [snap.platforms[i].lat for i in p_order],
            "lon": [snap.platforms[i].lon for i in p_order],
        },
        "routes": {
            "route_id": [snap.routes[i].id for i in r_order],
            "agency_id": [snap.routes[i].agency_id for i in r_order],
            "short_name": [snap.routes[i].short_name for i in r_order],
            "long_name": [snap.routes[i].long_name for i in r_order],
            "mode": [snap.routes[i].mode for i in r_order],
        },
        "trips": trips,
        "stop_events": {
            name: [row[k] for row in events]
            for k, name in enumerate(
                (
                    "trip_idx",
                    "seq",
                    "platform_idx",
                    "arrival",
                    "departure",
                    "pickup",
                    "drop_off",
                    "timepoint",
                )
            )
        },
        "change_rules": {
            name: [row[k] for row in rules]
            for k, name in enumerate(
                (
                    "from_platform_idx",
                    "to_platform_idx",
                    "from_trip_idx",
                    "to_trip_idx",
                    "transfer_type",
                    "min_transfer_time_s",
                )
            )
        },
    }
