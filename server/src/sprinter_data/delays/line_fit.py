"""Fit the ``LineDelayModel`` (metro, tram and bus) from this server's realtime archive
(docs/risk-model.md, decision R5).

**Summaries, one service day at a time.** The archive (``sprinter_data.realtime.archive``) holds
change events of every trip in the ``tripUpdates`` feed, several per stop and day. A day's
events are read once, lazily and only the columns needed, and reduced to a small summary next
to them, ``<archive>/date=YYYY-MM-DD/line-delays-v2.parquet``: one row per (mode, line, stop,
time bucket) with the arrivals per bin. Per service date, realtime trip (its realtime and GTFS
trip ids) and stop (its ``stop_sequence`` and ``stop_id``):

- the arrival delay is the last one recorded (the event with the latest ``fetched_at`` that
  gives one): the feed's final value, which may be its last prediction rather than a measured
  arrival;
- the stop is left out when it is the trip's first stop (the lowest ``stop_sequence`` the archive
  holds for the trip that day: nobody arrives there), when its last event marks it skipped, when
  the last event of any of the trip's stops marks the trip cancelled, when it has no arrival
  delay, or when the delay lies outside −3,600…86,400 s (the overlay's bounds);
- the line is the first two parts of the trip's ``realtime_trip_id`` (``GVB:6:35032`` →
  ``GVB:6``) or, for a trip the feed sends without one (GVB metro), of the ``realtime_trip_id``
  that the GTFS feed gives its GTFS trip id; rail's ``IFF:`` ids are left out;
- the mode comes from the GTFS feed: the route of the line's trips, ``route_type`` 0 tram, 1
  metro, 3 bus; a line of another route type, of several, or not in the feed is left out, and so
  is a stop that is not in the feed's ``stops.txt``;
- the time bucket is the one of the last event's ``fetched_at`` in Europe/Amsterdam (weekday
  06:30–09:00 and 16:00–18:30 peak, other weekday times off-peak, Saturday and Sunday weekend).
  The archive holds no scheduled times; that a stop's last event comes about when the vehicle
  reaches it is an assumption, not checked against the feed.

The day's trips are read in ``SLICES`` parts (by a hash of their realtime and GTFS trip ids),
each summarised on its own, so no slice holds the whole day's events (memory measured in
``docs/deploy.md``). A summary is written again when a part of its day is newer than it.
``ensure_summaries`` writes the missing ones of a range of days, one day at a time.

**The fit** sums the summaries of the ``WINDOW_DAYS`` service days before the build date into
entries at four levels (line+stop+bucket, line+stop, line+bucket, line). A line gets entries
only when its first and last service day in the window span at least ``MIN_DAYS`` days (both
counted), and an entry only with at least ``MIN_SAMPLES`` arrivals. There is no entry across
lines or modes.

Usage:
    uv run python -m sprinter_data.delays.line_fit --archive DIR --feed ZIP --out FILE [--lock F]
    uv run python -m sprinter_data.delays.line_fit --summary --out FILE

A fit on a data directory's archive (``<data>/archive/realtime``) holds that directory's
heavy-job lock (``sprinter_data.heavy_lock``) while it summarises, fits and writes, so it never
runs next to the worker's nightly or monthly job; it says so when it has to wait.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import tempfile
import time
import zipfile
from collections.abc import Iterable, Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final
from zoneinfo import ZoneInfo

import polars as pl

from sprinter_contracts.line_delay_model import (
    LINE_BIN_EDGES_S,
    LINE_DELAY_FILE,
    LineDelayLevel,
    LineDelayModel,
    bin_column,
)
from sprinter_contracts.realtime import MAX_DELAY_S, MIN_DELAY_S
from sprinter_data.gtfs.reader import read_member
from sprinter_data.heavy_lock import HeavyJobLock
from sprinter_data.realtime.archive import SUMMARY_PREFIX, day_folder, day_parts
from sprinter_data.settings import REPO_ROOT, DataPaths
from sprinter_engine.risk.delay import MIN_SAMPLES

from .line_file import STALE_TMP_S, read_line_entries, write_line_model

BINS: Final = len(LINE_BIN_EDGES_S) - 1
BIN_COLUMNS: Final = [bin_column(i) for i in range(BINS)]
MIN_DAYS: Final = 28
WINDOW_DAYS: Final = 56
SUMMARY_VERSION: Final = 2
"""Part of a summary's file name: a summary of another version is written again (and the old
file removed), so the version changes with the bins or the summary's meaning."""
SUMMARY_NAME: Final = f"{SUMMARY_PREFIX}-v{SUMMARY_VERSION}.parquet"
SOURCE: Final = "this server's realtime archive (OVapi GTFS-RT)"
FEED: Final = "tripUpdates"
ROUTE_TYPE_MODES: Final = {"0": "tram", "1": "metro", "3": "bus"}
AMS: Final = ZoneInfo("Europe/Amsterdam")
PEAK_WINDOWS: Final = ((6 * 60 + 30, 9 * 60), (16 * 60, 18 * 60 + 30))
"""Weekday peaks, local time, as [start, end) minutes after midnight (the engine's buckets)."""
MAX_KEY_PART: Final = 128
SLICES: Final = 8
"""A day's trips, and the fit's lines, are handled in this many parts. A synthetic day of 2.5
million stops and 10 million events peaked at 1.07 GiB in eight parts and 2.5 GiB in one
(``docs/deploy.md``)."""
SLICE_SEED: Final = 7

KEYS: Final = ["mode", "line", "stop", "bucket"]
SUMMARY_SCHEMA: Final = {
    "service_date": pl.Date,
    "mode": pl.String,
    "line": pl.String,
    "stop": pl.String,
    "bucket": pl.String,
    **dict.fromkeys(BIN_COLUMNS, pl.UInt32),
}
_ARCHIVE_COLUMNS: Final = [
    "fetched_at",
    "feed",
    "realtime_trip_id",
    "gtfs_trip_id",
    "trip_cancelled",
    "seq",
    "stop_id",
    "arrival_delay_s",
    "skipped",
]
_TRIP: Final = ["realtime_trip_id", "gtfs_trip_id"]

log = logging.getLogger("sprinter.line_delays")


def line_expr(column: str) -> pl.Expr:
    """The line of a ``realtime_trip_id`` column: its first two ``:``-separated parts, when it
    has at least three, the first two are not empty, the first is not ``IFF`` (rail) and neither
    holds ``|``; null otherwise. ``sprinter_engine.risk.line.line_of`` is the same rule."""
    parts = pl.col(column).str.split(":")
    first = parts.list.get(0, null_on_oob=True)
    second = parts.list.get(1, null_on_oob=True)
    line = first + ":" + second
    valid = (
        (parts.list.len() >= 3)
        & (first.str.len_bytes() > 0)
        & (second.str.len_bytes() > 0)
        & (first != "IFF")
        & ~line.str.contains("|", literal=True)
        & (line.str.len_bytes() <= MAX_KEY_PART)
    )
    return pl.when(valid).then(line)


@dataclass(frozen=True)
class FeedLines:
    """What the summaries need of a GTFS feed."""

    lines: pl.DataFrame
    """line, mode: one row per line of a mode the model covers."""
    trips: pl.DataFrame
    """gtfs_trip_id, line: the line of each GTFS trip of such a line."""
    stops: pl.DataFrame
    """stop: every stop id of the feed (at most ``MAX_KEY_PART`` bytes, without ``|``)."""


def read_feed_lines(feed_zip: Path) -> FeedLines:
    with zipfile.ZipFile(feed_zip) as zf:
        trips = read_member(zf, "trips.txt", ["trip_id", "route_id", "realtime_trip_id"])
        routes = read_member(zf, "routes.txt", ["route_id", "route_type"])
        stops = read_member(zf, "stops.txt", ["stop_id"])
    modes = pl.DataFrame(
        {"route_type": list(ROUTE_TYPE_MODES), "mode": list(ROUTE_TYPE_MODES.values())}
    )
    typed = (
        trips.with_columns(line=line_expr("realtime_trip_id"))
        .filter(pl.col("line").is_not_null() & pl.col("route_id").is_not_null())
        .join(routes.filter(pl.col("route_id").is_not_null()), on="route_id", how="inner")
    )
    per_line = typed.group_by("line").agg(
        pl.col("route_type").n_unique().alias("types"), pl.col("route_type").first()
    )
    lines = (
        per_line.filter(pl.col("types") == 1)
        .join(modes, on="route_type", how="inner")
        .select("line", "mode")
        .sort("line")
    )
    trip_lines = (
        typed.filter(pl.col("trip_id").is_not_null())
        .join(lines.select("line"), on="line", how="semi")
        .select(pl.col("trip_id").alias("gtfs_trip_id"), "line")
        .unique("gtfs_trip_id", keep="first")
        .sort("gtfs_trip_id")
    )
    stop_ids = (
        stops.select(pl.col("stop_id").alias("stop"))
        .filter(
            pl.col("stop").is_not_null()
            & (pl.col("stop").str.len_bytes().is_between(1, MAX_KEY_PART))
            & ~pl.col("stop").str.contains("|", literal=True)
        )
        .unique()
        .sort("stop")
    )
    return FeedLines(lines=lines, trips=trip_lines, stops=stop_ids)


def _bucket(epoch: pl.Expr) -> pl.Expr:
    local = (
        pl.from_epoch(epoch, time_unit="s")
        .dt.replace_time_zone("UTC")
        .dt.convert_time_zone("Europe/Amsterdam")
    )
    minute = local.dt.hour().cast(pl.Int32) * 60 + local.dt.minute().cast(pl.Int32)
    peak = pl.lit(False)
    for start, end in PEAK_WINDOWS:
        peak = peak | ((minute >= start) & (minute < end))
    return (
        pl.when(local.dt.weekday() >= 6)
        .then(pl.lit("weekend"))
        .when(peak)
        .then(pl.lit("weekday-peak"))
        .otherwise(pl.lit("weekday-offpeak"))
    )


def _bin_index(delay: pl.Expr) -> pl.Expr:
    """The bin of a delay: the number of interior edges at or below it (clips the outside)."""
    return pl.sum_horizontal([(delay >= edge).cast(pl.Int32) for edge in LINE_BIN_EDGES_S[1:BINS]])


def summarise_day(
    parts: Sequence[Path], service_date: date, feed: FeedLines, *, slices: int = SLICES
) -> pl.DataFrame:
    """One service day's archive files as the day's summary (``SUMMARY_SCHEMA``). The day's
    trips are read in ``slices`` parts (by a hash of their ids), each summarised on its own;
    the parts' sums are the day's."""
    partial = [_summarise_slice(parts, feed, i, slices) for i in range(slices)]
    return (
        pl.concat(partial)
        .group_by(KEYS)
        .agg(pl.col(BIN_COLUMNS).sum())
        .with_columns(service_date=pl.lit(service_date, dtype=pl.Date))
        .select(list(SUMMARY_SCHEMA))
        .cast({c: pl.UInt32 for c in BIN_COLUMNS})
        .sort(KEYS)
    )


def _summarise_slice(parts: Sequence[Path], feed: FeedLines, i: int, slices: int) -> pl.DataFrame:
    events = (
        pl.scan_parquet(list(parts), missing_columns="insert", extra_columns="ignore")
        .select(_ARCHIVE_COLUMNS)
        .filter((pl.col("feed") == FEED) & (pl.struct(_TRIP).hash(seed=SLICE_SEED) % slices == i))
        .drop("feed")
    )
    last = (
        events.group_by([*_TRIP, "seq", "stop_id"])
        .agg(
            pl.col("arrival_delay_s").sort_by("fetched_at").drop_nulls().last().alias("delay"),
            pl.col("skipped").sort_by("fetched_at").last().alias("skipped"),
            pl.col("trip_cancelled").sort_by("fetched_at").last().alias("cancelled"),
            pl.col("fetched_at").max().alias("at"),
        )
        .filter(~pl.col("cancelled").fill_null(False).any().over(_TRIP))
        # Nobody arrives at a trip's first stop: its lowest stop_sequence recorded that day.
        .filter(pl.col("seq").is_null() | (pl.col("seq") != pl.col("seq").min().over(_TRIP)))
        .filter(
            ~pl.col("skipped").fill_null(False)
            & pl.col("delay").is_between(MIN_DELAY_S, MAX_DELAY_S)
            & pl.col("stop_id").is_not_null()
        )
        .select(*_TRIP, pl.col("stop_id").alias("stop"), "delay", "at")
    )
    lined = (
        last.join(feed.trips.lazy(), on="gtfs_trip_id", how="left")
        .with_columns(line=pl.coalesce(line_expr("realtime_trip_id"), pl.col("line")))
        .join(feed.lines.lazy(), on="line", how="inner")
        .join(feed.stops.lazy(), on="stop", how="semi")
        .with_columns(bucket=_bucket(pl.col("at")), bin=_bin_index(pl.col("delay")))
    )
    return (
        lined.group_by(KEYS)
        .agg((pl.col("bin") == b).sum().cast(pl.UInt32).alias(c) for b, c in enumerate(BIN_COLUMNS))
        .collect(engine="streaming")
    )


def summary_path(folder: Path) -> Path:
    return folder / SUMMARY_NAME


def summary_is_current(folder: Path) -> bool:
    """The day's summary exists, has the current schema and is not older than any of its
    archive files."""
    target = summary_path(folder)
    try:
        written = target.stat().st_mtime_ns
        schema = pl.read_parquet_schema(target)
    except (OSError, pl.exceptions.PolarsError):
        return False
    if dict(schema) != SUMMARY_SCHEMA:
        return False
    for part in day_parts(folder):
        try:
            changed = part.stat().st_mtime_ns
        except FileNotFoundError:  # removed meanwhile (compaction): its rows are in a newer part
            continue
        if changed > written:
            return False
    return True


def write_summary(folder: Path, summary: pl.DataFrame) -> Path:
    """Write a day's summary atomically (a uniquely named temporary file renamed over it) and
    remove the day's summaries of other versions, and temporary summaries older than
    ``STALE_TMP_S`` (left over from a writer that was killed)."""
    target = summary_path(folder)
    cutoff = time.time() - STALE_TMP_S
    for stale in folder.glob(f".{SUMMARY_PREFIX}-*.tmp"):
        try:
            if stale.is_file() and stale.stat().st_mtime < cutoff:
                stale.unlink()
        except OSError:  # removed meanwhile, or not ours to remove: the write goes on
            continue
    fd, name = tempfile.mkstemp(dir=folder, prefix=f".{SUMMARY_PREFIX}-", suffix=".tmp")
    os.close(fd)
    tmp = Path(name)
    try:
        summary.write_parquet(tmp)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    for old in folder.glob(f"{SUMMARY_PREFIX}-v*.parquet"):
        if old != target:
            old.unlink(missing_ok=True)
    return target


def ensure_summaries(archive: Path, days: Iterable[date], feed: FeedLines) -> list[date]:
    """Write the summary of each of ``days`` whose folder holds archive files and whose summary
    is missing or older than them, one day at a time. A day that cannot be read is logged and
    skipped. Returns the days summarised."""
    done: list[date] = []
    for day in sorted(days):
        folder = day_folder(archive, day)
        parts = day_parts(folder)
        if not parts or summary_is_current(folder):
            continue
        started = time.perf_counter()
        try:
            summary = summarise_day(parts, day, feed)
        except (OSError, pl.exceptions.PolarsError) as exc:
            log.warning("line delays of %s not summarised (%s)", day, type(exc).__name__)
            continue
        write_summary(folder, summary)
        log.info(
            "line delays of %s summarised: %d rows (%.1f s)",
            day,
            summary.height,
            time.perf_counter() - started,
        )
        done.append(day)
    return done


def window(today: date, days: int = WINDOW_DAYS) -> list[date]:
    """The ``days`` service dates before ``today``, oldest first."""
    return [today - timedelta(days=back) for back in range(days, 0, -1)]


def summaries_in(archive: Path, days: Iterable[date]) -> list[tuple[date, Path]]:
    """The current summaries of ``days``, oldest first."""
    found: list[tuple[date, Path]] = []
    for day in sorted(days):
        folder = day_folder(archive, day)
        if summary_is_current(folder):
            found.append((day, summary_path(folder)))
    return found


def fit_entries(
    summaries: Sequence[Path],
    *,
    min_samples: int = MIN_SAMPLES,
    min_days: int = MIN_DAYS,
    slices: int = SLICES,
) -> pl.DataFrame:
    """The entries of the summaries' sums (the contract's table columns, not yet sorted). Every
    entry belongs to one line, so the lines are fitted in ``slices`` parts (by a hash of the
    line), each from the summaries' rows of its lines only."""
    if not summaries:
        return _empty_entries()
    return pl.concat(
        [
            _fit_slice(summaries, i, slices, min_samples=min_samples, min_days=min_days)
            for i in range(slices)
        ]
    )


def _fit_slice(
    summaries: Sequence[Path], i: int, slices: int, *, min_samples: int, min_days: int
) -> pl.DataFrame:
    sums = [pl.col(c).cast(pl.Int64).sum() for c in BIN_COLUMNS]
    fine = (
        pl.scan_parquet(list(summaries))
        .filter(pl.col("line").hash(seed=SLICE_SEED) % slices == i)
        .group_by(KEYS)
        .agg(
            *sums,
            pl.col("service_date").min().alias("first"),
            pl.col("service_date").max().alias("last"),
        )
        .collect(engine="streaming")
    )
    spans = fine.group_by("mode", "line").agg(pl.col("first").min(), pl.col("last").max())
    kept_lines = spans.filter(
        (pl.col("last") - pl.col("first")).dt.total_days() + 1 >= min_days
    ).select("mode", "line")
    fine = fine.join(kept_lines, on=["mode", "line"], how="semi").drop("first", "last")
    levels: list[tuple[LineDelayLevel, list[str]]] = [
        (LineDelayLevel.LINE_STOP_BUCKET, KEYS),
        (LineDelayLevel.LINE_STOP, ["mode", "line", "stop"]),
        (LineDelayLevel.LINE_BUCKET, ["mode", "line", "bucket"]),
        (LineDelayLevel.LINE, ["mode", "line"]),
    ]
    frames: list[pl.DataFrame] = []
    for level, keys in levels:
        grouped = fine if keys == KEYS else fine.group_by(keys).agg(pl.col(BIN_COLUMNS).sum())
        frames.append(
            grouped.with_columns(
                level=pl.lit(str(level)),
                n=pl.sum_horizontal(BIN_COLUMNS),
                **{k: pl.lit(None, dtype=pl.String) for k in ("stop", "bucket") if k not in keys},
            )
            .filter(pl.col("n") >= min_samples)
            .select(_ENTRY_COLUMNS)
            .cast({c: pl.Int32 for c in ("n", *BIN_COLUMNS)})
        )
    return pl.concat(frames)


_ENTRY_COLUMNS: Final = ["level", "mode", "line", "stop", "bucket", "n", *BIN_COLUMNS]


def _empty_entries() -> pl.DataFrame:
    return pl.DataFrame(
        schema={
            "level": pl.String,
            "mode": pl.String,
            "line": pl.String,
            "stop": pl.String,
            "bucket": pl.String,
            "n": pl.Int32,
            **dict.fromkeys(BIN_COLUMNS, pl.Int32),
        }
    )


def build_line_model(
    archive: Path,
    today: date,
    *,
    built_at: int,
    feed_zip: Path | None = None,
    days: int = WINDOW_DAYS,
    min_samples: int = MIN_SAMPLES,
    min_days: int = MIN_DAYS,
) -> tuple[LineDelayModel, pl.DataFrame]:
    """The model of the ``days`` service days before ``today``. With ``feed_zip``, the missing
    or outdated summaries of those days are written first."""
    span = window(today, days)
    if feed_zip is not None:
        ensure_summaries(archive, span, read_feed_lines(feed_zip))
    found = summaries_in(archive, span)
    entries = fit_entries([p for _, p in found], min_samples=min_samples, min_days=min_days)
    header = LineDelayModel(
        built_at=built_at,
        source=SOURCE,
        first_service_date=found[0][0].strftime("%Y%m%d") if found else None,
        last_service_date=found[-1][0].strftime("%Y%m%d") if found else None,
        days=len(found),
        min_days=min_days,
        min_samples=min_samples,
        bin_edges_s=list(LINE_BIN_EDGES_S),
        entries=entries.height,
    )
    return header, entries


def coverage(header: LineDelayModel, entries: pl.DataFrame) -> dict[str, Any]:
    """Per mode: lines with an entry, entries per level and arrivals (summed over the lines)."""
    per_mode: dict[str, Any] = {}
    for mode in ("metro", "tram", "bus"):
        rows = entries.filter(pl.col("mode") == mode)
        per_level = {
            str(level): rows.filter(pl.col("level") == str(level)).height
            for level in LineDelayLevel
        }
        line_rows = rows.filter(pl.col("level") == str(LineDelayLevel.LINE))
        per_mode[mode] = {
            "lines": rows.select(pl.col("line").n_unique()).item(),
            "entries": per_level,
            "samples": int(line_rows["n"].sum()) if line_rows.height else 0,
        }
    return {
        "days": header.days,
        "first_service_date": header.first_service_date,
        "last_service_date": header.last_service_date,
        "min_days": header.min_days,
        "min_samples": header.min_samples,
        "modes": per_mode,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fit the metro, tram and bus delay model.")
    parser.add_argument("--archive", type=Path, help="the realtime archive (date=… folders)")
    parser.add_argument("--feed", type=Path, help="GTFS-NL zip: summarise days without one")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "data" / "models" / LINE_DELAY_FILE)
    parser.add_argument("--today", type=date.fromisoformat, help="build date (default: today)")
    parser.add_argument("--days", type=int, default=WINDOW_DAYS)
    parser.add_argument(
        "--summary", action="store_true", help="print the coverage of --out and stop"
    )
    parser.add_argument(
        "--lock",
        type=Path,
        help="heavy-job lock file to hold while fitting (default: the data directory's, when "
        "--archive is <data>/archive/realtime)",
    )
    args = parser.parse_args(argv)
    if args.summary:
        header, entries = read_line_entries(args.out)
        print(json.dumps(coverage(header, entries)))
        return 0
    if args.archive is None:
        print("error: --archive is required (or --summary)", file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    today = args.today or datetime.now(AMS).date()
    lock_path = args.lock or lock_for(args.archive.resolve())

    def waiting() -> None:
        print(
            f"waiting: another heavy job holds {lock_path} (the worker's nightly or monthly "
            "job, or another fit); the fit starts when it ends",
            file=sys.stderr,
            flush=True,
        )

    with nullcontext() if lock_path is None else HeavyJobLock(lock_path).held(waiting):
        header, entries = build_line_model(
            args.archive,
            today,
            built_at=int(datetime.now(UTC).timestamp()),
            feed_zip=args.feed,
            days=args.days,
        )
        write_line_model(args.out, header, entries)
    print(json.dumps(coverage(header, entries)))
    return 0


def lock_for(archive: Path) -> Path | None:
    """The heavy-job lock file of the data directory whose realtime archive ``archive`` is
    (``<data>/archive/realtime``, as ``DataPaths`` lays it out); None for an archive elsewhere."""
    if archive.name == "realtime" and archive.parent.name == "archive":
        return DataPaths(archive.parent.parent).heavy_lock
    return None


if __name__ == "__main__":
    raise SystemExit(main())
