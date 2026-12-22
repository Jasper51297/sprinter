"""The engine host loads the metro, tram and bus delay model next to the rail model and picks up
a new file (decision R5); a missing or refused file means no line model."""

from __future__ import annotations

import logging
import os
from pathlib import Path

import polars as pl
import pyarrow as pa
import pytest

from api_helpers import SAMPLE, SAMPLE_ID, install_snapshot
from sprinter_api.engine_host import EngineHost, HostOptions
from sprinter_data.delays.line_file import line_model_table, write_line_model
from sprinter_data.settings import DataPaths
from test_line_delays import small_model


def reload(host: EngineHost) -> None:
    assert host.check(force=True)
    host.wait_idle(60)
    assert host.state == "ready"


def bump(path: Path, step: int) -> None:
    """A modification time no earlier write had (coarse file system clocks)."""
    stamp = 1_700_000_000_000_000_000 + step * 1_000_000_000
    os.utime(path, ns=(stamp, stamp))


def test_the_line_model_is_loaded_and_a_changed_file_is_picked_up(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="sprinter.engine")
    install_snapshot(tmp_path, SAMPLE, SAMPLE_ID)
    paths = DataPaths(tmp_path)
    host = EngineHost(paths, HostOptions(), warmup=lambda loaded: None)
    try:
        reload(host)
        first = host.loaded()
        assert first is not None and first.line_delays is None
        assert first.engine.risk.lines is None
        assert "no line delay model" in caplog.text
        assert host.check(force=True) is False  # nothing changed

        header, entries = small_model()
        write_line_model(paths.line_delay_model, header, entries)
        bump(paths.line_delay_model, 1)
        reload(host)
        loaded = host.loaded()
        assert loaded is not None and loaded.line_delays is not None
        assert len(loaded.line_delays.columns) == 4
        assert loaded.engine.risk.lines is loaded.line_delays  # shared, built once
        assert host.check(force=True) is False

        fewer = entries.filter(pl.col("level") != "line_bucket")
        write_line_model(
            paths.line_delay_model, header.model_copy(update={"entries": fewer.height}), fewer
        )
        bump(paths.line_delay_model, 2)
        reload(host)
        changed = host.loaded()
        assert changed is not None and changed.line_delays is not None
        assert len(changed.line_delays.columns) == 3

        # A file the reader refuses: no line model, the timetable stays in service.
        caplog.clear()
        paths.line_delay_model.write_bytes(b"not arrow")
        bump(paths.line_delay_model, 3)
        reload(host)
        refused = host.loaded()
        assert refused is not None and refused.line_delays is None
        assert "line delay model not loaded (LineModelError)" in caplog.text
        assert "not a valid Arrow IPC file" not in caplog.text  # the kind only, no details

        # Bin edges beyond any delay (and beyond a float): refused, the timetable in service.
        caplog.clear()
        wide = header.model_copy(update={"bin_edges_s": [-(10**400), *range(1, 19), 10**400]})
        table = line_model_table(wide, entries)
        sink = pa.BufferOutputStream()
        with pa.ipc.new_file(sink, table.schema) as writer:
            writer.write_table(table)
        paths.line_delay_model.write_bytes(sink.getvalue().to_pybytes())
        bump(paths.line_delay_model, 4)
        reload(host)
        edges = host.loaded()
        assert edges is not None and edges.line_delays is None
        assert "line delay model not loaded (LineModelError)" in caplog.text

        paths.line_delay_model.unlink()
        reload(host)
        gone = host.loaded()
        assert gone is not None and gone.line_delays is None
    finally:
        host.stop()


def test_a_model_the_index_cannot_hold_means_no_line_model(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Any failure while indexing the model, not only a refused file, leaves the engine loaded
    without a line model."""
    from sprinter_api import engine_host

    def broken(*args: object, **kwargs: object) -> None:
        raise OverflowError("cannot convert float infinity to integer")

    monkeypatch.setattr(engine_host, "LineDelayIndex", broken)
    install_snapshot(tmp_path, SAMPLE, SAMPLE_ID)
    paths = DataPaths(tmp_path)
    header, entries = small_model()
    write_line_model(paths.line_delay_model, header, entries)
    host = EngineHost(paths, HostOptions(), warmup=lambda loaded: None)
    try:
        reload(host)
        loaded = host.loaded()
        assert loaded is not None and loaded.line_delays is None
        assert "line delay model not loaded (OverflowError)" in caplog.text
        assert "infinity" not in caplog.text
    finally:
        host.stop()
