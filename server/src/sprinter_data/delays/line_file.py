"""The line delay model file (``<data>/models/line-delay-model.arrow``): written by the worker's
fit, read by the API.

One Arrow IPC file, uncompressed and in one record batch: the table
``sprinter_contracts.line_delay_model.line_delay_table(k)`` (one row per entry, sorted by its
key) with ``LineDelayModel`` as JSON in the schema metadata. ``write_line_model`` checks the
table against the contract (with the bins ``LINE_BIN_EDGES_S``) and replaces the file
atomically, after removing its own temporary files left over from a write that was killed.

``read_line_model`` treats the file as untrusted (its contents come from third-party feeds):
a regular file of at most ``MAX_LINE_MODEL_BYTES``, read once; then, before anything is decoded,
the header and schema from the footer, at most ``MAX_LINE_MODEL_BATCHES`` record batches, and
each message from its metadata alone: version V5, no custom metadata, no compressed body, and at
most ``MAX_LINE_MODEL_ROWS`` rows counted batch by batch (``sprinter_data.arrow_ipc``, shared
with the overlay's reader). Then every Arrow buffer, the bin edges (exactly
``LINE_BIN_EDGES_S``), the nulls, every value and the keys, before it returns the engine's
``LineDelayColumns``, with no Python object per entry.
"""

from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path
from typing import Any, Final

import numpy as np
import numpy.typing as npt
import polars as pl
import pyarrow as pa
import pyarrow.compute as pc

from sprinter_contracts.common import TimeBucket
from sprinter_contracts.line_delay_model import (
    LEVEL_HAS_BUCKET,
    LEVEL_HAS_STOP,
    LINE_BIN_EDGES_S,
    LINE_DELAY_METADATA_KEY,
    LINE_MODES,
    LineDelayLevel,
    LineDelayModel,
    bin_column,
    line_delay_table,
)
from sprinter_data.arrow_ipc import read_checked_ipc, read_regular_file
from sprinter_data.snapshot.arrow_io import arrow_schema, check_not_null, release_arrow_memory
from sprinter_engine.columns import StringColumn
from sprinter_engine.risk.line import LineDelayColumns

MAX_LINE_MODEL_BYTES: Final = 128 * 1024 * 1024
"""A larger file is refused. A model of a synthetic national network (2,500 lines, 347,130
entries) is 49 MB."""
MAX_LINE_MODEL_ROWS: Final = 1_500_000
"""A file with more entries is refused, counted from the batches' metadata before any is
decoded (about 4 times the synthetic national model)."""
MAX_LINE_MODEL_BATCHES: Final = 64
"""A file with more record batches is refused (the writer writes one)."""
STALE_TMP_S: Final = 3600
"""``write_line_model`` removes its own temporary files older than this: a write takes about a
second, so such a file is left over from a writer that was killed."""
MAX_KEY_PART: Final = 128
"""Longest line or stop id, in UTF-8 bytes."""
BUCKETS: Final[tuple[TimeBucket, ...]] = ("weekday-peak", "weekday-offpeak", "weekend")


class LineModelError(ValueError):
    """The line delay model file, or the model to write, violates the contract."""


def _all(values: Any) -> bool:
    """Every value true (nulls skipped); True for no values."""
    return bool(pc.all(values, min_count=0).as_py())


def _any(values: Any) -> bool:
    """Some value true (nulls skipped); False for no values."""
    return bool(pc.any(values, min_count=0).as_py())


def _checked_columns(header: LineDelayModel, table: pa.Table) -> LineDelayColumns:
    """Every value of ``table`` checked against the contract; the engine's columns."""
    spec = line_delay_table(len(header.bin_edges_s) - 1)
    if not table.schema.equals(arrow_schema(spec), check_metadata=False):
        raise LineModelError("schema does not match the contract")
    if table.num_rows != header.entries:
        raise LineModelError("the header's entry count differs from the table's rows")
    if table.num_rows > MAX_LINE_MODEL_ROWS:
        raise LineModelError("too many rows")
    try:
        table.validate(full=True)
        check_not_null(spec, table)
    except (pa.ArrowException, ValueError) as exc:
        raise LineModelError(str(exc)) from None
    level, mode = table.column("level"), table.column("mode")
    line, stop, bucket = table.column("line"), table.column("stop"), table.column("bucket")
    if not _all(pc.is_in(level, pa.array([str(v) for v in LineDelayLevel]))):
        raise LineModelError("unknown level")
    if not _all(pc.is_in(mode, pa.array(list(LINE_MODES)))):
        raise LineModelError("unknown mode")
    if not _all(pc.is_in(pc.fill_null(bucket, BUCKETS[0]), pa.array(BUCKETS))):
        raise LineModelError("unknown bucket")
    with_stop = pa.array([str(v) for v, has in LEVEL_HAS_STOP.items() if has])
    with_bucket = pa.array([str(v) for v, has in LEVEL_HAS_BUCKET.items() if has])
    if not _all(pc.equal(pc.is_in(level, with_stop), pc.is_valid(stop))):
        raise LineModelError("a stop is given exactly at the levels with a stop")
    if not _all(pc.equal(pc.is_in(level, with_bucket), pc.is_valid(bucket))):
        raise LineModelError("a bucket is given exactly at the levels with a bucket")
    for name, column in (("line", line), ("stop", stop)):
        lengths = pc.binary_length(column)
        if _any(pc.or_(pc.less(lengths, 1), pc.greater(lengths, MAX_KEY_PART))):
            raise LineModelError(f"{name} must hold 1 to {MAX_KEY_PART} bytes")
        if _any(pc.match_substring(column, "|")):
            raise LineModelError(f"{name} must not contain '|'")
    bins = len(header.bin_edges_s) - 1
    n = np.asarray(table.column("n").to_numpy(), dtype=np.int64)
    counts: npt.NDArray[np.int32] = np.empty((table.num_rows, bins), dtype=np.int32)
    for i in range(bins):
        counts[:, i] = table.column(bin_column(i)).to_numpy()
    if np.any(counts < 0):
        raise LineModelError("a count is negative")
    if np.any(counts.sum(axis=1, dtype=np.int64) != n):
        raise LineModelError("the counts of an entry must sum to n")
    if np.any(n < header.min_samples):
        raise LineModelError("an entry holds fewer than min_samples arrivals")
    key = pc.binary_join_element_wise(
        level, mode, line, pc.fill_null(stop, ""), pc.fill_null(bucket, ""), "|"
    )
    try:
        keys = StringColumn.from_sorted_arrow(key)
    except ValueError:
        raise LineModelError("the entries are not sorted by key, each key once") from None
    return LineDelayColumns(
        built_at=header.built_at,
        bin_edges_s=tuple(header.bin_edges_s),
        key=keys,
        n=n,
        counts=counts,
    )


def line_model_table(header: LineDelayModel, entries: pl.DataFrame) -> pa.Table:
    """``entries`` (the contract's columns) as the file's table: sorted by key, with the header
    in the schema metadata. Raises ``LineModelError`` when the result violates the contract."""
    spec = line_delay_table(len(header.bin_edges_s) - 1)
    names = [c.name for c in spec.columns]
    if sorted(entries.columns) != sorted(names):
        raise LineModelError("entries need exactly the contract's columns")
    ordered = (
        entries.with_columns(
            _key=pl.concat_str(
                [
                    pl.col("level"),
                    pl.col("mode"),
                    pl.col("line"),
                    pl.col("stop").fill_null(""),
                    pl.col("bucket").fill_null(""),
                ],
                separator="|",
            )
        )
        .sort("_key")
        .select(names)
    )
    schema = arrow_schema(spec)
    arrays = [ordered.get_column(f.name).to_arrow().cast(f.type) for f in schema]
    stamped = schema.with_metadata({LINE_DELAY_METADATA_KEY: header.model_dump_json()})
    table = pa.Table.from_arrays(arrays, schema=stamped)
    _checked_columns(header, table)
    return table


def remove_stale_temporary_files(path: Path, *, older_than_s: float = STALE_TMP_S) -> list[Path]:
    """Remove ``path``'s own temporary files (``.<name>-*.tmp`` next to it) whose last change
    lies more than ``older_than_s`` ago; a younger one may belong to a writer at work."""
    removed: list[Path] = []
    cutoff = time.time() - older_than_s
    for tmp in path.parent.glob(f".{path.name}-*.tmp"):
        try:
            if tmp.is_file() and tmp.stat().st_mtime < cutoff:
                tmp.unlink()
                removed.append(tmp)
        except OSError:  # another writer finished or removed it meanwhile, or not ours to remove
            continue
    return removed


def write_line_model(path: Path, header: LineDelayModel, entries: pl.DataFrame) -> None:
    """Write the model to ``path`` atomically: a uniquely named temporary file in the same
    directory (``.<name>-*.tmp``, readable by all like the other model files), renamed over it.
    Two writers never share a temporary file; the last rename wins. Only a model with the bins
    ``LINE_BIN_EDGES_S`` is written (the reader accepts no other)."""
    if tuple(header.bin_edges_s) != LINE_BIN_EDGES_S:
        raise LineModelError("the bin edges are not LINE_BIN_EDGES_S")
    table = line_model_table(header, entries)
    sink = pa.BufferOutputStream()
    with pa.ipc.new_file(sink, table.schema) as writer:
        writer.write_table(table, max_chunksize=max(1, table.num_rows))
    path.parent.mkdir(parents=True, exist_ok=True)
    remove_stale_temporary_files(path)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}-", suffix=".tmp")
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(sink.getvalue().to_pybytes())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _read_bounded(path: Path) -> bytes:
    """The file's bytes (``sprinter_data.arrow_ipc.read_regular_file``): a regular file only,
    at most ``MAX_LINE_MODEL_BYTES``."""
    return read_regular_file(path, MAX_LINE_MODEL_BYTES, LineModelError, "line delay model file")


def _schema_header(schema: pa.Schema) -> LineDelayModel:
    """The header from the footer's schema metadata, and the schema checked against the
    contract's table for the header's bins."""
    raw = (schema.metadata or {}).get(LINE_DELAY_METADATA_KEY.encode())
    if raw is None:
        raise LineModelError("no line delay model header")
    try:
        header = LineDelayModel.model_validate_json(raw)
    except ValueError:
        raise LineModelError("invalid line delay model header") from None
    if not schema.equals(
        arrow_schema(line_delay_table(len(header.bin_edges_s) - 1)), check_metadata=False
    ):
        raise LineModelError("schema does not match the contract")
    return header


def line_model_from_bytes(data: bytes) -> tuple[LineDelayModel, LineDelayColumns]:
    """The model in ``data`` (a model file's bytes) as the engine's columns; raises
    ``LineModelError`` for a file the module's checks refuse."""
    header, table = read_checked_ipc(
        data,
        schema_check=_schema_header,
        max_batches=MAX_LINE_MODEL_BATCHES,
        max_rows=MAX_LINE_MODEL_ROWS,
        error=LineModelError,
    )
    if tuple(header.bin_edges_s) != LINE_BIN_EDGES_S:
        raise LineModelError("the bin edges are not LINE_BIN_EDGES_S")
    return header, _checked_columns(header, table)


def read_line_model(path: Path) -> tuple[LineDelayModel, LineDelayColumns]:
    """The model file at ``path`` (``OSError`` when it cannot be read, ``LineModelError`` when
    it violates the contract)."""
    try:
        return line_model_from_bytes(_read_bounded(path))
    finally:
        release_arrow_memory()


def read_line_entries(path: Path) -> tuple[LineDelayModel, pl.DataFrame]:
    """The model file at ``path``, checked as ``read_line_model`` checks it, as a header and a
    data frame of its entries (tools and tests)."""
    data = _read_bounded(path)
    header, _ = line_model_from_bytes(data)
    table = pa.ipc.open_file(pa.BufferReader(pa.py_buffer(data))).read_all()  # checked above
    frame = pl.from_arrow(table)
    if not isinstance(frame, pl.DataFrame):  # a table always gives a data frame
        raise LineModelError("not a table")
    return header, frame
