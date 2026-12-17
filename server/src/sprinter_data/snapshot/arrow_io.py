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

import pyarrow as pa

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


def build_table(spec: ArrowTableSpec, columns: Mapping[str, Sequence[Any]]) -> pa.Table:
    """Build an Arrow table from plain columns, enforcing the contract."""
    expected = [c.name for c in spec.columns]
    if sorted(columns) != sorted(expected):
        raise SnapshotError(
            f"{spec.name}: columns {sorted(columns)} do not match contract {sorted(expected)}"
        )
    lengths = {len(v) for v in columns.values()}
    if len(lengths) > 1:
        raise SnapshotError(f"{spec.name}: columns have different lengths {sorted(lengths)}")
    for col in spec.columns:
        if not col.nullable and any(v is None for v in columns[col.name]):
            raise SnapshotError(f"{spec.name}.{col.name}: null in a non-nullable column")
    try:
        arrays = [pa.array(columns[c.name], type=PA_TYPES[c.type]) for c in spec.columns]
    except (pa.ArrowInvalid, pa.ArrowTypeError, OverflowError) as exc:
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
    if not spec.sort_key or table.num_rows < 2:
        return
    keys = list(zip(*(table.column(k).to_pylist() for k in spec.sort_key), strict=True))
    for i in range(1, len(keys)):
        if keys[i] < keys[i - 1]:
            raise SnapshotError(f"{spec.name}: not sorted by {spec.sort_key} at row {i}")


def _ipc_bytes(table: pa.Table) -> bytes:
    sink = pa.BufferOutputStream()
    with pa.ipc.new_file(sink, table.schema) as writer:
        writer.write_table(table)
    return bytes(sink.getvalue().to_pybytes())


@dataclass(frozen=True)
class SnapshotTables:
    """The six snapshot tables as Arrow tables."""

    tables: dict[str, pa.Table]

    def __getitem__(self, name: str) -> pa.Table:
        return self.tables[name]


def validate_references(tables: SnapshotTables) -> None:
    """Check cross-table invariants the engine relies on."""
    n = {name: t.num_rows for name, t in tables.tables.items()}

    def in_range(table: str, column: str, target: str, allow_minus_one: bool = False) -> None:
        values = tables[table].column(column).to_pylist()
        lo = -1 if allow_minus_one else 0
        bad = [v for v in values if not (lo <= v < n[target])]
        if bad:
            raise SnapshotError(f"{table}.{column}: {len(bad)} values out of range for {target}")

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

    ev = tables["stop_events"]
    ev_trip = ev.column("trip_idx").to_pylist()
    arrival = ev.column("arrival").to_pylist()
    departure = ev.column("departure").to_pylist()
    trips = tables["trips"]
    first = trips.column("first_event").to_pylist()
    count = trips.column("event_count").to_pylist()
    for t, (f, c) in enumerate(zip(first, count, strict=True)):
        if c < 2:
            raise SnapshotError(f"trips row {t}: a trip needs at least 2 stop events")
        if f < 0 or f + c > ev.num_rows or any(ev_trip[i] != t for i in range(f, f + c)):
            raise SnapshotError(f"trips row {t}: first_event/event_count do not match stop_events")
        for i in range(f, f + c):
            if departure[i] < arrival[i]:
                raise SnapshotError(f"stop_events row {i}: departure before arrival")
            if i > f and arrival[i] < departure[i - 1]:
                raise SnapshotError(f"stop_events row {i}: arrives before previous departure")
    if sum(count) != ev.num_rows:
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
    columns: Mapping[str, Mapping[str, Sequence[Any]]],
) -> SnapshotManifest:
    """Validate and write a complete snapshot. Returns the manifest that was written."""
    if sorted(columns) != sorted(SPECS):
        raise SnapshotError(f"need exactly the tables {sorted(SPECS)}, got {sorted(columns)}")
    tables = SnapshotTables({name: build_table(SPECS[name], columns[name]) for name in SPECS})
    validate_references(tables)

    out_dir.mkdir(parents=True, exist_ok=True)
    files: list[SnapshotFile] = []
    for name in sorted(SPECS):
        data = _ipc_bytes(tables[name])
        file_name = f"{name}.arrow"
        (out_dir / file_name).write_bytes(data)
        files.append(
            SnapshotFile(
                table=name,
                file=file_name,
                sha256=_sha256(data),
                bytes=len(data),
                rows=tables[name].num_rows,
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
