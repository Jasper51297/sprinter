"""Columns of strings in numpy arrays, and lookups in a column sorted by its values.

The snapshot keeps its per-trip strings here instead of one Python ``str`` per row: a
``StringColumn`` holds each distinct value once, as UTF-8 bytes in one array, and a code per row.
Strings compare as their UTF-8 bytes, which orders them by code point, as Python orders ``str``.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import numpy.typing as npt
from numba import njit

I32 = npt.NDArray[np.int32]
I64 = npt.NDArray[np.int64]
U8 = npt.NDArray[np.uint8]


def readonly(a: Any, dtype: Any) -> Any:
    """``a`` as a read-only array of ``dtype`` (copied only when the type differs)."""
    out = np.asarray(a, dtype=dtype)
    if out.flags.writeable:
        out.flags.writeable = False
    return out


@dataclass(frozen=True, slots=True, eq=False)
class StringColumn:
    """A column of strings, dictionary-encoded. Row ``i`` is the distinct value ``codes[i]``, or
    None when ``codes[i]`` is -1. Distinct value ``k`` is the UTF-8 text
    ``data[offsets[k]:offsets[k + 1]]``. The arrays are read-only."""

    codes: I32
    offsets: I64
    data: U8

    def __post_init__(self) -> None:
        object.__setattr__(self, "codes", readonly(self.codes, np.int32))
        object.__setattr__(self, "offsets", readonly(self.offsets, np.int64))
        object.__setattr__(self, "data", readonly(self.data, np.uint8))

    def __len__(self) -> int:
        return len(self.codes)

    def __getitem__(self, row: int) -> str | None:
        code = int(self.codes[row])
        return None if code < 0 else self.value(code)

    def value(self, code: int) -> str:
        """Distinct value ``code``."""
        return self.data[self.offsets[code] : self.offsets[code + 1]].tobytes().decode()

    @property
    def nbytes(self) -> int:
        return int(self.codes.nbytes + self.offsets.nbytes + self.data.nbytes)

    @classmethod
    def of(cls, values: Iterable[str | None]) -> StringColumn:
        """A column of ``values``; distinct values numbered in order of first appearance."""
        index: dict[str, int] = {}
        codes: list[int] = []
        for v in values:
            if v is None:
                codes.append(-1)
            else:
                codes.append(index.setdefault(v, len(index)))
        encoded = [v.encode() for v in index]
        offsets = np.zeros(len(encoded) + 1, dtype=np.int64)
        np.cumsum([len(b) for b in encoded], out=offsets[1:])
        data = np.frombuffer(b"".join(encoded), dtype=np.uint8)
        return cls(np.array(codes, dtype=np.int32), offsets, data)

    @classmethod
    def from_arrow(cls, column: Any) -> StringColumn:
        """From an Arrow string column (``pyarrow.ChunkedArray`` or ``Array``), without one
        Python object per row: Arrow's dictionary encoding (distinct values in order of first
        appearance) copied into numpy arrays."""
        array = column.combine_chunks() if hasattr(column, "combine_chunks") else column
        encoded = array.dictionary_encode()
        codes = np.asarray(encoded.indices.fill_null(-1).to_numpy(), dtype=np.int32)
        values = encoded.dictionary
        n = len(values)
        if n == 0:
            return cls(codes.copy(), np.zeros(1, dtype=np.int64), np.zeros(0, dtype=np.uint8))
        buffers = values.buffers()
        raw_offsets = np.frombuffer(buffers[1], dtype=np.int32)
        offsets: I64 = raw_offsets[values.offset : values.offset + n + 1].astype(np.int64)
        start, end = int(offsets[0]), int(offsets[-1])
        data: U8 = (
            np.frombuffer(buffers[2], dtype=np.uint8)[start:end].copy()
            if end > start
            else np.zeros(0, dtype=np.uint8)
        )
        return cls(codes.copy(), offsets - start, data)

    @classmethod
    def from_sorted_arrow(cls, column: Any) -> StringColumn:
        """From an Arrow string column (``pyarrow.ChunkedArray`` or ``Array``) whose values are
        strictly increasing (so distinct) and never null: row ``i`` is distinct value ``i``,
        copied from Arrow's buffers without a dictionary. Raises ``ValueError`` otherwise."""
        array = column.combine_chunks() if hasattr(column, "combine_chunks") else column
        n = len(array)
        if array.null_count:
            raise ValueError("a sorted string column has no nulls")
        codes = np.arange(n, dtype=np.int32)
        if n == 0:
            return cls(codes, np.zeros(1, dtype=np.int64), np.zeros(0, dtype=np.uint8))
        buffers = array.buffers()
        raw_offsets = np.frombuffer(buffers[1], dtype=np.int32)
        offsets: I64 = raw_offsets[array.offset : array.offset + n + 1].astype(np.int64)
        start, end = int(offsets[0]), int(offsets[-1])
        data: U8 = (
            np.frombuffer(buffers[2], dtype=np.uint8)[start:end].copy()
            if end > start
            else np.zeros(0, dtype=np.uint8)
        )
        out = cls(codes, offsets - start, data)
        if not _is_sorted(out.codes, out.offsets, out.data):
            raise ValueError("the values are not strictly increasing")
        return out


def _has_utf8(value: str) -> bool:
    try:
        value.encode()
    except UnicodeEncodeError:
        return False
    return True


def encode_all(values: Sequence[str]) -> tuple[I64, U8]:
    """``values`` as UTF-8 bytes in one array, with ``len(values) + 1`` offsets."""
    encoded = [v.encode() for v in values]
    offsets = np.zeros(len(encoded) + 1, dtype=np.int64)
    np.cumsum([len(b) for b in encoded], out=offsets[1:])
    return offsets, np.frombuffer(b"".join(encoded), dtype=np.uint8)


@njit(cache=False, nogil=True)
def _compare(data: U8, a0: int, a1: int, q_data: U8, b0: int, b1: int) -> int:
    """-1, 0 or 1 as bytes ``data[a0:a1]`` sort before, equal or after ``q_data[b0:b1]``."""
    n = min(a1 - a0, b1 - b0)
    for i in range(n):
        x = data[a0 + i]
        y = q_data[b0 + i]
        if x != y:
            return -1 if x < y else 1
    la = a1 - a0
    lb = b1 - b0
    return 0 if la == lb else (-1 if la < lb else 1)


@njit(cache=False, nogil=True)
def _is_sorted(codes: I32, offsets: I64, data: U8) -> bool:
    """True when every row's value sorts after the previous row's (so values are distinct);
    no row may be null."""
    for r in range(len(codes)):
        if codes[r] < 0:
            return False
        if r > 0:
            a, b = codes[r - 1], codes[r]
            if _compare(data, offsets[a], offsets[a + 1], data, offsets[b], offsets[b + 1]) >= 0:
                return False
    return True


@njit(cache=False, nogil=True)
def _find_sorted(codes: I32, offsets: I64, data: U8, order: I32, q_offsets: I64, q_data: U8) -> I32:
    """Per query string, the row whose value equals it (-1 when none); of several such rows the
    last in ``order``. ``order`` lists the rows in ascending order of their values (equal values
    in row order)."""
    n = len(order)
    out = np.full(len(q_offsets) - 1, -1, dtype=np.int32)
    for j in range(len(q_offsets) - 1):
        b0, b1 = q_offsets[j], q_offsets[j + 1]
        lo, hi = 0, n
        while lo < hi:  # the first position whose value sorts after the query
            mid = (lo + hi) // 2
            k = codes[order[mid]]
            if _compare(data, offsets[k], offsets[k + 1], q_data, b0, b1) <= 0:
                lo = mid + 1
            else:
                hi = mid
        if lo > 0:
            k = codes[order[lo - 1]]
            if _compare(data, offsets[k], offsets[k + 1], q_data, b0, b1) == 0:
                out[j] = order[lo - 1]
    return out


class SortedIndex:
    """Lookups of a row by its value in a column of strings, as a dict from value to row built
    in row order would answer them (of equal values the last row wins; null rows are never
    found). The rows' order by value is computed once: the identity when the column is sorted
    already (the snapshot's trips table is sorted by trip id), else by a stable sort in
    Python."""

    __slots__ = ("_column", "_order")

    def __init__(self, column: StringColumn) -> None:
        self._column = column
        c = column
        if _is_sorted(c.codes, c.offsets, c.data):
            order = np.arange(len(c), dtype=np.int32)
        else:
            rows = [r for r in range(len(c)) if c.codes[r] >= 0]
            rows.sort(
                key=lambda r: c.data[c.offsets[c.codes[r]] : c.offsets[c.codes[r] + 1]].tobytes()
            )
            order = np.array(rows, dtype=np.int32)
        order.flags.writeable = False
        self._order = order

    def find(self, values: Sequence[str]) -> I32:
        """Per value, its row (-1 when the column does not hold it, as for a string that has no
        UTF-8 form, such as one with a lone surrogate)."""
        try:
            offsets, data = encode_all(values)
        except UnicodeEncodeError:
            encodable = np.array([_has_utf8(v) for v in values], dtype=bool)
            found = np.full(len(values), -1, dtype=np.int32)
            found[encodable] = self.find([v for v, ok in zip(values, encodable, strict=True) if ok])
            return found
        return self.find_encoded(offsets, data)

    def find_encoded(self, offsets: I64, data: U8) -> I32:
        """``find`` for values given as UTF-8 bytes in one array with offsets."""
        c = self._column
        return _find_sorted(c.codes, c.offsets, c.data, self._order, offsets, data)

    def get(self, value: str) -> int | None:
        row = int(self.find((value,))[0])
        return None if row < 0 else row
