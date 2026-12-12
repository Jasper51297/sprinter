"""Random networks for the parity harness, written as real snapshots (Arrow + station JSON) so
both engines read exactly the same data."""

from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path
from typing import Any

from sprinter_contracts.snapshot import SnapshotSource
from sprinter_engine.testing import network
from sprinter_engine.testing.dsl import BuiltNetwork, NetworkBuilder, Stop
from sprinter_engine.types import TimetableSnapshot

from ..snapshot.arrow_io import write_snapshot

_CODES = ["1", "2", "3a", "3b", "4", "5", "1-2", "7"]
_DATES = ["20261214", "20261215"]


def _hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def random_network(seed: int) -> BuiltNetwork:
    """A random rail + metro network: lines with several trains, platform variants ('3a'/'3b'),
    walks with stairs, escalators and lifts, official rules of every type, trips after midnight
    and on the next service date."""
    rnd = random.Random(seed)  # noqa: S311 - test data, not security
    n = network(_DATES[0])
    stations: list[tuple[str, list[str | None]]] = []
    for s in range(rnd.randint(4, 7)):
        key = f"s{s}"
        codes: list[str | None] = rnd.sample(_CODES, rnd.randint(1, 4))
        if rnd.random() < 0.35:
            codes.append(None)  # a metro platform in the same complex
        standard = rnd.choice([None, None, 120, 240])
        n.station(key, f"Station {s}", codes, standard_change_s=standard)
        stations.append((key, codes))
        walked: set[tuple[str | None, str | None]] = set()
        for _ in range(rnd.randint(0, 5)):
            a, b = rnd.choice(codes), rnd.choice(codes)
            if (a, b) in walked:
                continue
            walked.add((a, b))
            features: dict[str, Any] = {
                "horizontal_m": rnd.choice([0, 15, 40, 90, 160, 320]),
                "stairs_up_rise_m": rnd.choice([0, 0, 4, 8]),
                "stairs_down_rise_m": rnd.choice([0, 0, 4, 8]),
                "geometry": rnd.choice(["osm", "osm+manual", "heuristic"]),
                "lifts": rnd.choice([0, 0, 0, 1]),
            }
            if rnd.random() < 0.3:
                features["escalators"] = [
                    {"length_m": rnd.choice([12, 20, 35]), "rise_m": 6, "direction": "up"}
                ]
            if rnd.random() < 0.15:
                features["safety_flags"] = ["level_crossing"]
            n.walk(key, a, b, **features)
    labels: list[str] = []
    for line in range(rnd.randint(4, 9)):
        route = rnd.sample(stations, rnd.randint(2, min(4, len(stations))))
        metro = rnd.random() < 0.25
        stops: list[tuple[str, str | None]] = []
        for key, codes in route:
            pool = [c for c in codes if (c is None) == metro] or codes
            stops.append((key, rnd.choice(pool)))
        product = "M" if metro else rnd.choice(["IC", "SPR"])
        start = rnd.randint(6 * 60, 23 * 60 + 40)
        headway = rnd.choice([5, 10, 15, 30])
        date = _DATES[1] if rnd.random() < 0.2 else _DATES[0]
        runs = [rnd.randint(4, 9) for _ in stops]
        for k in range(rnd.randint(1, 5)):
            t = start + k * headway + rnd.randint(0, 2)
            trip_stops: list[Stop] = []
            for i, (key, code) in enumerate(stops):
                if i > 0:
                    t += runs[i] + rnd.choice([0, 0, 1])
                dwell = rnd.choice([0, 1, 2])
                if i == 0 or i == len(stops) - 1:
                    trip_stops.append((key, code, _hhmm(t)))
                else:
                    trip_stops.append((key, code, _hhmm(t), _hhmm(t + dwell)))
                    t += dwell
            label = f"{product} {100 * (line + 1) + k}"
            n.trip(label, trip_stops, service_date=date)
            labels.append(label)
    _random_rules(n, rnd, stations, labels)
    return n.build()


def _random_rules(
    n: NetworkBuilder,
    rnd: random.Random,
    stations: list[tuple[str, list[str | None]]],
    labels: list[str],
) -> None:
    for _ in range(rnd.randint(0, 6)):
        key, codes = rnd.choice(stations)
        kind = rnd.choice([0, 1, 2, 3])
        n.rule(
            key,
            rnd.choice(codes),
            rnd.choice(codes),
            kind,  # type: ignore[arg-type]
            min_s=rnd.choice([60, 150, 400]) if kind == 2 else None,
            from_trip=rnd.choice(labels) if rnd.random() < 0.8 else None,
            to_trip=rnd.choice(labels) if rnd.random() < 0.6 else None,
        )


def write_network(net: BuiltNetwork, out_dir: Path, name: str) -> tuple[Path, Path]:
    """Write ``net`` as an Arrow snapshot (rows sorted as the contract requires) plus its station
    artefacts. Returns (snapshot dir, stations dir)."""
    snap = net.snapshot
    columns = _sorted_columns(snap)
    snapshot_dir = out_dir / name / "snapshot"
    stations_dir = out_dir / name / "stations"
    write_snapshot(
        snapshot_dir,
        snapshot_id=f"parity-{name}",
        created_at=0,
        service_dates=list(snap.service_dates),
        valid_from=snap.valid_from,
        valid_to=snap.valid_to,
        source=SnapshotSource(name="parity", sha256=hashlib.sha256(name.encode()).hexdigest()),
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
                ("trip_idx", "seq", "platform_idx", "arrival", "departure", "pickup", "drop_off")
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
