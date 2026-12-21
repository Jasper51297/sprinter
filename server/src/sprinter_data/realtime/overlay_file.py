"""The realtime overlay file (``<runtime>/overlay.arrow``): written by the worker, read by the API.

The file is one Arrow IPC file: the table ``sprinter_contracts.realtime.OVERLAY_TABLE`` (one row
per stop update, sorted by trip id and seq) with ``OverlayHeader`` as JSON in the schema
metadata. ``write_overlay`` checks a ``RealtimeOverlay`` against the contract (each trip once,
each seq once per trip) and replaces the file atomically; its bytes are deterministic.
``read_overlay`` reads the file, a regular file only, with one read of at most
``MAX_OVERLAY_BYTES`` + 1 bytes (refusing a longer file) and checks it before it decodes
anything: the schema and header (from the file's footer, and the stream's schema message), then
the metadata of the schema message and of every record batch message: metadata version V5 and
no message custom metadata (a V4 message can name a legacy body compression there), at most
``MAX_OVERLAY_BATCHES`` batches and ``MAX_OVERLAY_ROWS`` rows in total, and no compressed body
(the writer never compresses, and a compressed body would be inflated before any other check).
Only the messages checked are decoded, then every Arrow buffer is checked in full, then nulls,
row layout and delay range; it returns the engine's ``OverlayColumns`` straight from the Arrow
columns, with no Python object per row.
``read_overlay_model`` reads the file back as a ``RealtimeOverlay`` (tests and tools).
"""

from __future__ import annotations

import itertools
import os
import stat
from pathlib import Path

import numpy as np
import pyarrow as pa

from sprinter_contracts.realtime import (
    MAX_DELAY_S,
    MIN_DELAY_S,
    OVERLAY_METADATA_KEY,
    OVERLAY_TABLE,
    OverlayHeader,
    RealtimeOverlay,
    StopUpdate,
    TripUpdate,
)
from sprinter_data.snapshot.arrow_io import arrow_schema, check_not_null, release_arrow_memory
from sprinter_engine.columns import StringColumn
from sprinter_engine.realtime.overlay import OverlayColumns

MAX_OVERLAY_BYTES = 64 * 1024 * 1024
"""A larger file is refused."""
MAX_OVERLAY_ROWS = 2_000_000
"""A file with more rows (stop updates, and trips without one) is refused. The worker keeps the
trips running from 30 minutes before to 3 hours after its ``as_of``: with every trip of a busy
weekday morning updated at every stop, 3 hours hold about 0.55 million stop updates."""
MAX_OVERLAY_BATCHES = 64
"""A file with more record batches is refused (the writer writes one)."""


class OverlayFileError(ValueError):
    """The overlay file or the overlay to write violates the contract."""


def overlay_table(overlay: RealtimeOverlay) -> pa.Table:
    """The overlay as the contract's table, with its header in the schema metadata."""
    trips = sorted(overlay.trips, key=lambda u: u.trip_id)
    cols: dict[str, list[object]] = {c.name: [] for c in OVERLAY_TABLE.columns}
    previous: str | None = None
    for update in trips:
        if update.trip_id == previous:
            raise OverlayFileError(f"trip {update.trip_id} appears twice")
        previous = update.trip_id
        stops = sorted(update.stops, key=lambda s: s.seq)
        if any(a.seq == b.seq for a, b in itertools.pairwise(stops)):
            raise OverlayFileError(f"trip {update.trip_id} updates a seq twice")
        rows: list[StopUpdate | None] = [*stops] or [None]
        for stop in rows:
            cols["trip_id"].append(update.trip_id)
            cols["cancelled"].append(int(update.cancelled))
            cols["seq"].append(-1 if stop is None else stop.seq)
            arr = None if stop is None else stop.arrival_delay_s
            dep = None if stop is None else stop.departure_delay_s
            cols["arrival_delay_s"].append(arr or 0)
            cols["arrival_delay_known"].append(int(arr is not None))
            cols["departure_delay_s"].append(dep or 0)
            cols["departure_delay_known"].append(int(dep is not None))
            cols["actual_platform_code"].append(None if stop is None else stop.actual_platform_code)
            cols["skipped"].append(int(stop is not None and stop.skipped))
    schema = arrow_schema(OVERLAY_TABLE)
    header = OverlayHeader(
        as_of=overlay.as_of, snapshot_id=overlay.snapshot_id, sources=overlay.sources
    )
    schema = schema.with_metadata({OVERLAY_METADATA_KEY: header.model_dump_json()})
    arrays = [pa.array(cols[f.name], type=f.type) for f in schema]
    return pa.Table.from_arrays(arrays, schema=schema)


def overlay_bytes(overlay: RealtimeOverlay) -> bytes:
    table = overlay_table(overlay)
    sink = pa.BufferOutputStream()
    with pa.ipc.new_file(sink, table.schema) as writer:
        writer.write_table(table)
    return bytes(sink.getvalue().to_pybytes())


def write_overlay(path: Path, overlay: RealtimeOverlay) -> None:
    """Write ``overlay`` to ``path`` atomically (a temporary file renamed over it)."""
    data = overlay_bytes(overlay)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def overlay_from_bytes(data: bytes) -> OverlayColumns:
    """The overlay in ``data`` (an overlay file's bytes) as the engine's columns; raises
    ``OverlayFileError`` for a file that violates the contract."""
    header, table = _checked(data)
    return _columns(header, table)


def read_overlay_model(path: Path) -> RealtimeOverlay:
    """The overlay file at ``path`` as objects (one per trip and stop update)."""
    header, table = _checked(_read_bounded(path))
    _columns(header, table)  # the same checks as for the engine
    cancelled: dict[str, bool] = {}
    stops: dict[str, list[StopUpdate]] = {}
    for row in table.to_pylist():
        cancelled[row["trip_id"]] = bool(row["cancelled"])
        listed = stops.setdefault(row["trip_id"], [])
        if row["seq"] >= 0:
            listed.append(
                StopUpdate(
                    seq=row["seq"],
                    arrival_delay_s=row["arrival_delay_s"] if row["arrival_delay_known"] else None,
                    departure_delay_s=(
                        row["departure_delay_s"] if row["departure_delay_known"] else None
                    ),
                    actual_platform_code=row["actual_platform_code"],
                    skipped=bool(row["skipped"]),
                )
            )
    return RealtimeOverlay(
        as_of=header.as_of,
        snapshot_id=header.snapshot_id,
        sources=header.sources,
        trips=[TripUpdate(trip_id=t, cancelled=cancelled[t], stops=s) for t, s in stops.items()],
    )


_FILE_MAGIC = b"ARROW1\x00\x00"
"""An Arrow IPC file starts with these 8 bytes; its stream of messages follows."""
_SCHEMA = 1
"""``MessageHeader.Schema`` in Arrow's ``Message.fbs``."""
_RECORD_BATCH = 3
"""``MessageHeader.RecordBatch`` in Arrow's ``Message.fbs``."""
_V5 = 4
"""``MetadataVersion.V5``, the only message metadata version the reader accepts: Arrow C++
inflates the body of a V4 message whose custom metadata names a codec
(``ARROW:experimental_compression``), with no ``BodyCompression`` in the record batch."""


def _schema_header(schema: pa.Schema) -> OverlayHeader:
    if not schema.equals(arrow_schema(OVERLAY_TABLE), check_metadata=False):
        raise OverlayFileError("schema does not match the contract")
    raw = (schema.metadata or {}).get(OVERLAY_METADATA_KEY.encode())
    if raw is None:
        raise OverlayFileError("no overlay header")
    try:
        return OverlayHeader.model_validate_json(raw)
    except ValueError:
        raise OverlayFileError("invalid overlay header") from None


def _message_metadata(metadata: bytes, kind: int) -> tuple[int, bool]:
    """Checks a message's flatbuffer (Arrow ``Message.fbs``) without touching its body: its
    ``Message`` must have metadata version V5 (slot 0; an absent one is V1), no custom metadata
    (slot 4, where a V4 message names a legacy compression) and header type ``kind`` (slot 1,
    the header in slot 2). For a record batch it returns the row count (``RecordBatch`` slot 0)
    and whether the body is compressed (slot 3, ``BodyCompression``); for a schema (0, False).
    Raises ``OverlayFileError`` for a version or custom metadata it refuses and ``ValueError``
    for metadata that is not such a message."""
    size = len(metadata)

    def number(at: int, width: int, signed: bool = False) -> int:
        if at < 0 or at + width > size:
            raise ValueError("flatbuffer offset out of range")
        return int.from_bytes(metadata[at : at + width], "little", signed=signed)

    def field(table: int, slot: int) -> int | None:
        """Where ``slot`` of the table at ``table`` lies, None when the table omits it."""
        vtable = table - number(table, 4, signed=True)
        entry = 4 + 2 * slot
        if entry + 2 > number(vtable, 2):
            return None
        offset = number(vtable + entry, 2)
        return None if offset == 0 else table + offset

    message = number(0, 4)
    version = field(message, 0)
    if version is None or number(version, 2, signed=True) != _V5:
        raise OverlayFileError("message metadata version is not V5")
    if field(message, 4) is not None:
        raise OverlayFileError("message with custom metadata")
    header_type = field(message, 1)
    header = field(message, 2)
    if header_type is None or number(header_type, 1) != kind or header is None:
        raise ValueError("not the expected message")
    if kind != _RECORD_BATCH:
        return 0, False
    batch = header + number(header, 4)
    length = field(batch, 0)
    rows = 0 if length is None else number(length, 8, signed=True)
    if rows < 0:
        raise ValueError("negative row count")
    return rows, field(batch, 3) is not None


def _checked(data: bytes) -> tuple[OverlayHeader, pa.Table]:
    buffer = pa.py_buffer(data)
    try:
        # The footer and its schema only: no record batch is read here.
        footer = pa.ipc.open_file(pa.BufferReader(buffer))
        expected_batches = footer.num_record_batches
        footer_schema = footer.schema
    except (pa.ArrowException, OSError) as exc:
        raise OverlayFileError(f"not a valid Arrow IPC file ({type(exc).__name__})") from None
    header = _schema_header(footer_schema)
    if expected_batches > MAX_OVERLAY_BATCHES:
        raise OverlayFileError("too many record batches")
    if not data.startswith(_FILE_MAGIC):
        raise OverlayFileError("not a valid Arrow IPC file (magic)")
    # The stream after the magic holds the same schema and the batches, which are checked by
    # their metadata, then decoded from exactly the messages checked.
    messages: list[pa.ipc.Message] = []
    rows = 0
    try:
        stream = pa.ipc.MessageReader.open_stream(pa.BufferReader(buffer[len(_FILE_MAGIC) :]))
        first = stream.read_next_message()
        if first.type != "schema" or not pa.ipc.read_schema(first).equals(
            footer_schema, check_metadata=True
        ):
            raise OverlayFileError("the stream's schema differs from the footer's")
        _message_metadata(first.metadata.to_pybytes(), _SCHEMA)
        for message in stream:
            if message.type != "record batch" or len(messages) == expected_batches:
                raise OverlayFileError("unexpected message in the stream")
            batch_rows, compressed = _message_metadata(message.metadata.to_pybytes(), _RECORD_BATCH)
            if compressed:
                raise OverlayFileError("compressed record batch")
            rows += batch_rows
            if rows > MAX_OVERLAY_ROWS:
                raise OverlayFileError("too many rows")
            messages.append(message)
        if len(messages) != expected_batches:
            raise OverlayFileError("the stream's batches differ from the footer's")
        batches = [pa.ipc.read_record_batch(m, footer_schema) for m in messages]
        table = pa.Table.from_batches(batches, schema=footer_schema)
        # Every buffer checked (offsets in range and increasing, valid UTF-8) before anything
        # reads the columns: the column code trusts the offsets.
        table.validate(full=True)
    except (pa.ArrowException, OSError, ValueError, StopIteration) as exc:
        if isinstance(exc, OverlayFileError):
            raise
        raise OverlayFileError(f"not a valid Arrow IPC file ({type(exc).__name__})") from None
    try:
        check_not_null(OVERLAY_TABLE, table)
    except ValueError as exc:
        raise OverlayFileError(str(exc)) from None
    return header, table


def _read_bounded(path: Path) -> bytes:
    """The file's bytes, read once and at most ``MAX_OVERLAY_BYTES`` + 1 of them. Only a
    regular file is read: it is opened without blocking (a FIFO would wait for a writer) and
    checked on the open descriptor, so it cannot be swapped between the check and the read."""
    with open(os.open(path, os.O_RDONLY | os.O_NONBLOCK), "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise OverlayFileError("overlay file is not a regular file")
        data = f.read(MAX_OVERLAY_BYTES + 1)
    if len(data) > MAX_OVERLAY_BYTES:
        raise OverlayFileError("overlay file too large")
    return data


def read_overlay(path: Path) -> OverlayColumns:
    """The overlay file at ``path`` as the engine's columns (``OSError`` when it cannot be read,
    ``OverlayFileError`` when it violates the contract or exceeds ``MAX_OVERLAY_BYTES``,
    ``MAX_OVERLAY_ROWS`` or ``MAX_OVERLAY_BATCHES``)."""
    try:
        return overlay_from_bytes(_read_bounded(path))
    finally:
        release_arrow_memory()


def _numbers(table: pa.Table, name: str, dtype: type) -> np.ndarray:
    return np.array(table.column(name).to_numpy(), dtype=dtype)


def _columns(header: OverlayHeader, table: pa.Table) -> OverlayColumns:
    trip_id = StringColumn.from_arrow(table.column("trip_id"))
    codes = trip_id.codes
    n_rows = len(codes)
    # Distinct ids are numbered by first appearance, so grouped rows give codes that never
    # decrease.
    if n_rows and np.any(np.diff(codes) < 0):
        raise OverlayFileError("the rows of a trip are not consecutive")
    n_trips = len(trip_id.offsets) - 1
    trip_first = np.searchsorted(codes, np.arange(n_trips + 1))
    seq = _numbers(table, "seq", np.int32)
    cancelled = _numbers(table, "cancelled", np.uint8)
    trip_cancelled = cancelled[trip_first[:-1]] if n_trips else np.zeros(0, dtype=np.uint8)
    if np.any(cancelled != trip_cancelled[codes]) or np.any(cancelled > 1):
        raise OverlayFileError("cancelled differs between the rows of a trip")
    is_stop = seq >= 0
    sizes = np.diff(trip_first)
    stops_per_trip = np.bincount(codes[is_stop], minlength=n_trips) if n_trips else sizes
    if np.any(seq < -1) or np.any((~is_stop) & (sizes[codes] != 1)):
        raise OverlayFileError("seq -1 must be the only row of its trip")
    if n_rows > 1:
        same_trip = codes[1:] == codes[:-1]
        if np.any(same_trip & (seq[1:] <= seq[:-1])):
            raise OverlayFileError("the stops of a trip are not sorted by seq, each seq once")
    stop_start = np.zeros(n_trips + 1, dtype=np.int64)
    np.cumsum(stops_per_trip, out=stop_start[1:])
    rows = np.flatnonzero(is_stop)
    out: dict[str, np.ndarray] = {}
    for name in ("arrival_delay", "departure_delay"):
        delay = _numbers(table, f"{name}_s", np.int32)[rows]
        known = _numbers(table, f"{name}_known", np.uint8)[rows]
        if np.any(known > 1) or np.any(
            (known == 1) & ((delay < MIN_DELAY_S) | (delay > MAX_DELAY_S))
        ):
            raise OverlayFileError(f"{name}_s out of range")
        out[f"{name}_s"], out[f"{name}_known"] = delay, known
    skipped = _numbers(table, "skipped", np.uint8)[rows]
    if np.any(skipped > 1):
        raise OverlayFileError("skipped is not 0 or 1")
    platform = table.column("actual_platform_code").take(pa.array(rows, type=pa.int64()))
    return OverlayColumns(
        as_of=header.as_of,
        snapshot_id=header.snapshot_id,
        trip_id=StringColumn(np.arange(n_trips, dtype=np.int32), trip_id.offsets, trip_id.data),
        cancelled=trip_cancelled,
        stop_start=stop_start,
        seq=seq[rows],
        arrival_delay_s=out["arrival_delay_s"],
        arrival_delay_known=out["arrival_delay_known"],
        departure_delay_s=out["departure_delay_s"],
        departure_delay_known=out["departure_delay_known"],
        skipped=skipped,
        platform_code=StringColumn.from_arrow(platform),
    )
