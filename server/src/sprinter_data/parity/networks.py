"""Random networks for the parity harness, written as real snapshots (Arrow + station JSON) so
both engines read exactly the same data."""

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from sprinter_contracts.snapshot import SnapshotSource
from sprinter_engine.testing import network
from sprinter_engine.testing.dsl import BuiltNetwork, NetworkBuilder, Stop
from sprinter_engine.types import TimetableSnapshot

from ..snapshot.arrow_io import write_snapshot

_CODES = ["1", "2", "3a", "3b", "4", "5", "1-2", "7"]
DATES = ("20261214", "20261215")
# Saturday and Sunday of the switch to winter time (25 October 2026) and to summer time
# (28 March 2027). On these dates, 70 % of the trips not anchored on another start between 22:00
# and 03:00 (GTFS time of the Saturday).
DST_DATES = (("20261024", "20261025"), ("20270327", "20270328"))


def _hms(seconds: int) -> str:
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


@dataclass(frozen=True)
class QueryHint:
    """A search to include in a corpus: origin and destination complex ids and a departure time
    (epoch seconds). ``random_network`` derives them from chains of anchored trips; the parity
    command line also makes them from the benchmark's station pairs."""

    from_: str
    to: str
    depart_after: int


def random_network(
    seed: int, dates: tuple[str, str] = DATES
) -> tuple[BuiltNetwork, list[QueryHint]]:
    """A random rail + metro network of trips anchored on each other's arrivals (so tight
    connections are common), with platform variants ('3a'/'3b'), walks with stairs, escalators
    and lifts, official rules of every type, trips after midnight and on the next service date,
    trips repeated every 10-30 minutes, and platforms of some stations spread out (so heuristic
    walks vary in length). Returns the network and, for every trip and each trip it is anchored
    on directly or indirectly, a query from the earlier trip's first stop to the later trip's
    last stop (when they differ), departing around the time the earlier trip leaves."""
    rnd = random.Random(seed)  # noqa: S311 - test data, not security
    around_midnight = dates != DATES
    n = network(dates[0])
    stations: list[tuple[str, list[str | None]]] = []
    for st in range(rnd.randint(4, 8)):
        key = f"s{st}"
        codes: list[str | None] = rnd.sample(_CODES, rnd.randint(1, 4))
        if rnd.random() < 0.35:
            codes.append(None)  # a metro platform in the same complex
        n.station(key, f"Station {st}", codes, standard_change_s=rnd.choice([None, None, 120, 240]))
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

    built: list[tuple[str, list[tuple[int, int, int]], set[int]]] = []  # label, calls, ancestors
    repeats: list[int] = []  # per built trip: how many copies its series has after it
    period = rnd.choice([600, 900, 1200, 1800])
    for t in range(rnd.randint(12, 30)):
        metro = rnd.random() < 0.2
        ancestors: set[int] = set()
        copies = rnd.randint(1, 3) if rnd.random() < 0.3 else 0
        if built and rnd.random() < 0.8:
            anchor = rnd.randrange(len(built))
            calls = built[anchor][1][1:]
            here, arrival, _ = rnd.choice(calls)
            time = max(0, arrival + rnd.choice([-60, 0, 20, 45, 90, 110, 130, 150, 170, 240, 600]))
            ancestors = {*built[anchor][2], anchor}
            if repeats[anchor] and rnd.random() < 0.8:
                copies = repeats[anchor]  # the connection repeats with its inbound train
        else:
            here = rnd.randrange(len(stations))
            time = (
                rnd.randint(22 * 3600, 27 * 3600)
                if around_midnight and rnd.random() < 0.7
                else rnd.randint(6 * 3600, 24 * 3600 + 1800)
            )
        calls_: list[tuple[int, int, int]] = []
        visited = {here}
        for i in range(rnd.randint(2, 5)):
            if i > 0:
                time += rnd.randint(180, 900)
                options = [x for x in range(len(stations)) if x not in visited]
                if not options:
                    break
                here = rnd.choice(options)
                visited.add(here)
            dwell = rnd.choice([0, 30, 60, 120])
            calls_.append((here, time, time + dwell))
            time += dwell
        if len(calls_) < 2:
            continue
        prefix = "M" if metro else rnd.choice(["IC", "SPR"])
        next_date = calls_[0][1] >= 86400 and rnd.random() < 0.5
        shift = 86400 if next_date else 0
        platform_codes = []
        for st, _, _ in calls_:
            codes = stations[st][1]
            platform_codes.append(rnd.choice([c for c in codes if (c is None) == metro] or codes))
        for k in range(copies + 1):
            offset = k * period
            label = f"{prefix} {t + 1}" if k == 0 else f"{prefix} {(t + 1) * 100 + k}"
            stops: list[Stop] = []
            for i, (st, arrive, depart) in enumerate(calls_):
                key = stations[st][0]
                a, d = _hms(arrive + offset - shift), _hms(depart + offset - shift)
                if i == 0 or i == len(calls_) - 1:
                    stops.append((key, platform_codes[i], a))
                else:
                    stops.append((key, platform_codes[i], a, d))
            n.trip(label, stops, service_date=dates[1] if next_date else dates[0])
            shifted = [(st, arrive + offset, depart + offset) for st, arrive, depart in calls_]
            built.append((label, shifted, ancestors))
            repeats.append(copies - k)
    _random_rules(n, rnd, stations, [b[0] for b in built])
    net = _spread_platforms(n.build(), random.Random(seed + 7919))  # noqa: S311 - test data
    origin_day = net.time("00:00")
    hints: list[QueryHint] = []
    for _, calls_, ancestors in built:
        for anc in sorted(ancestors):
            # A trip's first stop has one time, the arrival of its first call: it leaves then.
            station, leaves, _ = built[anc][1][0]
            if station != calls_[-1][0]:
                hints.append(
                    QueryHint(
                        from_=f"stoparea:{stations[station][0]}",
                        to=f"stoparea:{stations[calls_[-1][0]][0]}",
                        depart_after=origin_day + leaves - rnd.choice([0, 60, 600, 1800]),
                    )
                )
    return net, hints


def _spread_platforms(net: BuiltNetwork, rnd: random.Random) -> BuiltNetwork:
    """Spread the platforms of about two thirds of the stations over areas up to about 70 m or
    200 m across."""
    spread = {c: rnd.choice([0.0, 0.0003, 0.0009]) for c in range(len(net.snapshot.complexes))}
    platforms = tuple(
        replace(
            p,
            lat=p.lat + rnd.uniform(-1, 1) * spread[p.complex_idx],
            lon=p.lon + rnd.uniform(-1, 1) * spread[p.complex_idx] * 1.6,
        )
        for p in net.snapshot.platforms
    )
    return replace(net, snapshot=replace(net.snapshot, platforms=platforms))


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
    artefacts, replacing any station JSON already in ``out_dir/name/stations``. Returns
    (snapshot dir, stations dir)."""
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
