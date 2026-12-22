"""Shared, safe GTFS zip reading (used by the subset tool and the snapshot builder).

Every column is read as a string: GTFS ids and platform codes are strings ("5a", "1-2") and
stop times can exceed 24:00:00, so nothing may be coerced to numbers or clock times here.
"""

from __future__ import annotations

import io
import shutil
import zipfile
from collections.abc import Sequence
from datetime import date
from pathlib import Path

import polars as pl

from .timeutil import parse_service_date

# Refuse absurd members (zip-bomb guard). stop_times.txt for all of NL is ~1.3 GB uncompressed.
MAX_MEMBER_BYTES = 6 * 1024**3
_WEEKDAY_COLUMNS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def _checked_info(zf: zipfile.ZipFile, name: str) -> zipfile.ZipInfo:
    info = zf.getinfo(name)
    if info.file_size > MAX_MEMBER_BYTES:
        raise ValueError(f"{name} is {info.file_size} bytes, above the safety limit")
    return info


def read_member(
    zf: zipfile.ZipFile, name: str, columns: Sequence[str] | None = None
) -> pl.DataFrame:
    """Read a (small) GTFS table into memory, all columns as strings; only ``columns`` when
    given (each must exist)."""
    with zf.open(_checked_info(zf, name)) as fh:
        return pl.read_csv(
            io.BytesIO(fh.read()),
            infer_schema=False,
            columns=None if columns is None else list(columns),
        )


def active_services(zf: zipfile.ZipFile, dates: list[date]) -> pl.DataFrame:
    """(service_id, date) rows for services running on the given dates (calendar + exceptions)."""
    wanted = {d.strftime("%Y%m%d") for d in dates}
    active: set[tuple[str, str]] = set()
    names = set(zf.namelist())

    if "calendar.txt" in names:
        cal = read_member(zf, "calendar.txt")
        for row in cal.iter_rows(named=True):
            start = parse_service_date(row["start_date"])
            end = parse_service_date(row["end_date"])
            for d in dates:
                if start <= d <= end and row[_WEEKDAY_COLUMNS[d.weekday()]] == "1":
                    active.add((row["service_id"], d.strftime("%Y%m%d")))

    if "calendar_dates.txt" in names:
        exc = read_member(zf, "calendar_dates.txt").filter(pl.col("date").is_in(wanted))
        for row in exc.iter_rows(named=True):
            key = (row["service_id"], row["date"])
            if row["exception_type"] == "1":
                active.add(key)
            elif row["exception_type"] == "2":
                active.discard(key)

    return pl.DataFrame(
        sorted(active), schema={"service_id": pl.String, "date": pl.String}, orient="row"
    )


def stream_stop_times(
    zf: zipfile.ZipFile,
    trip_ids: pl.Series,
    workdir: Path,
    columns: Sequence[str] | None = None,
) -> pl.DataFrame:
    """Stream stop_times.txt (too big for memory nationally) keeping rows of the given trips:
    every column, or only those of ``columns`` that the file has (in the file's order)."""
    info = _checked_info(zf, "stop_times.txt")
    extracted = workdir / "stop_times.txt"
    with zf.open(info) as src, extracted.open("wb") as dst:
        shutil.copyfileobj(src, dst, length=16 * 1024 * 1024)
    scan = pl.scan_csv(extracted, infer_schema=False)
    if columns is not None:
        wanted = set(columns)
        scan = scan.select([c for c in scan.collect_schema().names() if c in wanted])
    return scan.filter(pl.col("trip_id").is_in(trip_ids.implode())).collect()
