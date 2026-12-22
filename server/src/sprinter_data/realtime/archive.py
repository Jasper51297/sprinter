"""Archive realtime per-stop delay and platform *events* as daily Parquet partitions.

Each poll yields the full state of every trip; we keep only rows whose values changed since the
previous poll (an event), so a day of minute-by-minute polling stays small. A stop's previous
values are found by the stop itself (``_stop_identity``: its ``stop_sequence``, else its stop id,
else its IFF station code), never by its position in the trip's stop list, so a feed that leaves
out the stops a vehicle has passed does not compare one stop with another. Rows are buffered
and written as ``<root>/date=YYYY-MM-DD/<feed>-<HHMMSS>-<n>.parquet`` (partitioned by service
date); ``compact_day`` merges one day's parts into ``part-0.parquet`` once the day is over.

A day's folder may also hold its line delay summary (a file whose name starts with
``SUMMARY_PREFIX``, written by ``sprinter_data.delays.line_fit``): it is not part of the
archive's rows, and ``day_parts`` and ``compact_day`` leave it out. The line delay fit is the
only reader of the archive (decision R5). Contents are public timetable/realtime data only.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Final

import polars as pl

from .decode import DecodedFeed, RtStop, RtTrip

SCHEMA: Final = {
    "fetched_at": pl.Int64,
    "feed": pl.String,
    "service_date": pl.String,
    "realtime_trip_id": pl.String,
    "gtfs_trip_id": pl.String,
    "train_number": pl.String,
    "trip_cancelled": pl.Boolean,
    "stop_index": pl.Int32,
    "seq": pl.Int32,
    "stop_id": pl.String,
    "station_code": pl.String,
    "arrival_delay_s": pl.Int32,
    "departure_delay_s": pl.Int32,
    "scheduled_track": pl.String,
    "actual_track": pl.String,
    "skipped": pl.Boolean,
}
COMPACT_NAME: Final = "part-0.parquet"
SUMMARY_PREFIX: Final = "line-delays"
"""Files in a day's folder whose names start with this are summaries, not archive rows."""

_StopIdentity = tuple[str, int | str]
_StateKey = tuple[str, str, str, str, str, int | str, int]
_StateValue = tuple[Any, ...]


def _stop_identity(stop: RtStop, position: int) -> _StopIdentity:
    """What names a stop within one trip update: its ``stop_sequence`` (``tripUpdates``, unique
    within a GTFS trip), else its GTFS stop id (``trainUpdates``), else its IFF station code,
    else its position in the update. The state of a whole day of stops is held in memory, so the
    identity is kept small: a kind (a constant) and one value."""
    if stop.seq is not None:
        return ("seq", stop.seq)
    if stop.stop_id is not None:
        return ("stop", stop.stop_id)
    if stop.station_code is not None:
        return ("station", stop.station_code)
    return ("position", position)


def _value(trip: RtTrip, stop: RtStop) -> _StateValue:
    return (
        trip.cancelled,
        stop.arrival_delay_s,
        stop.departure_delay_s,
        stop.actual_track,
        stop.scheduled_track,
        stop.skipped,
    )


def partition_dir(root: Path, service_date: str) -> Path:
    day = datetime.strptime(service_date, "%Y%m%d").replace(tzinfo=UTC).date()
    return root / f"date={day.isoformat()}"


@dataclass
class RealtimeArchive:
    root: Path
    clock: Any = time.time

    def __post_init__(self) -> None:
        self._last: dict[_StateKey, _StateValue] = {}
        self._buffer: list[dict[str, Any]] = []
        self._seq = 0

    @property
    def buffered(self) -> int:
        return len(self._buffer)

    def record(self, feed_name: str, feed: DecodedFeed, fetched_at: int) -> int:
        """Buffer the rows that changed since the last poll of this feed. Returns their count."""
        added = 0
        for trip in feed.trips:
            # A feed may hold two entities for one train number (two GTFS trips), so the key
            # needs both ids.
            if trip.start_date is None or not (trip.realtime_trip_id or trip.trip_id):
                continue
            ids = (trip.realtime_trip_id or "", trip.trip_id or "")
            seen: dict[_StopIdentity, int] = {}
            for i, stop in enumerate(trip.stops):
                identity = _stop_identity(stop, i)
                # A stop named twice in one update (a loop without stop_sequence) is told apart
                # by its turn.
                turn = seen.get(identity, 0)
                seen[identity] = turn + 1
                if stop.no_data:
                    continue
                state_key: _StateKey = (feed_name, trip.start_date, *ids, *identity, turn)
                value = _value(trip, stop)
                if self._last.get(state_key) == value:
                    continue
                self._last[state_key] = value
                self._buffer.append(
                    {
                        "fetched_at": fetched_at,
                        "feed": feed_name,
                        "service_date": trip.start_date,
                        "realtime_trip_id": trip.realtime_trip_id,
                        "gtfs_trip_id": trip.trip_id,
                        "train_number": trip.train_number,
                        "trip_cancelled": trip.cancelled,
                        "stop_index": i,
                        "seq": stop.seq,
                        "stop_id": stop.stop_id,
                        "station_code": stop.station_code,
                        "arrival_delay_s": stop.arrival_delay_s,
                        "departure_delay_s": stop.departure_delay_s,
                        "scheduled_track": stop.scheduled_track,
                        "actual_track": stop.actual_track,
                        "skipped": stop.skipped,
                    }
                )
                added += 1
        return added

    def forget_before(self, service_date: str) -> None:
        """Drop change-detection state for service dates before ``service_date``."""
        self._last = {k: v for k, v in self._last.items() if k[1] >= service_date}

    def flush(self) -> list[Path]:
        """Write buffered rows, one file per (service date, feed). Returns the files written."""
        if not self._buffer:
            return []
        frame = pl.DataFrame(self._buffer, schema=SCHEMA)
        self._buffer = []
        stamp = datetime.fromtimestamp(self.clock(), UTC).strftime("%H%M%S")
        written: list[Path] = []
        for (service_date, feed), part in frame.group_by(
            ["service_date", "feed"], maintain_order=True
        ):
            self._seq += 1
            out_dir = partition_dir(self.root, str(service_date))
            out_dir.mkdir(parents=True, exist_ok=True)
            path = out_dir / f"{feed}-{stamp}-{self._seq}.parquet"
            tmp = path.with_suffix(".tmp")
            part.write_parquet(tmp)
            tmp.replace(path)
            written.append(path)
        return written


def day_folder(root: Path, day: date) -> Path:
    return root / f"date={day.isoformat()}"


def day_parts(folder: Path) -> list[Path]:
    """The archive's Parquet files of one day's folder (compacted or not), sorted; never its
    summaries."""
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.glob("*.parquet") if not p.name.startswith(SUMMARY_PREFIX))


def compact_day(root: Path, day: date) -> Path | None:
    """Merge every part of one day into a single sorted file. Safe to re-run."""
    folder = day_folder(root, day)
    parts = day_parts(folder)
    if not parts or parts == [folder / COMPACT_NAME]:
        return folder / COMPACT_NAME if parts else None
    frame = pl.concat([pl.read_parquet(p) for p in parts]).sort(
        ["fetched_at", "feed", "realtime_trip_id", "stop_index"], nulls_last=True
    )
    target = folder / COMPACT_NAME
    tmp = folder / "compact.tmp"
    frame.write_parquet(tmp)
    tmp.replace(target)
    for p in parts:
        if p != target:
            p.unlink()
    return target
