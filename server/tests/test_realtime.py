"""OVapi realtime: poller etiquette, decoding with the OVapi extensions, snapshot mapping,
overlay and archive. Feeds are synthetic FeedMessages built here, shaped after the real ones
(trainUpdates: no stop_sequence, IFF station ids and tracks; tripUpdates: stop_sequence, no ids
for GVB metro)."""

from __future__ import annotations

import asyncio
import json
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import polars as pl
import pytest

from sprinter_contracts.realtime import RealtimeOverlay
from sprinter_data.realtime import archive as archive_mod
from sprinter_data.realtime.decode import FeedDecodeError, decode_feed
from sprinter_data.realtime.overlay import FeedSnapshot, SnapshotIndex, build_overlay
from sprinter_data.realtime.poller import FEEDS, FeedPoller, user_agent
from sprinter_data.realtime.proto import gtfs_realtime_OVapi_pb2 as ov
from sprinter_data.realtime.proto import gtfs_realtime_pb2 as rt
from sprinter_data.realtime.service import RealtimeService
from sprinter_data.snapshot.arrow_io import read_snapshot

REPO = Path(__file__).resolve().parents[2]
SAMPLE = REPO / "data/fixtures/snapshots/contract-sample"


def add_trip(
    msg: Any,
    *,
    trip_id: str,
    start_date: str = "20261211",
    realtime_trip_id: str | None = None,
    short_name: str | None = None,
    cancelled: bool = False,
) -> Any:
    entity = msg.entity.add()
    entity.id = trip_id
    tu = entity.trip_update
    tu.trip.trip_id = trip_id
    tu.trip.start_date = start_date
    if cancelled:
        tu.trip.schedule_relationship = rt.TripDescriptor.CANCELED
    ext = tu.trip.Extensions[ov.ovapi_tripdescriptor]
    if realtime_trip_id:
        ext.realtime_trip_id = realtime_trip_id
    if short_name:
        ext.trip_short_name = short_name
    return tu


def add_stop(
    tu: Any,
    *,
    seq: int | None = None,
    stop_id: str | None = None,
    station: str | None = None,
    arrival_delay: int | None = None,
    departure_delay: int | None = None,
    scheduled_track: str | None = None,
    actual_track: str | None = None,
    relationship: int = 0,
) -> None:
    stu = tu.stop_time_update.add()
    if seq is not None:
        stu.stop_sequence = seq
    if stop_id:
        stu.stop_id = stop_id
    if arrival_delay is not None:
        stu.arrival.delay = arrival_delay
    if departure_delay is not None:
        stu.departure.delay = departure_delay
    stu.schedule_relationship = relationship
    ext = stu.Extensions[ov.ovapi_stop_time_update]
    if station:
        ext.station_id = station
    if scheduled_track:
        ext.scheduled_track = scheduled_track
    if actual_track:
        ext.actual_track = actual_track


def train_feed(delay: int = 120) -> bytes:
    msg = rt.FeedMessage()
    msg.header.gtfs_realtime_version = "1.0"
    msg.header.timestamp = 1_797_029_000
    tu = add_trip(msg, trip_id="999", realtime_trip_id="IFF:IC:3567", short_name="3567")
    # Utrecht: departure delayed, track changed 5a -> 7 (stop_id of the new platform).
    add_stop(
        tu,
        stop_id="ut-7",
        station="UT",
        departure_delay=delay,
        scheduled_track="5a",
        actual_track="7",
    )
    # A passing point: SKIPPED, unknown stop, no times -> dropped.
    add_stop(tu, stop_id="passing-1", relationship=1)
    # Amsterdam: arrival delay, same track (case differs) -> no platform change.
    add_stop(
        tu,
        stop_id="asd-4",
        station="asd",
        arrival_delay=delay,
        scheduled_track="4",
        actual_track="4",
    )
    # Second train cancelled; matched by realtime id even though the GTFS trip id differs.
    add_trip(msg, trip_id="other", realtime_trip_id="IFF:IC:3570", cancelled=True)
    # Added train, not in the snapshot.
    add_trip(msg, trip_id="2026-12-11:IFF:ST:37028", realtime_trip_id="IFF:ST:37028")
    # Non-trip entity.
    msg.entity.add().id = "alert-only"
    return bytes(msg.SerializeToString())


def trip_feed() -> bytes:
    msg = rt.FeedMessage()
    msg.header.gtfs_realtime_version = "1.0"
    # GVB metro: no OVapi realtime id, matched by GTFS trip id.
    tu = add_trip(msg, trip_id="T_M52")
    add_stop(tu, seq=1, stop_id="asd-m", departure_delay=30)
    add_stop(tu, seq=2, stop_id="asdz-m", arrival_delay=999_999)  # absurd -> dropped
    add_stop(tu, seq=3, stop_id="x", relationship=2)  # NO_DATA, unknown seq
    # A bus nobody asked for.
    add_trip(msg, trip_id="bus-1", realtime_trip_id="ARR:1:1")
    return bytes(msg.SerializeToString())


@pytest.fixture(scope="module")
def index() -> SnapshotIndex:
    manifest, tables = read_snapshot(SAMPLE)
    return SnapshotIndex(manifest.snapshot_id, tables)


# ---- decode -------------------------------------------------------------------------------------


def test_decode_reads_ovapi_extensions() -> None:
    feed = decode_feed(train_feed())
    assert feed.timestamp == 1_797_029_000
    assert len(feed.trips) == 3
    first = feed.trips[0]
    assert first.realtime_trip_id == "IFF:IC:3567"
    assert first.train_number == "3567"
    assert first.cancelled is False
    ut, passing, asd = first.stops
    assert ut.seq is None
    assert ut.station_code == "ut"
    assert (ut.scheduled_track, ut.actual_track) == ("5a", "7")
    assert ut.departure_delay_s == 120
    assert ut.arrival_delay_s is None
    assert passing.skipped and passing.station_code is None
    assert asd.arrival_delay_s == 120
    assert feed.trips[1].cancelled is True


def test_decode_rejects_garbage() -> None:
    with pytest.raises(FeedDecodeError):
        decode_feed(b"\xff\xff\xff not protobuf")
    assert decode_feed(b"").trips == ()


# ---- overlay ------------------------------------------------------------------------------------


def test_overlay_maps_trips_stops_and_platforms(index: SnapshotIndex) -> None:
    feeds = [
        FeedSnapshot("tripUpdates", decode_feed(trip_feed()), 1_797_029_010),
        FeedSnapshot("trainUpdates", decode_feed(train_feed()), 1_797_029_020),
    ]
    # A full-day horizon: this test is about mapping, not about which trips are in range.
    overlay = build_overlay(index, feeds, as_of=1_797_029_030, horizon_past_s=86_400)
    assert overlay.snapshot_id == "contract-sample-v1"
    assert [s.name for s in overlay.sources] == ["tripUpdates", "trainUpdates"]
    trips = {t.trip_id: t for t in overlay.trips}
    assert sorted(trips) == ["T_IC3567@20261211", "T_IC3570@20261211", "T_M52@20261211"]

    ic = trips["T_IC3567@20261211"]
    assert [s.seq for s in ic.stops] == [1, 2]
    assert ic.stops[0].departure_delay_s == 120
    assert ic.stops[0].actual_platform_code == "7"
    assert ic.stops[1].arrival_delay_s == 120
    assert ic.stops[1].actual_platform_code is None

    assert trips["T_IC3570@20261211"].cancelled is True
    assert trips["T_IC3570@20261211"].stops == []

    metro = trips["T_M52@20261211"]
    assert [(s.seq, s.departure_delay_s, s.arrival_delay_s) for s in metro.stops] == [(1, 30, None)]
    RealtimeOverlay.model_validate_json(overlay.model_dump_json())


def test_resolve_prefers_exact_gtfs_trip_and_handles_missing_ids(index: SnapshotIndex) -> None:
    feed = decode_feed(train_feed())
    assert index.resolve(feed.trips[0]) == [0]
    no_date = type(feed.trips[0])(
        trip_id="T_IC3567",
        start_date=None,
        realtime_trip_id=None,
        train_number=None,
        cancelled=False,
        stops=(),
    )
    assert index.resolve(no_date) == []
    exact = no_date.__class__(
        trip_id="T_IC3567",
        start_date="20261211",
        realtime_trip_id="IFF:IC:3567",
        train_number=None,
        cancelled=False,
        stops=(),
    )
    assert index.resolve(exact) == [0]
    gtfs_only = exact.__class__(
        trip_id="T_IC3570",
        start_date="20261211",
        realtime_trip_id="IFF:XX:1",
        train_number=None,
        cancelled=False,
        stops=(),
    )
    assert index.resolve(gtfs_only) == [1]


# ---- poller -------------------------------------------------------------------------------------


class Clock:
    def __init__(self) -> None:
        # 2026-12-11 23:43 local: the contract sample's evening, so the overlay horizon
        # (30 min back, 3 h ahead) covers its late trains but not the 14:34 one.
        self.t = 1_797_029_000.0

    def __call__(self) -> float:
        return self.t


def test_poller_is_polite() -> None:
    clock = Clock()
    seen: list[httpx.Request] = []
    answers = iter(
        [
            httpx.Response(200, content=b"one", headers={"ETag": '"e1"', "Last-Modified": "x"}),
            httpx.Response(304),
            httpx.Response(429, headers={"Retry-After": "300"}),
            httpx.Response(429),
            httpx.Response(503),
            httpx.Response(200, content=b"two"),
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return next(answers)

    async def go() -> list[str]:
        statuses: list[str] = []
        async with FeedPoller(
            "ops@example.org",
            feeds={"trainUpdates": FEEDS["trainUpdates"]},
            transport=httpx.MockTransport(handler),
            monotonic=clock,
            wall_clock=lambda: 1_797_000_000.0,
        ) as poller:
            for step in (0, 10, 60, 60, 300, 600, 1200):
                clock.t += step
                statuses.append((await poller.fetch("trainUpdates")).status)
            assert poller.state["trainUpdates"].history[-1] == "new"
        return statuses

    statuses = asyncio.run(go())
    # first call new; +10 too early (skipped, no request); +60 304; +60 429 (Retry-After 300);
    # +300 429 again (backoff 600); +600 503 (backoff 1200); +1200 new.
    assert statuses == [
        "new",
        "skipped",
        "not-modified",
        "rate-limited",
        "rate-limited",
        "error",
        "new",
    ]
    assert len(seen) == 6
    assert seen[0].headers["User-Agent"] == user_agent("ops@example.org")
    assert "ops@example.org" in seen[0].headers["User-Agent"]
    assert "gzip" in seen[0].headers["Accept-Encoding"]
    assert seen[1].headers["If-None-Match"] == '"e1"'
    assert seen[1].headers["If-Modified-Since"] == "x"


def test_poller_backs_off_on_network_errors() -> None:
    clock = Clock()

    def handler(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    async def go() -> tuple[str, str]:
        async with FeedPoller(
            "c", transport=httpx.MockTransport(handler), monotonic=clock
        ) as poller:
            first = (await poller.fetch("tripUpdates")).status
            clock.t += 61  # still inside the 120 s backoff
            second = (await poller.fetch("tripUpdates")).status
        return first, second

    assert asyncio.run(go()) == ("error", "skipped")


# ---- archive ------------------------------------------------------------------------------------


def test_archive_keeps_only_changes_and_partitions_by_day(tmp_path: Path) -> None:
    arc = archive_mod.RealtimeArchive(tmp_path, clock=lambda: 1_797_029_000.0)
    assert arc.flush() == []
    first = decode_feed(train_feed(120))
    assert arc.record("trainUpdates", first, 1) == 3
    assert arc.record("trainUpdates", first, 2) == 0
    assert arc.record("trainUpdates", decode_feed(train_feed(180)), 3) == 2
    assert arc.record("tripUpdates", decode_feed(trip_feed()), 3) == 2
    assert arc.buffered == 7
    written = arc.flush()
    assert {p.parent.name for p in written} == {"date=2026-12-11"}
    assert arc.buffered == 0

    frame = pl.concat([pl.read_parquet(p) for p in written])
    assert frame.height == 7
    assert frame.schema["arrival_delay_s"] == pl.Int32
    assert set(frame["station_code"].drop_nulls().to_list()) == {"ut", "asd"}

    # A second batch, then compaction merges both into one file.
    assert arc.record("trainUpdates", decode_feed(train_feed(240)), 4) == 2
    arc.flush()
    target = archive_mod.compact_day(tmp_path, date(2026, 12, 11))
    assert target is not None
    assert sorted(p.name for p in target.parent.iterdir()) == ["part-0.parquet"]
    assert pl.read_parquet(target).height == 9
    assert archive_mod.compact_day(tmp_path, date(2026, 12, 11)) == target
    assert archive_mod.compact_day(tmp_path, date(2026, 12, 12)) is None

    arc.forget_before("20261212")
    assert arc.record("trainUpdates", decode_feed(train_feed(240)), 5) == 3


# ---- service ------------------------------------------------------------------------------------


def test_service_publishes_overlay_and_archives(tmp_path: Path, index: SnapshotIndex) -> None:
    clock = Clock()
    bodies = {"trainUpdates.pb": train_feed(), "tripUpdates.pb": trip_feed()}
    mode = {"kind": "ok"}

    def handler(request: httpx.Request) -> httpx.Response:
        name = request.url.path.rsplit("/", 1)[-1]
        if mode["kind"] == "garbage":
            return httpx.Response(200, content=b"\xff\xff\xff not protobuf")
        if mode["kind"] == "304":
            return httpx.Response(304)
        return httpx.Response(200, content=bodies[name])

    overlay_path = tmp_path / "runtime" / "overlay.json"

    async def go() -> list[RealtimeOverlay | None]:
        poller = FeedPoller(
            "c", transport=httpx.MockTransport(handler), monotonic=clock, wall_clock=clock
        )
        arc = archive_mod.RealtimeArchive(tmp_path / "archive", clock=clock)
        service = RealtimeService(poller, arc, overlay_path, flush_every_s=60, clock=clock)
        results = [await service.poll_once()]  # no index yet: nothing published
        service.set_index(index)
        clock.t += 30
        results.append(await service.poll_once())  # within 60 s: skipped, nothing new
        clock.t += 31
        results.append(await service.poll_once())
        mode["kind"] = "garbage"
        clock.t += 61
        results.append(await service.poll_once())  # undecodable: ignored
        mode["kind"] = "304"
        clock.t += 16 * 60
        results.append(await service.poll_once())  # nothing new for 16 min: stale feeds dropped
        service.close()
        await poller.aclose()
        return results

    results = asyncio.run(go())
    assert results[0] is None
    assert results[1] is None
    assert results[2] is not None
    # The cancelled 14:34 train ran ~9 h before the test clock: outside the overlay horizon.
    assert len(results[2].trips) == 2
    assert results[3] is None
    assert results[4] is not None
    assert results[4].trips == []
    assert results[4].sources == []
    published = RealtimeOverlay.model_validate(json.loads(overlay_path.read_text(encoding="utf-8")))
    assert published == results[4]
    assert list((tmp_path / "archive").glob("date=*/*.parquet"))


def test_overlay_drops_on_time_trips_and_trips_outside_the_horizon() -> None:
    """Only trips with an actual change, running near `as_of`, go to the phone."""
    from sprinter_contracts.realtime import StopUpdate
    from sprinter_data.realtime import overlay as ov

    assert not ov._changed(StopUpdate(seq=1, arrival_delay_s=0, departure_delay_s=0))
    assert ov._changed(StopUpdate(seq=1, departure_delay_s=60))
    assert ov._changed(StopUpdate(seq=1, actual_platform_code="7"))
    assert ov._changed(StopUpdate(seq=1, skipped=True))
    _, tables = read_snapshot(SAMPLE)
    index = SnapshotIndex("contract-sample-v1", tables)
    ic3570 = index.trip_ids.index("T_IC3570@20261211")
    # T_IC3570 runs 14:34-15:00 local (13:34-14:00 UTC) on 2026-12-11.
    noon_utc = 1_796_990_400  # 2026-12-11T12:00:00Z (13:00 local)
    assert index.runs_between(ic3570, noon_utc, noon_utc + 3 * 3600)
    assert not index.runs_between(ic3570, noon_utc + 4 * 3600, noon_utc + 7 * 3600)
