"""Write and read timetable snapshots (manifest.json + one Arrow IPC file per table).

Every table is checked against the contract in ``sprinter_contracts.snapshot`` before it is
written: exact columns, types, nullability, sort order and referential integrity. A snapshot
that would confuse an engine is rejected here with a readable error, so it never reaches the
API's engine. ``read_snapshot`` checks hashes, schemas, nulls and references again on the way in.

Arrow IPC files are written uncompressed. Output bytes are deterministic.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pyarrow as pa
import pyarrow.compute as pc

from sprinter_contracts.modes import ModeConfig
from sprinter_contracts.snapshot import (
    SNAPSHOT_TABLES,
    ArrowTableSpec,
    ArrowType,
    SnapshotFile,
    SnapshotManifest,
    SnapshotSource,
)

PA_TYPES: dict[ArrowType, pa.DataType] = {
    "utf8": pa.string(),
    "int32": pa.int32(),
    "uint32": pa.uint32(),
    "uint8": pa.uint8(),
    "float64": pa.float64(),
}
SPECS: dict[str, ArrowTableSpec] = {t.name: t for t in SNAPSHOT_TABLES}
MANIFEST_NAME = "manifest.json"


class SnapshotError(ValueError):
    """A snapshot violates its contract."""


def arrow_schema(spec: ArrowTableSpec) -> pa.Schema:
    return pa.schema(
        [pa.field(c.name, PA_TYPES[c.type], nullable=c.nullable) for c in spec.columns]
    )


type Column = Sequence[Any] | pa.Array | pa.ChunkedArray
"""A column to write: plain values, or an Arrow array of any type that casts safely to the
contract's type (a large string, a wider integer within range)."""


def _to_array(values: Column, type_: pa.DataType) -> pa.Array:
    """The column as an array of the contract's type. Null strings hold no characters, as when
    the column is built from plain values, so the bytes written depend only on the values."""
    if isinstance(values, pa.ChunkedArray):
        values = values.combine_chunks()
    if not isinstance(values, pa.Array):
        return pa.array(values, type=type_)
    if values.null_count and (
        pa.types.is_string(values.type) or pa.types.is_large_string(values.type)
    ):
        return pa.array(values.to_pylist(), type=type_)
    return values if values.type == type_ else values.cast(type_)  # safe: checks the range


def build_table(spec: ArrowTableSpec, columns: Mapping[str, Column]) -> pa.Table:
    """Build an Arrow table from columns (``Column``), enforcing the contract."""
    expected = [c.name for c in spec.columns]
    if sorted(columns) != sorted(expected):
        raise SnapshotError(
            f"{spec.name}: columns {sorted(columns)} do not match contract {sorted(expected)}"
        )
    lengths = {len(v) for v in columns.values()}
    if len(lengths) > 1:
        raise SnapshotError(f"{spec.name}: columns have different lengths {sorted(lengths)}")
    try:
        arrays = [_to_array(columns[c.name], PA_TYPES[c.type]) for c in spec.columns]
    except (pa.ArrowInvalid, pa.ArrowTypeError, pa.ArrowNotImplementedError, OverflowError) as exc:
        raise SnapshotError(f"{spec.name}: {exc}") from exc
    table = pa.Table.from_arrays(arrays, schema=arrow_schema(spec))
    check_not_null(spec, table)
    _check_sorted(spec, table)
    return table


def check_not_null(spec: ArrowTableSpec, table: pa.Table) -> None:
    """Every non-nullable column of the contract holds no null. Arrow records nullability in
    the schema but does not enforce it on the data, so a file can carry nulls a schema forbids."""
    for col in spec.columns:
        if not col.nullable and table.column(col.name).null_count:
            raise SnapshotError(f"{spec.name}.{col.name}: null in a non-nullable column")


def _check_sorted(spec: ArrowTableSpec, table: pa.Table) -> None:
    """Each row's sort key is at least the previous row's (compared column by column, as
    tuples compare; strings by code point)."""
    n = table.num_rows
    if not spec.sort_key or n < 2:
        return
    tied = np.ones(n - 1, dtype=bool)  # rows whose earlier key columns equal the previous row's
    before = np.zeros(n - 1, dtype=bool)  # rows that sort before the previous row
    for key in spec.sort_key:
        column = table.column(key)
        here, previous = column.slice(1), column.slice(0, n - 1)
        less = pc.fill_null(pc.less(here, previous), False)
        before |= tied & np.asarray(less.to_numpy(zero_copy_only=False), dtype=bool)
        equal = pc.fill_null(pc.equal(here, previous), False)
        tied &= np.asarray(equal.to_numpy(zero_copy_only=False), dtype=bool)
    bad = np.flatnonzero(before)
    if bad.size:
        raise SnapshotError(f"{spec.name}: not sorted by {spec.sort_key} at row {bad[0] + 1}")


def release_arrow_memory() -> None:
    """Return the memory Arrow's allocator holds for freed buffers to the system (it keeps it
    for reuse otherwise). Called after Arrow tables were converted and dropped."""
    pa.default_memory_pool().release_unused()


def _write_ipc(table: pa.Table, path: Path) -> tuple[str, int]:
    """Write ``table`` as an Arrow IPC file straight to ``path``; returns its sha256 and size."""
    with pa.OSFile(str(path), "wb") as sink, pa.ipc.new_file(sink, table.schema) as writer:
        writer.write_table(table)
    sha = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(16 * 1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest(), path.stat().st_size


@dataclass(frozen=True)
class SnapshotTables:
    """The six snapshot tables as Arrow tables."""

    tables: dict[str, pa.Table]

    def __getitem__(self, name: str) -> pa.Table:
        return self.tables[name]


def _column(table: pa.Table, column: str) -> npt.NDArray[Any]:
    """An integer column as numpy, in its own type (no copy for a column in one chunk)."""
    return np.asarray(table.column(column).to_numpy())


def validate_references(tables: SnapshotTables) -> None:
    """Check cross-table invariants the engine relies on (vectorised: a nationwide timetable
    has millions of stop events)."""
    n = {name: t.num_rows for name, t in tables.tables.items()}

    def in_range(table: str, column: str, target: str, allow_minus_one: bool = False) -> None:
        values = _column(tables[table], column)
        lo = -1 if allow_minus_one else 0
        bad = int(np.count_nonzero((values < lo) | (values >= n[target])))
        if bad:
            raise SnapshotError(f"{table}.{column}: {bad} values out of range for {target}")

    in_range("platforms", "complex_idx", "complexes")
    if "complex_names" in tables.tables:
        in_range("complex_names", "complex_idx", "complexes")
    in_range("trips", "route_idx", "routes")
    in_range("stop_events", "trip_idx", "trips")
    in_range("stop_events", "platform_idx", "platforms")
    in_range("change_rules", "from_platform_idx", "platforms")
    in_range("change_rules", "to_platform_idx", "platforms")
    in_range("change_rules", "from_trip_idx", "trips", allow_minus_one=True)
    in_range("change_rules", "to_trip_idx", "trips", allow_minus_one=True)
    _check_trip_events(tables)


def _check_trip_events(tables: SnapshotTables) -> None:
    """Every trip has at least 2 stop events; trip t owns the rows ``first_event ..
    first_event + event_count - 1`` and they belong to it; at each of its rows the departure
    is not before the arrival, and no row arrives before the previous row of its trip departs;
    every stop event belongs to a trip. The first trip that breaks a rule is reported (at its
    first such row)."""
    ev, trips = tables["stop_events"], tables["trips"]
    rows = ev.num_rows
    ev_trip = _column(ev, "trip_idx")  # in range (``validate_references``)
    arrival, departure = _column(ev, "arrival"), _column(ev, "departure")
    first = _column(trips, "first_event").astype(np.int64)
    count = _column(trips, "event_count").astype(np.int64)
    end = first + count
    trip_ids = np.arange(len(first), dtype=np.int64)
    too_short = count < 2
    in_bounds = (first >= 0) & (end <= rows)
    # How many rows of each trip's span belong to it.
    if rows < 2 or bool(np.all(ev_trip[1:] >= ev_trip[:-1])):
        starts = np.searchsorted(ev_trip, trip_ids, "left")
        stops = np.searchsorted(ev_trip, trip_ids, "right")
        own = np.maximum(np.minimum(stops, end) - np.maximum(starts, first), 0)
    else:  # rows of a trip scattered: count them by trip, then position
        order = np.argsort(ev_trip, kind="stable")
        key = ev_trip[order].astype(np.int64) * (rows + 1) + order
        own = np.searchsorted(key, trip_ids * (rows + 1) + end) - np.searchsorted(
            key, trip_ids * (rows + 1) + first
        )
    mismatch = ~too_short & (~in_bounds | (own != count))
    # The time rules, on the rows of the trips whose spans are right.
    checked = (~too_short & ~mismatch)[ev_trip]
    early_departure = checked & (departure < arrival)
    time_travel = np.zeros(rows, dtype=bool)
    time_travel[1:] = checked[1:] & (ev_trip[1:] == ev_trip[:-1]) & (arrival[1:] < departure[:-1])
    bad_rows = np.flatnonzero(early_departure | time_travel)
    bad_time = np.zeros(len(first), dtype=bool)
    bad_time[ev_trip[bad_rows]] = True
    failing = np.flatnonzero(too_short | mismatch | bad_time)
    if failing.size:
        t = int(failing[0])
        if too_short[t]:
            raise SnapshotError(f"trips row {t}: a trip needs at least 2 stop events")
        if mismatch[t]:
            raise SnapshotError(f"trips row {t}: first_event/event_count do not match stop_events")
        i = int(bad_rows[ev_trip[bad_rows] == t][0])
        if early_departure[i]:
            raise SnapshotError(f"stop_events row {i}: departure before arrival")
        raise SnapshotError(f"stop_events row {i}: arrives before previous departure")
    if int(count.sum()) != rows:
        raise SnapshotError("stop_events has rows that belong to no trip")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_snapshot(
    out_dir: Path,
    *,
    snapshot_id: str,
    created_at: int,
    service_dates: list[str],
    valid_from: int,
    valid_to: int,
    source: SnapshotSource,
    modes: ModeConfig,
    attribution: list[str],
    columns: Mapping[str, Mapping[str, Column]],
) -> SnapshotManifest:
    """Validate and write a complete snapshot. Returns the manifest that was written."""
    if sorted(columns) != sorted(SPECS):
        raise SnapshotError(f"need exactly the tables {sorted(SPECS)}, got {sorted(columns)}")
    tables = SnapshotTables({name: build_table(SPECS[name], columns[name]) for name in SPECS})
    validate_references(tables)

    out_dir.mkdir(parents=True, exist_ok=True)
    files: list[SnapshotFile] = []
    for name in sorted(SPECS):
        file_name = f"{name}.arrow"
        sha256, size = _write_ipc(tables[name], out_dir / file_name)
        files.append(
            SnapshotFile(
                table=name, file=file_name, sha256=sha256, bytes=size, rows=tables[name].num_rows
            )
        )
    manifest = SnapshotManifest(
        snapshot_id=snapshot_id,
        created_at=created_at,
        service_dates=service_dates,
        valid_from=valid_from,
        valid_to=valid_to,
        source=source,
        modes=modes,
        files=files,
        attribution=attribution,
    )
    (out_dir / MANIFEST_NAME).write_text(
        json.dumps(manifest.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return manifest


def read_snapshot(snapshot_dir: Path) -> tuple[SnapshotManifest, SnapshotTables]:
    """Read a snapshot, verifying hashes, schemas, nulls in non-nullable columns and
    references."""
    manifest = SnapshotManifest.model_validate_json(
        (snapshot_dir / MANIFEST_NAME).read_text(encoding="utf-8")
    )
    tables: dict[str, pa.Table] = {}
    for entry in manifest.files:
        data = (snapshot_dir / entry.file).read_bytes()
        if _sha256(data) != entry.sha256:
            raise SnapshotError(f"{entry.file}: sha256 mismatch")
        table = pa.ipc.open_file(pa.BufferReader(data)).read_all()
        if not table.schema.equals(arrow_schema(SPECS[entry.table])):
            raise SnapshotError(f"{entry.file}: schema does not match the contract")
        check_not_null(SPECS[entry.table], table)
        tables[entry.table] = table
    result = SnapshotTables(tables)
    validate_references(result)
    return manifest, result
