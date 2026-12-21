"""Snapshot writer/reader: contract enforcement and the committed contract sample."""

from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from sprinter_data.snapshot import arrow_io, sample

REPO = Path(__file__).resolve().parents[2]
COMMITTED_SAMPLE = REPO / "data" / "fixtures" / "snapshots" / "contract-sample"


def _write(tmp_path: Path, columns: dict[str, dict[str, list[Any]]]) -> None:
    arrow_io.write_snapshot(
        tmp_path,
        snapshot_id="t",
        created_at=0,
        service_dates=["20261211"],
        valid_from=0,
        valid_to=10**10 // 10,
        source=arrow_io.SnapshotSource(name="t", sha256="0" * 64),
        modes=sample.load_mode_config(REPO / "config" / "modes.yaml"),
        attribution=["t"],
        columns=columns,
    )


def test_committed_sample_is_reproducible(tmp_path: Path) -> None:
    sample.write_sample(tmp_path)
    for path in sorted(COMMITTED_SAMPLE.iterdir()):
        assert (tmp_path / path.name).read_bytes() == path.read_bytes(), (
            f"{path.name} differs: run `make codegen` to regenerate the contract sample"
        )


def test_committed_sample_reads_back() -> None:
    manifest, tables = arrow_io.read_snapshot(COMMITTED_SAMPLE)
    assert manifest.snapshot_id == "contract-sample-v1"
    assert tables["platforms"].column("code").to_pylist()[1] is None  # metro: no code
    expected = json.loads((COMMITTED_SAMPLE / "expected.json").read_text())
    assert {name: tables[name].num_rows for name in expected["row_counts"]} == expected[
        "row_counts"
    ]
    read = {
        "platform_codes": ("platforms", "code"),
        "standard_change_s": ("complexes", "standard_change_s"),
        "train_numbers": ("trips", "train_number"),
        "event_arrivals": ("stop_events", "arrival"),
        "event_departures": ("stop_events", "departure"),
        "change_rule_from_trip": ("change_rules", "from_trip_idx"),
    }
    for key, (table, column) in read.items():
        assert tables[table].column(column).to_pylist() == expected[key], key


def test_sample_cli(tmp_path: Path) -> None:
    assert sample.main(["--out", str(tmp_path / "s")]) == 0
    assert (tmp_path / "s" / "manifest.json").exists()


@pytest.fixture
def cols() -> dict[str, dict[str, list[Any]]]:
    return copy.deepcopy(sample.build_columns())


def test_rejects_missing_table(tmp_path: Path, cols: dict[str, Any]) -> None:
    del cols["routes"]
    with pytest.raises(arrow_io.SnapshotError, match="exactly the tables"):
        _write(tmp_path, cols)


def test_rejects_wrong_columns(tmp_path: Path, cols: dict[str, Any]) -> None:
    cols["routes"]["colour"] = ["red", "blue"]
    with pytest.raises(arrow_io.SnapshotError, match="do not match contract"):
        _write(tmp_path, cols)


def test_rejects_ragged_columns(tmp_path: Path, cols: dict[str, Any]) -> None:
    cols["routes"]["mode"].append("rail")
    with pytest.raises(arrow_io.SnapshotError, match="different lengths"):
        _write(tmp_path, cols)


def test_rejects_null_in_non_nullable(tmp_path: Path, cols: dict[str, Any]) -> None:
    cols["routes"]["mode"][0] = None
    with pytest.raises(arrow_io.SnapshotError, match="non-nullable"):
        _write(tmp_path, cols)


def test_rejects_type_overflow(tmp_path: Path, cols: dict[str, Any]) -> None:
    cols["stop_events"]["pickup"][0] = 300  # uint8
    with pytest.raises(arrow_io.SnapshotError, match="stop_events"):
        _write(tmp_path, cols)


def test_rejects_unsorted(tmp_path: Path, cols: dict[str, Any]) -> None:
    cols["routes"]["route_id"].reverse()
    with pytest.raises(arrow_io.SnapshotError, match="not sorted"):
        _write(tmp_path, cols)


def test_rejects_unsorted_numeric_keys(tmp_path: Path, cols: dict[str, Any]) -> None:
    seq = cols["stop_events"]["seq"]
    seq[0], seq[1] = seq[1], seq[0]
    with pytest.raises(arrow_io.SnapshotError, match=r"stop_events: not sorted .* at row 1$"):
        _write(tmp_path, cols)


def test_rejects_index_out_of_range(tmp_path: Path, cols: dict[str, Any]) -> None:
    cols["platforms"]["complex_idx"][0] = 99
    with pytest.raises(arrow_io.SnapshotError, match="out of range"):
        _write(tmp_path, cols)


def test_minus_one_allowed_only_where_documented(tmp_path: Path, cols: dict[str, Any]) -> None:
    cols["change_rules"]["to_platform_idx"][0] = -1
    with pytest.raises(arrow_io.SnapshotError, match="out of range"):
        _write(tmp_path, cols)


def test_rejects_trip_event_mismatch(tmp_path: Path, cols: dict[str, Any]) -> None:
    cols["trips"]["first_event"][1] = 3
    with pytest.raises(arrow_io.SnapshotError, match="do not match stop_events"):
        _write(tmp_path, cols)


def test_rejects_single_stop_trip(tmp_path: Path, cols: dict[str, Any]) -> None:
    cols["trips"]["event_count"][2] = 1
    with pytest.raises(arrow_io.SnapshotError, match="at least 2"):
        _write(tmp_path, cols)


def test_rejects_departure_before_arrival(tmp_path: Path, cols: dict[str, Any]) -> None:
    ev = cols["stop_events"]
    ev["departure"][0] = ev["arrival"][0] - 60
    with pytest.raises(arrow_io.SnapshotError, match="departure before arrival"):
        _write(tmp_path, cols)


def test_rejects_time_travel(tmp_path: Path, cols: dict[str, Any]) -> None:
    ev = cols["stop_events"]
    ev["arrival"][1] = ev["departure"][0] - 60
    ev["departure"][1] = ev["arrival"][1]
    with pytest.raises(arrow_io.SnapshotError, match="before previous departure"):
        _write(tmp_path, cols)


def test_rejects_orphan_events(tmp_path: Path, cols: dict[str, Any]) -> None:
    for values in cols["stop_events"].values():
        values.append(values[-1])
    cols["stop_events"]["seq"][-1] = 3
    with pytest.raises(arrow_io.SnapshotError, match="belong to no trip"):
        _write(tmp_path, cols)


def test_reader_detects_tampering(tmp_path: Path) -> None:
    target = tmp_path / "s"
    shutil.copytree(COMMITTED_SAMPLE, target)
    data = bytearray((target / "routes.arrow").read_bytes())
    data[-20] ^= 0xFF
    (target / "routes.arrow").write_bytes(bytes(data))
    with pytest.raises(arrow_io.SnapshotError, match="sha256"):
        arrow_io.read_snapshot(target)


def test_reader_detects_schema_drift(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "s"
    shutil.copytree(COMMITTED_SAMPLE, target)
    spec = arrow_io.SPECS["routes"]
    drifted = spec.model_copy(
        update={
            "columns": [
                c.model_copy(update={"nullable": True}) if c.name == "mode" else c
                for c in spec.columns
            ]
        }
    )
    monkeypatch.setitem(arrow_io.SPECS, "routes", drifted)
    with pytest.raises(arrow_io.SnapshotError, match="schema does not match"):
        arrow_io.read_snapshot(target)


def test_other_names_read_back_and_an_older_snapshot_without_them_loads(tmp_path: Path) -> None:
    """Decision D31: ``complex_names`` gives complexes their other names; a snapshot written
    before the table existed still loads, with none."""
    from sprinter_engine.snapshot import snapshot_from_tables

    expected = json.loads((COMMITTED_SAMPLE / "expected.json").read_text())
    snap = snapshot_from_tables(*arrow_io.read_snapshot(COMMITTED_SAMPLE))
    assert {c.id: list(c.other_names) for c in snap.complexes} == expected["other_names"]

    older = tmp_path / "older"
    shutil.copytree(COMMITTED_SAMPLE, older)
    (older / "complex_names.arrow").unlink()
    manifest = json.loads((older / "manifest.json").read_text())
    manifest["files"] = [f for f in manifest["files"] if f["table"] != "complex_names"]
    (older / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    snap = snapshot_from_tables(*arrow_io.read_snapshot(older))
    assert all(c.other_names == () for c in snap.complexes)


def test_rejects_other_name_of_an_unknown_complex(tmp_path: Path, cols: dict[str, Any]) -> None:
    cols["complex_names"]["complex_idx"][0] = 99
    with pytest.raises(arrow_io.SnapshotError, match=r"complex_names\.complex_idx"):
        _write(tmp_path, cols)


def _with_null(target: Path, table: str, column: str) -> None:
    """Rewrite one Arrow file of a snapshot with a null in ``column`` (row 0), keeping the
    contract's schema, and record the new file in the manifest, as a crafted file would be."""
    import pyarrow as pa

    path = target / f"{table}.arrow"
    t = pa.ipc.open_file(pa.BufferReader(path.read_bytes())).read_all()
    values = t.column(column).to_pylist()
    values[0] = None
    i = t.schema.get_field_index(column)
    t = pa.Table.from_arrays(
        [pa.array(values, type=t.schema.field(column).type) if k == i else t.column(k)
         for k in range(t.num_columns)],
        schema=t.schema,
    )  # fmt: skip
    sink = pa.BufferOutputStream()
    with pa.ipc.new_file(sink, t.schema) as writer:
        writer.write_table(t)
    data = sink.getvalue().to_pybytes()
    path.write_bytes(data)
    manifest = json.loads((target / "manifest.json").read_text())
    for f in manifest["files"]:
        if f["table"] == table:
            f["sha256"], f["bytes"] = arrow_io._sha256(data), len(data)
    (target / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


@pytest.mark.parametrize(
    ("table", "column"),
    [("complex_names", "name"), ("complexes", "name"), ("platforms", "platform_id")],
)
def test_reader_rejects_a_null_in_a_non_nullable_column(
    tmp_path: Path, table: str, column: str
) -> None:
    """Arrow keeps nullability in the schema without enforcing it on the data, so the reader
    counts nulls in every non-nullable column itself."""
    target = tmp_path / "s"
    shutil.copytree(COMMITTED_SAMPLE, target)
    _with_null(target, table, column)
    with pytest.raises(arrow_io.SnapshotError, match=rf"{table}\.{column}: null"):
        arrow_io.read_snapshot(target)


def test_writer_checks_nulls_in_the_arrow_table_too() -> None:
    import pyarrow as pa

    spec = arrow_io.SPECS["complex_names"]
    table = pa.Table.from_arrays(
        [pa.array([0], type=pa.int32()), pa.array([None], type=pa.string())],
        schema=arrow_io.arrow_schema(spec),
    )
    with pytest.raises(arrow_io.SnapshotError, match=r"complex_names\.name: null"):
        arrow_io.check_not_null(spec, table)


def _as_arrow(values: list[Any]) -> Any:
    """A plain column as the builder hands it over: Arrow from polars (large strings, 64-bit
    integers), null strings keeping characters in their slot."""
    import polars as pl

    series = pl.Series(values, strict=False)
    if series.dtype == pl.String:
        # A null slot that keeps its characters, as ``pl.when(...).then(...)`` leaves it.
        filled = series.fill_null("x" * 7)
        return pl.select(pl.when(series.is_not_null()).then(filled)).to_series().to_arrow()
    return series.to_arrow()


def test_arrow_columns_write_the_same_bytes_as_plain_values(
    tmp_path: Path, cols: dict[str, Any]
) -> None:
    """The builder passes large tables as Arrow arrays; the bytes written depend only on the
    values, not on how they arrive."""
    _write(tmp_path / "plain", cols)
    arrow = {t: {c: _as_arrow(v) for c, v in table.items()} for t, table in cols.items()}
    _write(tmp_path / "arrow", arrow)
    for path in sorted((tmp_path / "plain").glob("*.arrow")):
        assert (tmp_path / "arrow" / path.name).read_bytes() == path.read_bytes(), path.name


def test_rejects_an_arrow_column_out_of_its_type_range(
    tmp_path: Path, cols: dict[str, Any]
) -> None:
    import pyarrow as pa

    cols["stop_events"]["arrival"] = pa.array(
        [-1, *cols["stop_events"]["arrival"][1:]], type=pa.int64()
    )
    with pytest.raises(arrow_io.SnapshotError, match="stop_events"):
        _write(tmp_path, cols)


def test_rejects_unsorted_strings_by_code_point(tmp_path: Path, cols: dict[str, Any]) -> None:
    cols["routes"]["route_id"] = ["b", "aé"][: len(cols["routes"]["route_id"])]
    with pytest.raises(arrow_io.SnapshotError, match="not sorted by \\['route_id'\\] at row 1"):
        _write(tmp_path, cols)


def test_scattered_trip_rows_are_found_in_an_unsorted_table(cols: dict[str, Any]) -> None:
    """The reader does not check the sort order, so the reference check finds a trip's rows
    wherever they are: two rows of different trips swapped no longer match their spans."""
    import pyarrow as pa

    tables = {
        name: arrow_io.build_table(arrow_io.SPECS[name], columns) for name, columns in cols.items()
    }
    arrow_io.validate_references(arrow_io.SnapshotTables(tables))
    events = tables["stop_events"]
    trip = events.column("trip_idx").to_pylist()
    last = len(trip) - 1
    assert trip[0] != trip[last]
    order = [last, *range(1, last), 0]
    tables["stop_events"] = events.take(pa.array(order))
    with pytest.raises(arrow_io.SnapshotError, match="do not match stop_events"):
        arrow_io.validate_references(arrow_io.SnapshotTables(tables))
