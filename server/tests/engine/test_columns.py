"""The snapshot's trips as columns: string columns, lookups by id, and ``TripTable``."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pyarrow as pa
import pytest

from sprinter_engine.columns import SortedIndex, StringColumn
from sprinter_engine.snapshot import SnapshotFormatError, check_trip_layout
from sprinter_engine.testing import network
from sprinter_engine.types import Trip, TripTable


def trip(i: int, trip_id: str, **over: object) -> Trip:
    values: dict[str, object] = {
        "id": trip_id, "gtfs_trip_id": trip_id.split("@")[0], "route_idx": i % 2,
        "service_date": "20261214", "train_number": None if i % 2 else str(100 + i),
        "realtime_trip_id": None, "headsign": "Één", "product": None,
        "first_event": 2 * i, "event_count": 2,
    }  # fmt: skip
    values.update(over)
    return Trip(**values)  # type: ignore[arg-type]


def test_string_columns_from_python_and_from_arrow_agree() -> None:
    values = ["b", None, "a", "b", "", "Zürich", None]
    from_py = StringColumn.of(values)
    from_arrow = StringColumn.from_arrow(
        pa.chunked_array([pa.array(values[:3]), pa.array(values[3:])])
    )
    for column in (from_py, from_arrow):
        assert [column[i] for i in range(len(column))] == values
        assert not column.codes.flags.writeable and not column.data.flags.writeable
        assert column.nbytes > 0
    empty = StringColumn.from_arrow(pa.array([None, None], type=pa.string()))
    assert [empty[0], empty[1]] == [None, None] and len(empty.offsets) == 1


def test_sorted_index_answers_as_a_dict_built_in_row_order() -> None:
    for values in (["a", "b", "c"], ["c", "a", "b", "a", None]):
        column = StringColumn.of(values)
        index = SortedIndex(column)
        expected = {v: i for i, v in enumerate(values) if v is not None}
        for v in ("a", "b", "c", "d", ""):
            assert index.get(v) == expected.get(v)
        assert index.find(["c", "zz", "a"]).tolist() == [
            expected.get("c", -1), -1, expected.get("a", -1),
        ]  # fmt: skip


def test_trip_table_rows_are_trips() -> None:
    trips = [trip(i, f"t{i}@20261214") for i in range(3)]
    table = TripTable.of(trips)
    assert len(table) == 3 and list(table) == trips
    assert table[-1] == trips[2] and table[1:] == tuple(trips[1:])
    with pytest.raises(IndexError):
        table[3]
    assert table.nbytes > 0 and not table.first_event.flags.writeable
    index = table.id_index
    assert index is table.id_index  # built once
    assert index["t1@20261214"] == 1 and index.get("nope") is None and index.get("nope", -1) == -1
    assert "t2@20261214" in index and "nope" not in index and 3 not in index
    with pytest.raises(KeyError):
        index["nope"]
    assert list(index) == [t.id for t in trips] and len(index) == 3
    assert index.find(["t2@20261214", "x"]).tolist() == [2, -1]
    # A string without a UTF-8 form (a lone surrogate, as JSON can carry) is no trip.
    lone = "t1@2026\ud800"
    assert index.get(lone) is None and lone not in index
    with pytest.raises(KeyError):
        index[lone]
    assert index.find([lone, "t1@20261214", "\udfff"]).tolist() == [-1, 1, -1]
    twice = TripTable.of([*trips, trip(3, "t0@20261214", first_event=6)])
    assert twice.id_index["t0@20261214"] == 3 and len(twice.id_index) == 3  # the last row wins


def test_snapshots_take_trips_as_a_sequence_and_check_their_layout() -> None:
    net = (
        network()
        .station("a", "A", ["1"])
        .station("b", "B", ["1"])
        .trip("X 1", [("a", "1", "08:00"), ("b", "1", "08:10")])
        .trip("X 2", [("a", "1", "09:00"), ("b", "1", "09:10")])
        .build()
    )
    snap = net.snapshot
    as_tuple = replace(snap, trips=tuple(snap.trips))
    assert isinstance(as_tuple.trips, TripTable) and list(as_tuple.trips) == list(snap.trips)
    check_trip_layout(snap.trips, snap.events.length)
    check_trip_layout(tuple(snap.trips), snap.events.length)
    with pytest.raises(SnapshotFormatError):
        check_trip_layout(TripTable.of(snap.trips[::-1]), snap.events.length)
    assert not snap.events.arrival.flags.writeable and snap.events.arrival.dtype == np.float64
