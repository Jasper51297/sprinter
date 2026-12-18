"""Turn a snapshot read by ``sprinter_data.snapshot.arrow_io.read_snapshot`` (which verifies hashes,
schemas and references) into the engine's ``TimetableSnapshot``. No I/O here: the caller reads.
Sentinel -1 values (unknown standard change time, any trip, no minimum) become None; stop event
times become float64 epochs (whole seconds). Modes must be one of
``sprinter_contracts.common.Mode``, pickup and drop-off types 0-3 (``check_stop_types``), and trips
must hold consecutive runs of stop events in trip order (``check_trip_layout``).

The trips and stop events go straight from the Arrow columns into numpy arrays
(``TripTable``, ``StopEvents``), with no Python object per row; every column is copied, so the
snapshot keeps no reference to the Arrow tables.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Literal, cast

import numpy as np

from sprinter_contracts.common import Mode
from sprinter_contracts.snapshot import SnapshotManifest

from .columns import StringColumn
from .types import (
    ChangeRule,
    Complex,
    Platform,
    Route,
    StopEvents,
    TimetableSnapshot,
    Trip,
    TripTable,
)

_MODES = frozenset(m.value for m in Mode)


class SnapshotFormatError(ValueError):
    """The snapshot does not match what the engine needs."""


def _or_none(v: int) -> int | None:
    return None if v == -1 else v


def _mode(value: str, where: str) -> str:
    if value not in _MODES:
        raise SnapshotFormatError(f"{where}: unknown mode '{value}'")
    return value


def check_stop_types(values: Any, column: str) -> None:
    """GTFS pickup and drop-off types are 0-3: the timetable groups trips into patterns by a key
    that holds both types of a stop in one byte, which needs that range."""
    bad = np.flatnonzero((values < 0) | (values > 3))
    if bad.size:
        row = int(bad[0])
        raise SnapshotFormatError(f"stop_events row {row}: {column} {values[row]} is not 0-3")


def check_timepoints(values: Any) -> None:
    """GTFS timepoint is 0 (the times are an estimate) or 1 (exact); raises
    ``SnapshotFormatError`` for any other value."""
    bad = np.flatnonzero((values < 0) | (values > 1))
    if bad.size:
        row = int(bad[0])
        raise SnapshotFormatError(f"stop_events row {row}: timepoint {values[row]} is not 0 or 1")


def check_trip_layout(trips: TripTable | Sequence[Trip], event_count: int) -> None:
    """Trip 0 holds the first stop events, trip 1 the next ones, and so on, with no gaps, no
    event left over and at least one event per trip; raises ``SnapshotFormatError`` otherwise.
    The timetable index reduces each trip's events with ``numpy.ufunc.reduceat``, which needs
    this layout."""
    if isinstance(trips, TripTable):
        first = trips.first_event.astype(np.int64)
        count = trips.event_count.astype(np.int64)
    else:
        first = np.fromiter((t.first_event for t in trips), dtype=np.int64, count=len(trips))
        count = np.fromiter((t.event_count for t in trips), dtype=np.int64, count=len(trips))
    ends = np.cumsum(count)
    if (
        np.any(count < 1)
        or (len(trips) > 0 and first[0] != 0)
        or np.any(first[1:] != ends[:-1])
        or (int(ends[-1]) if len(trips) else 0) != event_count
    ):
        raise SnapshotFormatError(
            "trips must hold consecutive runs of stop events, in trip order, covering every event"
        )


def snapshot_from_tables(manifest: SnapshotManifest, tables: Any) -> TimetableSnapshot:
    """``tables`` is ``SnapshotTables`` (name → pyarrow.Table)."""
    if manifest.format_version != 1:
        raise SnapshotFormatError(f"unsupported snapshot format {manifest.format_version}")

    def cols(name: str) -> dict[str, list[Any]]:
        table = tables[name]
        return {c: table.column(c).to_pylist() for c in table.column_names}

    def np_col(name: str, column: str, dtype: Any) -> Any:
        """A copy (never a view of the Arrow buffers) in ``dtype``."""
        return np.array(tables[name].column(column).to_numpy(), dtype=dtype)

    c = cols("complexes")
    other_names: dict[int, list[str]] = {}
    try:
        n = cols("complex_names")
    except KeyError:  # absent in snapshots written before the table existed: no other names
        n = {"complex_idx": [], "name": []}
    for idx, name in zip(n["complex_idx"], n["name"], strict=True):
        other_names.setdefault(idx, []).append(name)
    complexes = tuple(
        Complex(
            id=c["complex_id"][i],
            name=c["name"][i],
            lat=c["lat"][i],
            lon=c["lon"][i],
            iff_code=c["iff_code"][i],
            standard_change_s=_or_none(c["standard_change_s"][i]),
            other_names=tuple(other_names.get(i, ())),
        )
        for i in range(len(c["complex_id"]))
    )
    p = cols("platforms")
    platforms = tuple(
        Platform(
            id=p["platform_id"][i],
            complex_idx=p["complex_idx"][i],
            code=p["code"][i],
            mode=_mode(p["mode"][i], f"platforms row {i}"),
            lat=p["lat"][i],
            lon=p["lon"][i],
        )
        for i in range(len(p["platform_id"]))
    )
    r = cols("routes")
    routes = tuple(
        Route(
            id=r["route_id"][i],
            agency_id=r["agency_id"][i],
            short_name=r["short_name"][i],
            long_name=r["long_name"][i],
            mode=_mode(r["mode"][i], f"routes row {i}"),
        )
        for i in range(len(r["route_id"]))
    )
    t = tables["trips"]

    def text(column: str) -> StringColumn:
        return StringColumn.from_arrow(t.column(column))

    trips = TripTable(
        id=text("trip_id"),
        gtfs_trip_id=text("gtfs_trip_id"),
        route_idx=np_col("trips", "route_idx", np.int32),
        service_date=text("service_date"),
        train_number=text("train_number"),
        realtime_trip_id=text("realtime_trip_id"),
        headsign=text("headsign"),
        product=text("product"),
        first_event=np_col("trips", "first_event", np.int32),
        event_count=np_col("trips", "event_count", np.int32),
    )
    check_trip_layout(trips, tables["stop_events"].num_rows)
    stop_types = {c: np_col("stop_events", c, np.uint8) for c in ("pickup", "drop_off")}
    for column, values in stop_types.items():
        check_stop_types(values, column)
    timepoint = np_col("stop_events", "timepoint", np.uint8)
    check_timepoints(timepoint)
    events = StopEvents(
        trip_idx=np_col("stop_events", "trip_idx", np.int32),
        seq=np_col("stop_events", "seq", np.int32),
        platform_idx=np_col("stop_events", "platform_idx", np.int32),
        arrival=np_col("stop_events", "arrival", np.float64),
        departure=np_col("stop_events", "departure", np.float64),
        pickup=stop_types["pickup"],
        drop_off=stop_types["drop_off"],
        timepoint=timepoint,
    )
    k = cols("change_rules")
    rules = []
    for i in range(len(k["from_platform_idx"])):
        transfer_type = k["transfer_type"][i]
        if transfer_type not in (0, 1, 2, 3):
            raise SnapshotFormatError(
                f"change_rules row {i}: transfer_type {transfer_type} is not 0-3"
            )
        rules.append(
            ChangeRule(
                from_platform_idx=k["from_platform_idx"][i],
                to_platform_idx=k["to_platform_idx"][i],
                from_trip_idx=_or_none(k["from_trip_idx"][i]),
                to_trip_idx=_or_none(k["to_trip_idx"][i]),
                transfer_type=cast(Literal[0, 1, 2, 3], transfer_type),
                min_transfer_time_s=_or_none(k["min_transfer_time_s"][i]),
            )
        )
    return TimetableSnapshot(
        id=manifest.snapshot_id,
        service_dates=tuple(manifest.service_dates),
        valid_from=manifest.valid_from,
        valid_to=manifest.valid_to,
        modes=manifest.modes,
        complexes=complexes,
        platforms=platforms,
        routes=routes,
        trips=trips,
        events=events,
        change_rules=tuple(rules),
    )
