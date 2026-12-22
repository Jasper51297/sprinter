"""Reading an Arrow IPC file that another process wrote, checking it before anything is decoded.

The realtime overlay (``sprinter_data.realtime.overlay_file``) and the line delay model
(``sprinter_data.delays.line_file``) are written by the worker and read by the API from the
shared data volume. Their contents come from third-party feeds, so the API reads them as
untrusted:

- ``read_regular_file``: a regular file only (opened without blocking, so a FIFO cannot hang the
  reader, and checked on the open descriptor), in one read of at most ``limit`` + 1 bytes; a
  longer file is refused.
- ``read_checked_ipc``: from the file's footer only, its schema (its metadata at most
  ``MAX_SCHEMA_METADATA_BYTES`` in all, so no header is parsed from an oversized value; then
  checked by the caller's ``schema_check``, which reads the caller's header from the schema
  metadata) and its record batch count (at most ``max_batches``); then the file's magic and its
  stream of messages, each judged from its metadata alone (``message_metadata``) before any body is
  decoded: the stream's schema equals the footer's, every message has metadata version V5 and
  no custom metadata (Arrow C++ inflates the body of a V4 message whose custom metadata names a
  codec), no record batch body is compressed (``BodyCompression``), the rows of the batches,
  counted from their metadata, stay within ``max_rows``, and the stream holds exactly the
  batches the footer lists. Only then are those messages decoded, and every Arrow buffer is
  validated in full (offsets, UTF-8) before the caller reads a column.

Every refusal raises the caller's ``error`` (a ``ValueError`` subclass) with a reason that names
no content of the file.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Final

import pyarrow as pa

FILE_MAGIC: Final = b"ARROW1\x00\x00"
"""An Arrow IPC file starts with these 8 bytes; its stream of messages follows."""
SCHEMA_MESSAGE: Final = 1
"""``MessageHeader.Schema`` in Arrow's ``Message.fbs``."""
RECORD_BATCH: Final = 3
"""``MessageHeader.RecordBatch`` in Arrow's ``Message.fbs``."""
MAX_SCHEMA_METADATA_BYTES: Final = 64 * 1024
"""The schema metadata's keys and values together, at most: the headers written here are under
1 KiB, and parsing a JSON header costs many times its size in memory."""
V5: Final = 4
"""``MetadataVersion.V5``, the only message metadata version accepted: Arrow C++ inflates the
body of a V4 message whose custom metadata names a codec (``ARROW:experimental_compression``),
with no ``BodyCompression`` in the record batch."""


def read_regular_file(path: Path, limit: int, error: type[ValueError], what: str) -> bytes:
    """The file's bytes, read once and at most ``limit`` + 1 of them. Only a regular file is
    read: it is opened without blocking (a FIFO would wait for a writer) and checked on the open
    descriptor, so it cannot be swapped between the check and the read."""
    with open(os.open(path, os.O_RDONLY | os.O_NONBLOCK), "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise error(f"{what} is not a regular file")
        data = f.read(limit + 1)
    if len(data) > limit:
        raise error(f"{what} too large")
    return data


def message_metadata(
    metadata: bytes, kind: int, error: type[ValueError] = ValueError
) -> tuple[int, bool]:
    """Checks a message's flatbuffer (Arrow ``Message.fbs``) without touching its body: its
    ``Message`` must have metadata version V5 (slot 0; an absent one is V1), no custom metadata
    (slot 4, where a V4 message names a legacy compression) and header type ``kind`` (slot 1,
    the header in slot 2). For a record batch it returns the row count (``RecordBatch`` slot 0)
    and whether the body is compressed (slot 3, ``BodyCompression``); for a schema (0, False).
    Raises ``error`` for a version or custom metadata it refuses and ``ValueError`` for metadata
    that is not such a message."""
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
    if version is None or number(version, 2, signed=True) != V5:
        raise error("message metadata version is not V5")
    if field(message, 4) is not None:
        raise error("message with custom metadata")
    header_type = field(message, 1)
    header = field(message, 2)
    if header_type is None or number(header_type, 1) != kind or header is None:
        raise ValueError("not the expected message")
    if kind != RECORD_BATCH:
        return 0, False
    batch = header + number(header, 4)
    length = field(batch, 0)
    rows = 0 if length is None else number(length, 8, signed=True)
    if rows < 0:
        raise ValueError("negative row count")
    return rows, field(batch, 3) is not None


def read_checked_ipc[T](
    data: bytes,
    *,
    schema_check: Callable[[pa.Schema], T],
    max_batches: int,
    max_rows: int,
    error: type[ValueError],
) -> tuple[T, pa.Table]:
    """``data`` (an Arrow IPC file's bytes) checked as the module describes, then decoded:
    ``schema_check``'s result (it raises ``error`` for a schema or header it refuses) and the
    table, every buffer validated. Nulls are left to the caller."""
    buffer = pa.py_buffer(data)
    try:
        # The footer and its schema only: no record batch is read here.
        footer = pa.ipc.open_file(pa.BufferReader(buffer))
        expected_batches = footer.num_record_batches
        footer_schema = footer.schema
    except (pa.ArrowException, OSError) as exc:
        raise error(f"not a valid Arrow IPC file ({type(exc).__name__})") from None
    metadata = footer_schema.metadata or {}
    if sum(len(k) + len(v) for k, v in metadata.items()) > MAX_SCHEMA_METADATA_BYTES:
        raise error("schema metadata too large")
    checked = schema_check(footer_schema)
    if expected_batches > max_batches:
        raise error("too many record batches")
    if not data.startswith(FILE_MAGIC):
        raise error("not a valid Arrow IPC file (magic)")
    # The stream after the magic holds the same schema and the batches, which are checked by
    # their metadata, then decoded from exactly the messages checked.
    messages: list[pa.ipc.Message] = []
    rows = 0
    try:
        stream = pa.ipc.MessageReader.open_stream(pa.BufferReader(buffer[len(FILE_MAGIC) :]))
        first = stream.read_next_message()
        if first.type != "schema" or not pa.ipc.read_schema(first).equals(
            footer_schema, check_metadata=True
        ):
            raise error("the stream's schema differs from the footer's")
        message_metadata(first.metadata.to_pybytes(), SCHEMA_MESSAGE, error)
        for message in stream:
            if message.type != "record batch" or len(messages) == expected_batches:
                raise error("unexpected message in the stream")
            batch_rows, compressed = message_metadata(
                message.metadata.to_pybytes(), RECORD_BATCH, error
            )
            if compressed:
                raise error("compressed record batch")
            rows += batch_rows
            if rows > max_rows:
                raise error("too many rows")
            messages.append(message)
        if len(messages) != expected_batches:
            raise error("the stream's batches differ from the footer's")
        batches = [pa.ipc.read_record_batch(m, footer_schema) for m in messages]
        table = pa.Table.from_batches(batches, schema=footer_schema)
        # Every buffer checked (offsets in range and increasing, valid UTF-8) before anything
        # reads the columns: the column code trusts the offsets.
        table.validate(full=True)
    except (pa.ArrowException, OSError, ValueError, StopIteration) as exc:
        if isinstance(exc, error):
            raise
        raise error(f"not a valid Arrow IPC file ({type(exc).__name__})") from None
    return checked, table
