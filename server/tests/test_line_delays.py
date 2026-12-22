"""Delay history of metro, tram and bus lines from the realtime archive (decision R5): day
summaries, the fit, the model file and the CLI."""

from __future__ import annotations

import io
import json
import os
import random
import time
import zipfile
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import polars as pl
import pyarrow as pa
import pytest

from sprinter_contracts.line_delay_model import (
    LINE_DELAY_METADATA_KEY,
    LineDelayModel,
    line_delay_table,
)
from sprinter_contracts.realtime import MAX_DELAY_S, MIN_DELAY_S
from sprinter_data.delays import line_fit
from sprinter_data.delays.line_file import (
    LineModelError,
    line_model_from_bytes,
    line_model_table,
    read_line_entries,
    read_line_model,
    write_line_model,
)
from sprinter_data.delays.line_fit import (
    BIN_COLUMNS,
    LINE_BIN_EDGES_S,
    SUMMARY_NAME,
    build_line_model,
    ensure_summaries,
    read_feed_lines,
    summarise_day,
    summary_is_current,
)
from sprinter_data.realtime.archive import (
    SCHEMA,
    RealtimeArchive,
    compact_day,
    day_folder,
    day_parts,
)
from sprinter_data.realtime.decode import DecodedFeed, RtStop, RtTrip
from sprinter_engine.risk.line import line_of
from sprinter_engine.time_ams import time_bucket

AMS = ZoneInfo("Europe/Amsterdam")
TODAY = date(2026, 12, 22)  # a Tuesday
STOPS = ["s1", "s2", "s3", "m1", "b1", "b2"]


def feed_zip(path: Path) -> Path:
    """A GTFS feed of a few lines: tram GVB:6, metro GVB:53 (GTFS trip ids g53-*), buses
    QBUZZ:m090 and ARR:23500, rail IFF:IC, a ferry WPD:1 and XX:1 with two route types."""
    trips = [
        ("r6", "g6-1", "GVB:6:1"),
        ("r53", "g53-1", "GVB:53:1"),
        ("r53", "g53-2", "GVB:53:2"),
        ("r90", "q-1", "QBUZZ:m090:1"),
        ("r500", "a-1", "ARR:23500:1"),
        ("ric", "i-1", "IFF:IC:3567"),
        ("rf", "f-1", "WPD:1:1"),
        ("rx0", "x-1", "XX:1:1"),
        ("rx3", "x-2", "XX:1:2"),
    ]
    routes = [
        ("r6", "0"),
        ("r53", "1"),
        ("r90", "3"),
        ("r500", "3"),
        ("ric", "2"),
        ("rf", "4"),
        ("rx0", "0"),
        ("rx3", "3"),
    ]
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "trips.txt",
            "route_id,service_id,trip_id,realtime_trip_id\n"
            + "".join(f"{r},1,{t},{rt}\n" for r, t, rt in trips),
        )
        zf.writestr(
            "routes.txt",
            "route_id,agency_id,route_type\n" + "".join(f"{r},A,{t}\n" for r, t in routes),
        )
        zf.writestr("stops.txt", "stop_id,stop_name\n" + "".join(f"{s},S\n" for s in STOPS))
    return path


def local(day: date, hhmm: str) -> int:
    h, m = (int(x) for x in hhmm.split(":"))
    return int(datetime(day.year, day.month, day.day, h, m, tzinfo=AMS).timestamp())


def event(
    day: date,
    at: int,
    rt: str | None,
    stop: str | None,
    delay: int | None,
    *,
    seq: int = 2,
    gtfs: str | None = "g",
    feed: str = "tripUpdates",
    cancelled: bool = False,
    skipped: bool = False,
) -> dict[str, Any]:
    return {
        "fetched_at": at,
        "feed": feed,
        "service_date": day.strftime("%Y%m%d"),
        "realtime_trip_id": rt,
        "gtfs_trip_id": gtfs,
        "train_number": None,
        "trip_cancelled": cancelled,
        "stop_index": seq - 1,
        "seq": seq,
        "stop_id": stop,
        "station_code": None,
        "arrival_delay_s": delay,
        "departure_delay_s": delay,
        "scheduled_track": None,
        "actual_track": None,
        "skipped": skipped,
    }


def with_first_stops(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``rows`` and, for each trip of ``tripUpdates`` without a row at ``stop_sequence`` 1, its
    first stop: ``s3``, on time, 10 minutes before the trip's first row. Nobody arrives at a
    trip's first stop, so the fit leaves it out; the rows' own stops (``seq`` 2 and on by
    default) are arrivals."""
    firsts: dict[tuple[Any, Any], dict[str, Any]] = {}
    for r in rows:
        if r["feed"] != "tripUpdates":
            continue
        key = (r["realtime_trip_id"], r["gtfs_trip_id"])
        if key not in firsts or r["fetched_at"] < firsts[key]["fetched_at"]:
            firsts[key] = r
    has_first = {(r["realtime_trip_id"], r["gtfs_trip_id"]) for r in rows if r["seq"] == 1}
    added = [
        {**r, "fetched_at": r["fetched_at"] - 600, "seq": 1, "stop_index": 0, "stop_id": "s3"}
        | {"arrival_delay_s": 0, "departure_delay_s": 0, "skipped": False}
        for key, r in firsts.items()
        if key not in has_first
    ]
    return added + rows


def write_day(archive: Path, day: date, rows: list[dict[str, Any]], name: str = "part-0") -> Path:
    folder = day_folder(archive, day)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.parquet"
    pl.DataFrame(rows, schema=SCHEMA).write_parquet(path)
    return path


def summary_rows(summary: pl.DataFrame) -> dict[tuple[str, str, str, str], list[int]]:
    return {
        (r["mode"], r["line"], r["stop"], r["bucket"]): [r[c] for c in BIN_COLUMNS]
        for r in summary.to_dicts()
    }


def bin_of(delay: int) -> int:
    return sum(delay >= e for e in LINE_BIN_EDGES_S[1:-1])


def one(delay: int) -> list[int]:
    out = [0] * len(BIN_COLUMNS)
    out[bin_of(delay)] = 1
    return out


# ---- one day ------------------------------------------------------------------------------------


def test_a_day_summary_keeps_the_last_arrival_of_each_trip_at_each_stop(tmp_path: Path) -> None:
    feed = read_feed_lines(feed_zip(tmp_path / "feed.zip"))
    day = date(2026, 12, 14)  # Monday
    peak, offpeak = local(day, "08:00"), local(day, "12:00")
    rows = with_first_stops(
        [
            # The last recorded arrival delay wins; a later event without one does not erase it.
            event(day, peak, "GVB:6:1", "s1", 10, gtfs="g6-1"),
            event(day, peak + 60, "GVB:6:1", "s1", 70, gtfs="g6-1"),
            event(day, peak + 120, "GVB:6:1", "s1", None, gtfs="g6-1"),
            # Out of order in the file: fetched_at decides.
            event(day, offpeak + 60, "GVB:6:1", "s2", 200, seq=3, gtfs="g6-1"),
            event(day, offpeak, "GVB:6:1", "s2", -50, seq=3, gtfs="g6-1"),
            # A trip whose last event at any stop says cancelled is left out entirely.
            event(day, peak, "GVB:6:2", "s1", 5),
            event(day, peak + 60, "GVB:6:2", "s2", 5, seq=3, cancelled=True),
            # A stop whose last event says skipped is left out; the trip's other stops stay.
            event(day, peak, "QBUZZ:m090:1", "b1", 30),
            event(day, peak + 60, "QBUZZ:m090:1", "b1", 30, skipped=True),
            event(day, peak, "QBUZZ:m090:1", "b2", 95, seq=3),
            # Rail: the train feed, and IFF ids in the other feed, are left out.
            event(day, peak, "IFF:IC:3567", "s1", 60, feed="trainUpdates"),
            event(day, peak, "IFF:BST:926619", "b1", 60),
            # GVB metro comes without a realtime trip id: its GTFS trip gives the line.
            event(day, peak, None, "m1", -20, gtfs="g53-1"),
            event(day, peak, None, "m1", 15, gtfs="unknown-trip"),
            # Other route types, a line of two route types, a line the feed lacks, a stop the feed
            # lacks, delays out of bounds or missing: left out.
            event(day, peak, "WPD:1:1", "s1", 0),
            event(day, peak, "XX:1:1", "s1", 0),
            event(day, peak, "ZZ:7:1", "s1", 0),
            event(day, peak, "ARR:23500:1", "nowhere", 0),
            event(day, peak, "ARR:23500:2", "b1", MIN_DELAY_S - 1),
            event(day, peak, "ARR:23500:3", "b1", None),
            event(day, peak, "ARR:23500:4", None, 10),
            # Kept: an extreme but plausible delay lands in the last bin.
            event(day, offpeak, "ARR:23500:5", "b1", MAX_DELAY_S),
            event(day, local(date(2026, 12, 12), "08:00"), "ARR:23500:6", "b1", -1000),
        ]
    )
    summary = summarise_day([write_day(tmp_path, day, rows)], day, feed)
    assert summary.schema == pl.Schema(line_fit.SUMMARY_SCHEMA)
    assert summary["service_date"].unique().to_list() == [day]
    got = summary_rows(summary)
    assert got == {
        ("tram", "GVB:6", "s1", "weekday-peak"): one(70),
        ("tram", "GVB:6", "s2", "weekday-offpeak"): one(200),
        ("bus", "QBUZZ:m090", "b2", "weekday-peak"): one(95),
        ("metro", "GVB:53", "m1", "weekday-peak"): one(-20),
        ("bus", "ARR:23500", "b1", "weekday-offpeak"): one(MAX_DELAY_S),
        ("bus", "ARR:23500", "b1", "weekend"): one(-1000),
    }
    assert one(MAX_DELAY_S)[-1] == 1 and one(-1000)[0] == 1  # clipped into the end bins
    # Slicing the day by trip changes nothing.
    single = summarise_day([write_day(tmp_path, day, rows)], day, feed, slices=1)
    assert single.equals(summary)


def test_a_trips_first_stop_is_not_an_arrival(tmp_path: Path) -> None:
    """At a terminus one stop id serves arriving and departing trips: only the arriving ones
    count. The first stop is the lowest stop_sequence the archive holds for the trip that day."""
    feed = read_feed_lines(feed_zip(tmp_path / "feed.zip"))
    day = date(2026, 12, 14)
    at = local(day, "12:00")
    rows = [
        # Leaves the terminus m1 on time, arrives at s1.
        event(day, at, None, "m1", 0, seq=1, gtfs="g53-1"),
        event(day, at + 300, None, "s1", 100, seq=2, gtfs="g53-1"),
        # Arrives at the terminus m1 at its end, 5 minutes late.
        event(day, at, None, "s1", 200, seq=1, gtfs="g53-2"),
        event(day, at + 300, None, "m1", 300, seq=2, gtfs="g53-2"),
        # A trip the feed began to report at its third stop: that stop counts as its first.
        event(day, at, "GVB:6:9", "s1", 50, seq=3),
        event(day, at + 120, "GVB:6:9", "s2", 70, seq=4),
    ]
    summary = summarise_day([write_day(tmp_path, day, rows)], day, feed)
    assert summary_rows(summary) == {
        ("metro", "GVB:53", "s1", "weekday-offpeak"): one(100),
        ("metro", "GVB:53", "m1", "weekday-offpeak"): one(300),
        ("tram", "GVB:6", "s2", "weekday-offpeak"): one(70),
    }


def test_a_feed_that_leaves_out_passed_stops_keeps_each_stops_own_last_delay(
    tmp_path: Path,
) -> None:
    """The archive compares a stop with its own previous values, not with the stop that was at
    its position in the previous poll (the dropped-stops scenario of the review)."""
    day = date(2026, 12, 14)
    t = local(day, "12:00")

    def stop(seq: int, sid: str, delay: int) -> RtStop:
        return RtStop(seq, sid, None, delay, delay, None, None, False, False)

    def poll(stops: list[RtStop]) -> DecodedFeed:
        return DecodedFeed(
            None, (RtTrip("g6-1", "20261214", "GVB:6:1", None, False, tuple(stops)),)
        )

    archive = RealtimeArchive(tmp_path, clock=lambda: t)
    # Delays rising along the route; the feed leaves out each stop the tram has passed.
    archive.record(
        "tripUpdates", poll([stop(1, "s1", 60), stop(2, "s2", 90), stop(3, "s3", 120)]), t
    )
    assert archive.record("tripUpdates", poll([stop(2, "s2", 60), stop(3, "s3", 90)]), t + 60) == 2
    assert archive.record("tripUpdates", poll([stop(3, "s3", 60)]), t + 120) == 1
    archive.flush()
    rows = pl.concat([pl.read_parquet(p) for p in day_parts(day_folder(tmp_path, day))])
    final = rows.sort("fetched_at").group_by("stop_id").agg(pl.col("arrival_delay_s").last())
    assert dict(final.sort("stop_id").iter_rows()) == {"s1": 60, "s2": 60, "s3": 60}
    feed = read_feed_lines(feed_zip(tmp_path / "feed.zip"))
    summary = summarise_day(day_parts(day_folder(tmp_path, day)), day, feed)
    assert summary_rows(summary) == {
        ("tram", "GVB:6", "s2", "weekday-offpeak"): one(60),  # s1 is the trip's first stop
        ("tram", "GVB:6", "s3", "weekday-offpeak"): one(60),
    }
    # A stop named twice in one update without a stop_sequence (a loop) is told apart by its
    # turn, and a stop with no name at all by its position.
    loop = DecodedFeed(
        None,
        (
            RtTrip(
                "t", "20261214", "IFF:SPR:1", "1", False,
                (
                    RtStop(None, "p1", "ut", 0, 0, None, None, False, False),
                    RtStop(None, "p1", "ut", 60, 60, None, None, False, False),
                    RtStop(None, None, None, 30, 30, None, None, False, False),
                ),
            ),
        ),
    )  # fmt: skip
    assert archive.record("trainUpdates", loop, t) == 3
    assert archive.record("trainUpdates", loop, t + 60) == 0


# Both changes of the clocks around a weekend: Sunday 25 October 2026 (03:00 CEST becomes 02:00
# CET) and Sunday 28 March 2027 (02:00 CET becomes 03:00 CEST), from the Friday before to the
# Tuesday after.
DST_WEEKENDS = (date(2026, 10, 23), date(2027, 3, 26))


def dst_epochs() -> list[int]:
    """Every 5 minutes across both weekends, and each bucket edge (06:30, 09:00, 16:00, 18:30
    local) and midnight, one second before and on it, on each of their days."""
    out: list[int] = []
    for friday in DST_WEEKENDS:
        start = int(datetime(friday.year, friday.month, friday.day, tzinfo=UTC).timestamp())
        out += range(start - 7200, start + 4 * 86400 + 7200, 300)
        for d in range(5):
            day = friday + timedelta(days=d)
            for edge in ("00:00", "06:30", "09:00", "16:00", "18:30"):
                out += [local(day, edge) - 1, local(day, edge)]
    return sorted(set(out))


def test_the_fit_buckets_arrivals_as_the_engine_does_across_dst(tmp_path: Path) -> None:
    epochs = dst_epochs()
    frame = pl.DataFrame({"at": epochs}).select(line_fit._bucket(pl.col("at")).alias("bucket"))
    assert frame["bucket"].to_list() == [time_bucket(e) for e in epochs]
    # And through a day's summary: one arrival per moment, counted per bucket.
    feed = read_feed_lines(feed_zip(tmp_path / "feed.zip"))
    day = date(2026, 10, 25)
    rows = with_first_stops([event(day, at, f"GVB:6:{i}", "s1", 10) for i, at in enumerate(epochs)])
    summary = summarise_day([write_day(tmp_path, day, rows)], day, feed)
    got = {r["bucket"]: sum(r[c] for c in BIN_COLUMNS) for r in summary.to_dicts()}
    expected: dict[str, int] = defaultdict(int)
    for at in epochs:
        expected[time_bucket(at)] += 1
    assert got == expected


def test_the_feeds_lines_and_their_modes(tmp_path: Path) -> None:
    feed = read_feed_lines(feed_zip(tmp_path / "feed.zip"))
    assert feed.lines.rows() == [
        ("ARR:23500", "bus"),
        ("GVB:53", "metro"),
        ("GVB:6", "tram"),
        ("QBUZZ:m090", "bus"),
    ]
    assert dict(feed.trips.rows())["g53-2"] == "GVB:53"
    assert "i-1" not in dict(feed.trips.rows())
    assert sorted(feed.stops["stop"]) == sorted(STOPS)
    # The polars rule and the engine's are the same.
    for rt in ("GVB:6:1", "IFF:IC:1", "GVB:6", ":6:1", "A|B:1:2", "CXX:U020:1", "GVB::1"):
        frame = pl.DataFrame({"rt": [rt]}).select(line_fit.line_expr("rt"))
        assert frame.item() == (line_of(rt) if "|" not in rt else None), rt


def test_compaction_leaves_a_summary_alone(tmp_path: Path) -> None:
    feed = read_feed_lines(feed_zip(tmp_path / "feed.zip"))
    day = date(2026, 12, 14)
    rows = with_first_stops([event(day, local(day, "08:00"), "GVB:6:1", "s1", 10)])
    write_day(tmp_path, day, rows, "tripUpdates-080000-1")
    write_day(tmp_path, day, rows, "tripUpdates-080100-2")
    assert ensure_summaries(tmp_path, [day], feed) == [day]
    folder = day_folder(tmp_path, day)
    compact_day(tmp_path, day)
    assert sorted(p.name for p in folder.iterdir()) == ["line-delays-v2.parquet", "part-0.parquet"]
    # A summary of an older version is replaced, and its file removed.
    pl.DataFrame({"x": [1]}).write_parquet(folder / "line-delays-v1.parquet")
    assert day_parts(folder) == [folder / "part-0.parquet"]
    # The compacted file is newer than the summary, so the summary is written again.
    assert not summary_is_current(folder)
    assert ensure_summaries(tmp_path, [day], feed) == [day]
    assert sorted(p.name for p in folder.iterdir()) == ["line-delays-v2.parquet", "part-0.parquet"]


# ---- many days -----------------------------------------------------------------------------------


def synthetic_archive(archive: Path, seed: int = 1) -> None:
    """Archive days before ``TODAY``: GVB:6 every day of the last 40 (span 40 ≥ 28), GVB:53 on
    the last 20 days only (span 20 < 28), QBUZZ:m090 on two days 27 days apart (span 28) with
    40 trips each, ARR:23500 every day but with few arrivals per stop; several events per stop,
    cancelled trips, skipped stops and rail rows in between. A trip's first stop is no arrival."""
    rng = random.Random(seed)  # noqa: S311 - test data
    for back in range(1, 41):
        day = TODAY - timedelta(days=back)
        rows: list[dict[str, Any]] = []
        plans: list[tuple[str, str, list[str], int, str | None]] = [
            ("GVB:6", "g", ["s1", "s2", "s3"], 6, "tram")
        ]
        if back <= 20:
            plans.append(("GVB:53", "g53-1", ["s3", "m1"], 4, None))
        if back in (1, 28):
            plans.append(("QBUZZ:m090", "q", ["b1", "b2"], 40, "bus"))
        plans.append(("ARR:23500", "a", ["b2", "b1"], 1, "bus"))
        for line, gtfs, stops, trips, _ in plans:
            for t in range(trips):
                rt = None if line == "GVB:53" else f"{line}:{back}{t:03d}"
                start = local(day, f"{rng.randint(5, 22):02d}:{rng.randint(0, 59):02d}")
                cancelled = rng.random() < 0.05
                for k, stop in enumerate(stops):
                    at = start + 180 * k
                    for e in range(rng.randint(1, 4)):
                        delay = rng.choice([None, *range(-400, 1900, 7)])
                        rows.append(
                            event(
                                day,
                                at + 25 * e,
                                rt,
                                stop,
                                delay,
                                seq=k + 1,
                                gtfs=gtfs if line == "GVB:53" else f"{gtfs}{back}{t}",
                                cancelled=cancelled and k == len(stops) - 1,
                                skipped=rng.random() < 0.03,
                            )
                        )
        rows.append(event(day, local(day, "09:00"), "IFF:IC:3567", "s1", 60, feed="trainUpdates"))
        rng.shuffle(rows)
        half = len(rows) // 2
        write_day(archive, day, rows[:half], "tripUpdates-000000-1")
        write_day(archive, day, rows[half:], "tripUpdates-000000-2")


def reference_fit(archive: Path, feed_path: Path, *, days: int = 56) -> pl.DataFrame:
    """The fit computed straight from the archive's rows, in plain Python."""
    with zipfile.ZipFile(feed_path) as zf:
        trips = list(
            pl.read_csv(io.BytesIO(zf.read("trips.txt")), infer_schema=False).iter_rows(named=True)
        )
        types = dict(
            pl.read_csv(io.BytesIO(zf.read("routes.txt")), infer_schema=False)
            .select("route_id", "route_type")
            .iter_rows()
        )
        stops = set(pl.read_csv(io.BytesIO(zf.read("stops.txt")), infer_schema=False)["stop_id"])
    route_types: dict[str, set[str]] = defaultdict(set)
    trip_line: dict[str, str] = {}
    for t in trips:
        line = line_of(t["realtime_trip_id"])
        if line is not None:
            route_types[line].add(types[t["route_id"]])
            trip_line[t["trip_id"]] = line
    modes = {"0": "tram", "1": "metro", "3": "bus"}
    mode_of = {
        line: modes[next(iter(ts))]
        for line, ts in route_types.items()
        if len(ts) == 1 and next(iter(ts)) in modes
    }
    sums: dict[tuple[str, str, str, str], list[int]] = defaultdict(lambda: [0] * len(BIN_COLUMNS))
    seen: dict[tuple[str, str], list[date]] = defaultdict(list)
    for back in range(1, days + 1):
        day = TODAY - timedelta(days=back)
        parts = day_parts(day_folder(archive, day))
        if not parts:
            continue
        rows = pl.concat([pl.read_parquet(p) for p in parts]).to_dicts()
        groups: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
        for r in rows:
            if r["feed"] == "tripUpdates":
                groups[(r["realtime_trip_id"], r["gtfs_trip_id"], r["seq"], r["stop_id"])].append(r)
        last: dict[tuple[Any, ...], dict[str, Any]] = {}
        cancelled: set[tuple[Any, Any]] = set()
        first_seq: dict[tuple[Any, Any], int] = {}
        for key, events in groups.items():
            first_seq[key[:2]] = min(first_seq.get(key[:2], key[2]), key[2])
            events.sort(key=lambda r: r["fetched_at"])
            final = events[-1]
            if final["trip_cancelled"]:
                cancelled.add(key[:2])
            delays = [r["arrival_delay_s"] for r in events if r["arrival_delay_s"] is not None]
            last[key] = {
                "delay": delays[-1] if delays else None,
                "skipped": final["skipped"],
                "at": max(r["fetched_at"] for r in events),
            }
        for (rt, gtfs, seq, stop), v in last.items():
            if (rt, gtfs) in cancelled or v["skipped"] or v["delay"] is None or stop is None:
                continue
            if seq == first_seq[(rt, gtfs)]:
                continue
            if not MIN_DELAY_S <= v["delay"] <= MAX_DELAY_S:
                continue
            line = line_of(rt) or trip_line.get(gtfs)
            if line is None or line not in mode_of or stop not in stops:
                continue
            key = (mode_of[line], line, stop, time_bucket(v["at"]))
            sums[key][bin_of(v["delay"])] += 1
            seen[(mode_of[line], line)].append(day)
    out: list[dict[str, Any]] = []
    levels = {
        "line_stop_bucket": (True, True),
        "line_stop": (True, False),
        "line_bucket": (False, True),
        "line": (False, False),
    }
    for level, (with_stop, with_bucket) in levels.items():
        pooled: dict[tuple[Any, ...], list[int]] = defaultdict(lambda: [0] * len(BIN_COLUMNS))
        for (mode, line, stop, bucket), c in sums.items():
            dates = seen[(mode, line)]
            if (max(dates) - min(dates)).days + 1 < 28:
                continue
            key = (mode, line, stop if with_stop else None, bucket if with_bucket else None)
            pooled[key] = [a + b for a, b in zip(pooled[key], c, strict=True)]
        for (mode, line, stop, bucket), c in pooled.items():
            if sum(c) >= 30:
                out.append(
                    {
                        "level": level,
                        "mode": mode,
                        "line": line,
                        "stop": stop,
                        "bucket": bucket,
                        "n": sum(c),
                    }
                    | dict(zip(BIN_COLUMNS, c, strict=True))
                )
    return pl.DataFrame(out).cast({c: pl.Int32 for c in ("n", *BIN_COLUMNS)})


def ordered(entries: pl.DataFrame) -> pl.DataFrame:
    return entries.select("level", "mode", "line", "stop", "bucket", "n", *BIN_COLUMNS).sort(
        "level", "mode", "line", "stop", "bucket", nulls_last=True
    )


@pytest.fixture(scope="module")
def archive(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    root = tmp_path_factory.mktemp("archive")
    synthetic_archive(root / "realtime")
    return root / "realtime", feed_zip(root / "feed.zip")


def test_day_summaries_add_up_to_the_direct_fit(archive: tuple[Path, Path]) -> None:
    root, feed = archive
    header, entries = build_line_model(root, TODAY, built_at=1, feed_zip=feed)
    expected = reference_fit(root, feed)
    assert ordered(entries).equals(ordered(expected))
    assert header.days == 40
    assert (header.first_service_date, header.last_service_date) == ("20261112", "20261221")
    assert (header.min_days, header.min_samples, header.entries) == (28, 30, entries.height)
    lines = {(m, ln) for m, ln in entries.select("mode", "line").unique().iter_rows()}
    # GVB:53 spans 20 days only; QBUZZ:m090 spans exactly 28; ARR:23500 has entries at the
    # line levels only (too few arrivals per stop and bucket).
    assert lines == {("tram", "GVB:6"), ("bus", "QBUZZ:m090"), ("bus", "ARR:23500")}
    arr = entries.filter(pl.col("line") == "ARR:23500")
    assert set(arr["level"]) <= {"line_stop", "line_bucket", "line"}
    assert (entries["n"] >= 30).all()
    # Every entry belongs to one line: no entry across lines or modes.
    assert entries["line"].null_count() == 0 and set(entries["level"]) == {
        "line_stop_bucket",
        "line_stop",
        "line_bucket",
        "line",
    }
    # Slicing the fit by line changes nothing.
    paths = [p for _, p in line_fit.summaries_in(root, line_fit.window(TODAY))]
    assert ordered(line_fit.fit_entries(paths, slices=1)).equals(ordered(entries))


def test_back_fill_summarises_only_days_without_a_current_summary(tmp_path: Path) -> None:
    feed = read_feed_lines(feed_zip(tmp_path / "feed.zip"))
    archive = tmp_path / "realtime"
    days = [TODAY - timedelta(days=b) for b in (3, 2, 1)]
    for day in days:
        write_day(
            archive, day, with_first_stops([event(day, local(day, "08:00"), "GVB:6:1", "s1", 10)])
        )
    assert ensure_summaries(archive, line_fit.window(TODAY), feed) == days
    assert ensure_summaries(archive, line_fit.window(TODAY), feed) == []
    # A day whose files changed after its summary is summarised again; a summary of another
    # format counts as missing.
    newer = write_day(
        archive, days[0], [event(days[0], local(days[0], "08:00"), "GVB:6:1", "s1", 99)], "late"
    )  # the same trip and stop as the first file's
    stamp = (day_folder(archive, days[0]) / SUMMARY_NAME).stat().st_mtime_ns + 1000
    os.utime(newer, ns=(stamp, stamp))
    pl.DataFrame({"x": [1]}).write_parquet(day_folder(archive, days[2]) / SUMMARY_NAME)
    assert ensure_summaries(archive, line_fit.window(TODAY), feed) == [days[0], days[2]]
    redone = pl.read_parquet(day_folder(archive, days[0]) / SUMMARY_NAME)
    assert int(redone.select(BIN_COLUMNS).sum_horizontal().sum()) == 1  # one trip, one stop
    # A day that cannot be read is logged and skipped.
    (day_folder(archive, days[1]) / "part-0.parquet").write_bytes(b"not parquet")
    assert ensure_summaries(archive, line_fit.window(TODAY), feed) == []
    assert not any(p.suffix == ".tmp" for p in day_folder(archive, days[1]).iterdir())


def test_an_empty_archive_gives_an_empty_model(tmp_path: Path) -> None:
    header, entries = build_line_model(tmp_path, TODAY, built_at=5)
    assert (header.days, header.first_service_date, header.entries) == (0, None, 0)
    out = tmp_path / "model.arrow"
    write_line_model(out, header, entries)
    read_header, cols = read_line_model(out)
    assert read_header == header and len(cols) == 0


# ---- the model file ------------------------------------------------------------------------------


def small_model() -> tuple[LineDelayModel, pl.DataFrame]:
    counts = [0] * len(BIN_COLUMNS)
    counts[6], counts[7] = 25, 15
    rows = [
        ("line", "tram", "GVB:6", None, None),
        ("line_stop", "tram", "GVB:6", "s1", None),
        ("line_bucket", "tram", "GVB:6", None, "weekend"),
        ("line_stop_bucket", "bus", "QBUZZ:m090", "b1", "weekday-peak"),
    ]
    entries = pl.DataFrame(
        [
            {"level": lv, "mode": m, "line": ln, "stop": s, "bucket": b, "n": 40}
            | dict(zip(BIN_COLUMNS, counts, strict=True))
            for lv, m, ln, s, b in rows
        ],
        schema={
            "level": pl.String, "mode": pl.String, "line": pl.String, "stop": pl.String,
            "bucket": pl.String, "n": pl.Int32, **dict.fromkeys(BIN_COLUMNS, pl.Int32),
        },
    )  # fmt: skip
    header = LineDelayModel(
        built_at=1_797_000_000,
        source=line_fit.SOURCE,
        first_service_date="20261101",
        last_service_date="20261221",
        days=51,
        min_days=28,
        min_samples=30,
        bin_edges_s=LINE_BIN_EDGES_S,
        entries=len(rows),
    )
    return header, entries


def test_the_model_file_round_trips(tmp_path: Path) -> None:
    header, entries = small_model()
    path = tmp_path / "models" / "line-delay-model.arrow"
    write_line_model(path, header, entries)
    assert not path.with_suffix(".arrow.tmp").exists()
    read_header, cols = read_line_model(path)
    assert read_header == header
    assert [cols.key[i] for i in range(len(cols))] == sorted(
        [
            "line|tram|GVB:6||",
            "line_bucket|tram|GVB:6||weekend",
            "line_stop|tram|GVB:6|s1|",
            "line_stop_bucket|bus|QBUZZ:m090|b1|weekday-peak",
        ]
    )
    assert cols.counts.shape == (4, 19) and cols.n.tolist() == [40] * 4
    again_header, frame = read_line_entries(path)
    assert again_header == header and ordered(frame).equals(ordered(entries))


def test_the_header_is_checked() -> None:
    header, _ = small_model()
    data = header.model_dump()
    LineDelayModel.model_validate(json.loads(header.model_dump_json()))
    for bad in (
        {"bin_edges_s": [0, 30, 30]},
        {"bin_edges_s": [0]},
        {"bin_edges_s": list(range(70))},
        {"first_service_date": None},
        {"first_service_date": "20261231"},
        {"days": 0},
        {"min_samples": 0},
        {"entries": -1},
        {"source": ""},
        {"format_version": 2},
    ):
        with pytest.raises(ValueError):
            LineDelayModel.model_validate(data | bad)
    empty = data | {"first_service_date": None, "last_service_date": None, "days": 0}
    assert LineDelayModel.model_validate(empty).days == 0
    with pytest.raises(ValueError):
        line_delay_table(0)


def _bytes(table: pa.Table) -> bytes:
    sink = pa.BufferOutputStream()
    with pa.ipc.new_file(sink, table.schema) as writer:
        writer.write_table(table)
    return bytes(sink.getvalue().to_pybytes())


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda e: e.with_columns(n=pl.lit(41, dtype=pl.Int32)), "sum to n"),
        (
            lambda e: e.with_columns(b0=pl.lit(-1, dtype=pl.Int32), n=pl.lit(39, dtype=pl.Int32)),
            "negative",
        ),
        (lambda e: e.with_columns(level=pl.lit("global")), "level"),
        (lambda e: e.with_columns(mode=pl.lit("rail")), "mode"),
        (lambda e: e.with_columns(bucket=pl.lit("night")), "bucket"),
        (lambda e: e.with_columns(stop=pl.lit("s9")), "stop is given"),
        (lambda e: e.with_columns(bucket=pl.lit(None, dtype=pl.String)), "bucket is given"),
        (lambda e: e.with_columns(line=pl.lit("GVB|6")), "'|'"),
        (lambda e: e.with_columns(line=pl.lit("")), "bytes"),
        (
            lambda e: e.with_columns(n=pl.lit(20, dtype=pl.Int32), b6=pl.lit(5, dtype=pl.Int32)),
            "min_samples",
        ),
        (lambda e: pl.concat([e, e.head(1)]), "each key once"),
    ],
)
def test_the_writer_refuses_entries_that_break_the_contract(
    tmp_path: Path, change: Any, message: str
) -> None:
    header, entries = small_model()
    broken = change(entries)
    header = header.model_copy(update={"entries": broken.height})
    with pytest.raises(LineModelError, match=message):
        write_line_model(tmp_path / "m.arrow", header, broken)


def test_the_reader_refuses_broken_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    header, entries = small_model()
    table = line_model_table(header, entries)
    path = tmp_path / "m.arrow"
    with pytest.raises(LineModelError, match="Arrow"):
        line_model_from_bytes(b"not arrow")
    with pytest.raises(LineModelError, match="header"):
        line_model_from_bytes(_bytes(table.replace_schema_metadata({})))
    bad_json = {LINE_DELAY_METADATA_KEY: '{"format_version": 1}'}
    with pytest.raises(LineModelError, match="invalid"):
        line_model_from_bytes(_bytes(table.replace_schema_metadata(bad_json)))
    meta = table.schema.metadata
    with pytest.raises(LineModelError, match="schema"):
        line_model_from_bytes(_bytes(table.drop_columns(["b17"]).replace_schema_metadata(meta)))
    with pytest.raises(LineModelError, match="entry count"):
        other = header.model_copy(update={"entries": 3})
        line_model_from_bytes(
            _bytes(
                table.replace_schema_metadata({LINE_DELAY_METADATA_KEY: other.model_dump_json()})
            )
        )
    reversed_rows = table.take(pa.array(range(table.num_rows - 1, -1, -1)))
    with pytest.raises(LineModelError, match="sorted"):
        line_model_from_bytes(_bytes(reversed_rows))
    # Not a regular file, and too large.
    os.mkfifo(tmp_path / "fifo")
    with pytest.raises(LineModelError, match="regular"):
        read_line_model(tmp_path / "fifo")
    path.write_bytes(_bytes(table))
    monkeypatch.setattr("sprinter_data.delays.line_file.MAX_LINE_MODEL_BYTES", 100)
    with pytest.raises(LineModelError, match="too large"):
        read_line_model(path)
    with pytest.raises(OSError):
        read_line_model(tmp_path / "missing.arrow")


def _model_ipc(
    table: pa.Table,
    compression: str | None = None,
    *,
    chunk: int | None = None,
    options: pa.ipc.IpcWriteOptions | None = None,
    custom_metadata: dict[str, str] | None = None,
) -> bytes:
    sink = pa.BufferOutputStream()
    opts = options or pa.ipc.IpcWriteOptions(compression=compression)
    with pa.ipc.new_file(sink, table.schema, options=opts) as writer:
        for batch in table.to_batches(max_chunksize=chunk):
            writer.write_batch(batch, custom_metadata=custom_metadata)
    return bytes(sink.getvalue().to_pybytes())


@pytest.mark.parametrize("codec", ["zstd", "lz4"])
def test_the_reader_refuses_compressed_batches_before_inflating_them(
    codec: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As the overlay's reader (``sprinter_data.arrow_ipc``): a compressed body, the legacy V4
    codec marker, message custom metadata and too many rows in one batch are refused from the
    messages' metadata, before any batch is decoded."""
    from test_realtime import _without_body_compression_as_v4

    header, entries = small_model()
    table = line_model_table(header, entries)
    decoded: list[object] = []
    read_record_batch = pa.ipc.read_record_batch

    def recording(*args: Any, **kwargs: Any) -> Any:
        decoded.append(args[0])
        return read_record_batch(*args, **kwargs)

    monkeypatch.setattr(pa.ipc, "read_record_batch", recording)
    assert len(line_model_from_bytes(_model_ipc(table))[1]) == 4
    assert len(decoded) == 1
    decoded.clear()
    compressed = _model_ipc(table, codec)
    with pytest.raises(LineModelError, match="compressed record batch"):
        line_model_from_bytes(compressed)
    legacy = _without_body_compression_as_v4(
        _model_ipc(table, codec, custom_metadata={"ARROW:experimental_compression": codec.upper()})
    )
    with pytest.raises(LineModelError, match="metadata version is not V5"):
        line_model_from_bytes(legacy)
    with pytest.raises(LineModelError, match="message with custom metadata"):
        line_model_from_bytes(_model_ipc(table, custom_metadata={"note": "x"}))
    v4 = pa.ipc.IpcWriteOptions(metadata_version=pa.ipc.MetadataVersion.V4)
    with pytest.raises(LineModelError, match="metadata version is not V5"):
        line_model_from_bytes(_model_ipc(table, options=v4))
    # Rows are counted per batch from the metadata: one batch over the cap, or the sum of two.
    monkeypatch.setattr("sprinter_data.delays.line_file.MAX_LINE_MODEL_ROWS", 3)
    with pytest.raises(LineModelError, match="too many rows"):
        line_model_from_bytes(_model_ipc(table))
    with pytest.raises(LineModelError, match="too many rows"):
        line_model_from_bytes(_model_ipc(table, chunk=2))
    monkeypatch.setattr("sprinter_data.delays.line_file.MAX_LINE_MODEL_BATCHES", 1)
    with pytest.raises(LineModelError, match="too many record batches"):
        line_model_from_bytes(_model_ipc(table, chunk=2))
    assert decoded == []


def test_the_reader_accepts_only_the_contracts_bin_edges() -> None:
    """Edges beyond a float (±1e400) or finite but absurd (±1e308) would break the chance or
    the index: the reader and the writer accept only ``LINE_BIN_EDGES_S``."""
    header, entries = small_model()
    for edges in (
        [-(10**400), *range(1, 19), 10**400],
        [-(10**308), *range(1, 19), 10**308],
        [*LINE_BIN_EDGES_S[:-1], 7201],
    ):
        other = header.model_copy(update={"bin_edges_s": edges})
        with pytest.raises(LineModelError, match="bin edges"):
            line_model_from_bytes(_model_ipc(line_model_table(other, entries)))
        with pytest.raises(LineModelError, match="bin edges"):
            write_line_model(Path("/nonexistent/never-written.arrow"), other, entries)
    assert line_model_from_bytes(_model_ipc(line_model_table(header, entries)))[0] == header


def test_the_writer_removes_its_stale_temporary_files(tmp_path: Path) -> None:
    header, entries = small_model()
    target = tmp_path / "line-delay-model.arrow"
    old = tmp_path / ".line-delay-model.arrow-killed.tmp"
    young = tmp_path / ".line-delay-model.arrow-writing.tmp"
    other = tmp_path / ".other-model.arrow-x.tmp"
    for f in (old, young, other):
        f.write_bytes(b"partial")
    hours_ago = time.time() - 2 * 3600
    os.utime(old, (hours_ago, hours_ago))
    os.utime(other, (hours_ago, hours_ago))
    write_line_model(target, header, entries)
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(
        [target.name, young.name, other.name]
    )


def test_a_directory_named_like_a_stale_summary_does_not_stop_the_summary(tmp_path: Path) -> None:
    """Cleaning up stale temporary summaries skips what is not a file: a directory with such a
    name (only someone with write access to the volume could make one) is left alone, and the
    day's summary is still written."""
    folder = tmp_path / "date=2026-12-01"
    folder.mkdir()
    odd = folder / f".{line_fit.SUMMARY_PREFIX}-odd.tmp"
    odd.mkdir()
    hours_ago = time.time() - 2 * 3600
    os.utime(odd, (hours_ago, hours_ago))
    written = line_fit.write_summary(folder, pl.DataFrame({"x": [1]}))
    assert written.is_file() and odd.is_dir()


def test_the_reader_refuses_oversized_schema_metadata_before_parsing_the_header() -> None:
    """Schema metadata over ``MAX_SCHEMA_METADATA_BYTES`` is refused before any header is
    parsed (a JSON header costs many times its size in memory to parse)."""
    from sprinter_data import arrow_ipc

    header, entries = small_model()
    table = line_model_table(header, entries)
    meta = dict(table.schema.metadata or {})
    padded = {**meta, b"padding": b" " * arrow_ipc.MAX_SCHEMA_METADATA_BYTES}
    with pytest.raises(LineModelError, match="schema metadata too large"):
        line_model_from_bytes(_bytes(table.replace_schema_metadata(padded)))
    huge = {LINE_DELAY_METADATA_KEY: "[" + "0," * 40_000 + "0]"}
    with pytest.raises(LineModelError, match="schema metadata too large"):
        line_model_from_bytes(_bytes(table.replace_schema_metadata(huge)))
    assert len(line_model_from_bytes(_bytes(table))[1]) == table.num_rows


# ---- the command line ----------------------------------------------------------------------------


def test_the_command_line_fits_and_prints_coverage(
    archive: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root, feed = archive
    out = tmp_path / "line-delay-model.arrow"
    argv = ["--archive", str(root), "--feed", str(feed), "--out", str(out), "--today", "2026-12-22"]
    assert line_fit.main(argv) == 0
    fitted = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert fitted["days"] == 40
    assert fitted["modes"]["metro"] == {
        "lines": 0,
        "entries": {"line_stop_bucket": 0, "line_stop": 0, "line_bucket": 0, "line": 0},
        "samples": 0,
    }
    assert fitted["modes"]["tram"]["lines"] == 1 and fitted["modes"]["bus"]["lines"] == 2
    assert line_fit.main(["--summary", "--out", str(out)]) == 0
    assert json.loads(capsys.readouterr().out) == fitted
    assert line_fit.main([]) == 2


def test_the_fit_by_hand_waits_for_the_workers_heavy_job(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """On a data directory (its archive at ``<data>/archive/realtime``) the fit takes the
    worker's heavy-job lock, saying so while it waits; elsewhere it takes none."""
    import threading

    from sprinter_data.heavy_lock import HeavyJobLock
    from sprinter_data.settings import DataPaths

    data = DataPaths(tmp_path / "data")
    day = TODAY - timedelta(days=1)
    rows = with_first_stops([event(day, local(day, "08:00"), "GVB:6:1", "s1", 10)])
    write_day(data.archive, day, rows)
    feed = feed_zip(tmp_path / "feed.zip")
    assert line_fit.lock_for(data.archive) == data.heavy_lock
    assert line_fit.lock_for(tmp_path / "elsewhere") is None

    worker = HeavyJobLock(data.heavy_lock)  # the worker's nightly job holds it
    worker.acquire()
    result: list[int] = []
    argv = ["--archive", str(data.archive), "--feed", str(feed)]
    argv += ["--out", str(data.line_delay_model), "--today", TODAY.isoformat()]
    fit = threading.Thread(target=lambda: result.append(line_fit.main(argv)))
    fit.start()
    said = ""
    for _ in range(100):
        said += capsys.readouterr().err
        if "waiting" in said:
            break
        time.sleep(0.05)
    assert "waiting: another heavy job holds" in said and str(data.heavy_lock) in said
    assert fit.is_alive() and not data.line_delay_model.exists()
    worker.release()
    fit.join(30)
    assert result == [0] and data.line_delay_model.is_file()


def test_the_window_is_the_days_before_today() -> None:
    days = line_fit.window(TODAY)
    assert (days[0], days[-1], len(days)) == (date(2026, 10, 27), date(2026, 12, 21), 56)
    assert datetime(2026, 12, 21, tzinfo=UTC).date() in days
