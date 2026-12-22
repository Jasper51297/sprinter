"""OVapi realtime: poller etiquette, decoding with the OVapi extensions, snapshot mapping,
overlay and archive. Feeds are synthetic FeedMessages built here, shaped after the real ones
(trainUpdates: no stop_sequence, IFF station ids and tracks; tripUpdates: stop_sequence, no ids
for GVB metro)."""

from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import polars as pl
import pytest

from sprinter_contracts.realtime import OVERLAY_FILE, RealtimeOverlay
from sprinter_data.realtime import archive as archive_mod
from sprinter_data.realtime.decode import FeedDecodeError, decode_feed
from sprinter_data.realtime.overlay import FeedSnapshot, SnapshotIndex, build_overlay
from sprinter_data.realtime.overlay_file import read_overlay_model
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

    overlay_path = tmp_path / "runtime" / OVERLAY_FILE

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
    assert read_overlay_model(overlay_path) == results[4]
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
    ic3570 = index.row_of("T_IC3570@20261211")
    assert ic3570 is not None and index.rows_of(["T_IC3570@20261211", "nope"])[1] == -1
    # T_IC3570 runs 14:34-15:00 local (13:34-14:00 UTC) on 2026-12-11.
    noon_utc = 1_796_990_400  # 2026-12-11T12:00:00Z (13:00 local)
    assert index.runs_between(ic3570, noon_utc, noon_utc + 3 * 3600)
    assert not index.runs_between(ic3570, noon_utc + 4 * 3600, noon_utc + 7 * 3600)


# ---- the overlay file ---------------------------------------------------------------------------


def _model(trips: list[dict[str, Any]]) -> RealtimeOverlay:
    return RealtimeOverlay.model_validate(
        {"as_of": 1_797_000_000, "snapshot_id": "s", "sources": [], "trips": trips}
    )


def test_overlay_file_round_trip(tmp_path: Path) -> None:
    from sprinter_data.realtime.overlay_file import read_overlay, write_overlay

    overlay = _model(
        [
            {"trip_id": "b@1", "stops": [
                {"seq": 3, "arrival_delay_s": -60, "actual_platform_code": "5a"},
                {"seq": 1, "departure_delay_s": 120, "skipped": True},
            ]},
            {"trip_id": "a@1", "cancelled": True},
        ]
    )  # fmt: skip
    path = tmp_path / OVERLAY_FILE
    write_overlay(path, overlay)
    first = path.read_bytes()
    write_overlay(path, overlay)
    assert path.read_bytes() == first  # deterministic
    back = read_overlay_model(path)
    assert [t.trip_id for t in back.trips] == ["a@1", "b@1"]  # sorted by trip id, then seq
    assert back.trips[0].cancelled and back.trips[0].stops == []
    assert [s.seq for s in back.trips[1].stops] == [1, 3]
    assert back.trips[1].stops[1].arrival_delay_s == -60
    assert back.trips[1].stops[1].departure_delay_s is None
    cols = read_overlay(path)
    assert (cols.trip_count, cols.stop_count, cols.as_of) == (2, 2, 1_797_000_000)
    assert cols.stop_start.tolist() == [0, 0, 2] and cols.cancelled.tolist() == [1, 0]
    assert [cols.platform_code[i] for i in range(2)] == [None, "5a"]


def test_overlay_writer_and_reader_refuse_what_breaks_the_contract(tmp_path: Path) -> None:
    import pyarrow as pa

    from sprinter_contracts.realtime import OVERLAY_METADATA_KEY
    from sprinter_data.realtime import overlay_file as of

    with pytest.raises(of.OverlayFileError, match="twice"):
        of.overlay_table(_model([{"trip_id": "a@1"}, {"trip_id": "a@1"}]))
    with pytest.raises(of.OverlayFileError, match="seq twice"):
        of.overlay_table(_model([{"trip_id": "a@1", "stops": [{"seq": 1}, {"seq": 1}]}]))

    good = of.overlay_table(
        _model([{"trip_id": "a@1", "stops": [{"seq": 1}, {"seq": 2}]}, {"trip_id": "b@1"}])
    )

    def ipc(table: pa.Table) -> bytes:
        sink = pa.BufferOutputStream()
        with pa.ipc.new_file(sink, table.schema) as writer:
            writer.write_table(table)
        return bytes(sink.getvalue().to_pybytes())

    def changed(column: str, values: list[Any]) -> bytes:
        i = good.schema.get_field_index(column)
        return ipc(
            good.set_column(i, good.schema.field(i), pa.array(values, good.schema.field(i).type))
        )

    cases = {
        "not a valid Arrow": b"nonsense",
        "schema": ipc(good.drop_columns(["skipped"])),
        "no overlay header": ipc(good.replace_schema_metadata({})),
        "invalid overlay header": ipc(good.replace_schema_metadata({OVERLAY_METADATA_KEY: "{}"})),
        "null": changed("seq", [1, None, -1]),
        "not consecutive": changed("trip_id", ["a@1", "b@1", "a@1"]),
        "cancelled differs": changed("cancelled", [0, 1, 0]),
        "only row": changed("seq", [1, -1, -1]),
        "sorted by seq": changed("seq", [2, 1, -1]),
        "skipped is not": changed("skipped", [2, 0, 0]),
    }
    cases["arrival_delay_s out of range"] = ipc(
        pa.table(
            {**{n: good.column(n) for n in good.column_names},
             "arrival_delay_s": pa.array([99999, 0, 0], pa.int32()),
             "arrival_delay_known": pa.array([1, 0, 0], pa.uint8())},
            schema=good.schema,
        )
    )  # fmt: skip
    for message, data in cases.items():
        with pytest.raises(of.OverlayFileError, match=message):
            of.overlay_from_bytes(data)


def _overlay_ipc(table: Any, compression: str | None = None, chunk: int | None = None) -> bytes:
    """``table`` as an Arrow IPC file written by pyarrow, its bodies compressed or not."""
    import pyarrow as pa

    sink = pa.BufferOutputStream()
    options = pa.ipc.IpcWriteOptions(compression=compression)
    with pa.ipc.new_file(sink, table.schema, options=options) as writer:
        writer.write_table(table, max_chunksize=chunk)
    return bytes(sink.getvalue().to_pybytes())


def _three_rows() -> Any:
    from sprinter_data.realtime import overlay_file as of

    return of.overlay_table(
        _model([{"trip_id": "a@1", "stops": [{"seq": 1}, {"seq": 2}]}, {"trip_id": "b@1"}])
    )


def test_overlay_reader_refuses_oversized_schema_metadata() -> None:
    from sprinter_data import arrow_ipc
    from sprinter_data.realtime import overlay_file as of

    table = _three_rows()
    meta = dict(table.schema.metadata or {})
    padded = {**meta, b"padding": b" " * arrow_ipc.MAX_SCHEMA_METADATA_BYTES}
    with pytest.raises(of.OverlayFileError, match="schema metadata too large"):
        of.overlay_from_bytes(_overlay_ipc(table.replace_schema_metadata(padded)))
    assert of.overlay_from_bytes(_overlay_ipc(table)).stop_count == 2


def test_overlay_reader_reads_the_file_once_within_its_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One read of at most the cap + 1 bytes: a file one byte over the cap is refused, one at
    the cap is read (a sparse file of the real cap + 1 too)."""
    from sprinter_data.realtime import overlay_file as of

    path = tmp_path / OVERLAY_FILE
    data = _overlay_ipc(_three_rows())
    path.write_bytes(data)
    monkeypatch.setattr(of, "MAX_OVERLAY_BYTES", len(data))
    assert of.read_overlay(path).stop_count == 2
    assert read_overlay_model(path).trips[0].trip_id == "a@1"
    monkeypatch.setattr(of, "MAX_OVERLAY_BYTES", len(data) - 1)
    with pytest.raises(of.OverlayFileError, match="too large"):
        of.read_overlay(path)
    with pytest.raises(of.OverlayFileError, match="too large"):
        read_overlay_model(path)
    monkeypatch.undo()
    with path.open("wb") as f:
        f.truncate(of.MAX_OVERLAY_BYTES + 1)
    with pytest.raises(of.OverlayFileError, match="too large"):
        of.read_overlay(path)


@pytest.mark.parametrize("codec", ["zstd", "lz4"])
def test_overlay_reader_refuses_compressed_batches_before_inflating_them(
    codec: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """pyarrow's compressed IPC bodies are refused from the message metadata, before any batch
    is decoded (so before anything is inflated), even when the body is garbage; the same table
    uncompressed is read. The schema is checked before that."""
    import pyarrow as pa

    from sprinter_data.realtime import overlay_file as of

    table = _three_rows()
    plain = _overlay_ipc(table)
    compressed = _overlay_ipc(table, codec)
    decoded: list[object] = []
    read_record_batch = pa.ipc.read_record_batch

    def recording(*args: Any, **kwargs: Any) -> Any:
        decoded.append(args[0])
        return read_record_batch(*args, **kwargs)

    monkeypatch.setattr(pa.ipc, "read_record_batch", recording)
    assert of.overlay_from_bytes(plain).stop_count == 2
    assert len(decoded) == 1
    decoded.clear()
    with pytest.raises(of.OverlayFileError, match="compressed record batch"):
        of.overlay_from_bytes(compressed)
    # The compressed body overwritten with garbage: refused the same way.
    stream = pa.ipc.MessageReader.open_stream(pa.BufferReader(pa.py_buffer(compressed)[8:]))
    stream.read_next_message()
    body = stream.read_next_message().body.to_pybytes()
    assert compressed.count(body) == 1
    at = compressed.index(body)
    garbage = compressed[:at] + b"\xab" * len(body) + compressed[at + len(body) :]
    with pytest.raises(of.OverlayFileError, match="compressed record batch"):
        of.overlay_from_bytes(garbage)
    wrong = _overlay_ipc(table.drop_columns(["skipped"]), codec)
    with pytest.raises(of.OverlayFileError, match="schema does not match"):
        of.overlay_from_bytes(wrong)
    assert decoded == []


def test_overlay_reader_caps_rows_and_batches(monkeypatch: pytest.MonkeyPatch) -> None:
    from sprinter_data.realtime import overlay_file as of

    table = _three_rows()
    one_each = _overlay_ipc(table, chunk=1)
    whole = of.overlay_from_bytes(_overlay_ipc(table))
    split = of.overlay_from_bytes(one_each)  # three batches read as one table
    assert (split.trip_count, split.stop_count) == (whole.trip_count, whole.stop_count)
    assert split.stop_start.tolist() == whole.stop_start.tolist()
    monkeypatch.setattr(of, "MAX_OVERLAY_BATCHES", 2)
    with pytest.raises(of.OverlayFileError, match="too many record batches"):
        of.overlay_from_bytes(one_each)
    monkeypatch.setattr(of, "MAX_OVERLAY_BATCHES", 3)
    monkeypatch.setattr(of, "MAX_OVERLAY_ROWS", 2)
    for data in (one_each, _overlay_ipc(table)):
        with pytest.raises(of.OverlayFileError, match="too many rows"):
            of.overlay_from_bytes(data)
    monkeypatch.setattr(of, "MAX_OVERLAY_ROWS", 3)
    assert of.overlay_from_bytes(one_each).stop_count == 2


def test_record_batch_metadata_is_read_with_bounds() -> None:
    import pyarrow as pa

    from sprinter_data.realtime import overlay_file as of

    data = _overlay_ipc(_three_rows())
    stream = pa.ipc.MessageReader.open_stream(pa.BufferReader(pa.py_buffer(data)[8:]))
    schema = stream.read_next_message().metadata.to_pybytes()
    batch = stream.read_next_message().metadata.to_pybytes()
    assert of._message_metadata(batch, of._RECORD_BATCH) == (3, False)
    assert of._message_metadata(schema, of._SCHEMA) == (0, False)
    for bad in (schema, batch[:6], b"", b"\xff" * 16):
        with pytest.raises(ValueError):
            of._message_metadata(bad, of._RECORD_BATCH)
    with pytest.raises(ValueError):
        of._message_metadata(batch, of._SCHEMA)
    with pytest.raises(of.OverlayFileError, match="not a valid Arrow IPC file"):
        of.overlay_from_bytes(data[:8] + data[16:])  # the stream does not start with a message

    def parts(blob: bytes) -> tuple[bytes, bytes]:
        """An IPC file's stream (after the magic) and its footer with length and magic."""
        footer_at = len(blob) - 10 - int.from_bytes(blob[-10:-6], "little")
        return blob[8:footer_at], blob[footer_at:]

    # The batches read are the stream's, so it must hold exactly the batches the footer lists.
    one, three = parts(data), parts(_overlay_ipc(_three_rows(), chunk=1))
    spliced = {
        "unexpected message": data[:8] + three[0] + one[1],
        "batches differ from the footer": data[:8] + one[0] + three[1],
    }
    for message, blob in spliced.items():
        with pytest.raises(of.OverlayFileError, match=message):
            of.overlay_from_bytes(blob)


def _without_body_compression_as_v4(data: bytes) -> bytes:
    """``data`` (an IPC file written with compression) with each record batch message's
    ``BodyCompression`` taken out of its flatbuffer and its metadata version set to V4: the
    legacy form, where only the message's custom metadata names the codec."""

    def number(blob: bytes | bytearray, at: int, width: int, signed: bool = False) -> int:
        return int.from_bytes(blob[at : at + width], "little", signed=signed)

    def entry(meta: bytes | bytearray, table: int, slot: int) -> tuple[int, int]:
        """(where the vtable entry of ``slot`` lies, where the field lies; 0 when absent)."""
        vtable = table - number(meta, table, 4, signed=True)
        at = vtable + 4 + 2 * slot
        offset = number(meta, at, 2) if 4 + 2 * slot + 2 <= number(meta, vtable, 2) else 0
        return at, (table + offset if offset else 0)

    out = bytearray(data)
    pos = 8
    while number(out, pos, 4) == 0xFFFFFFFF and number(out, pos + 4, 4):
        start, size = pos + 8, number(out, pos + 4, 4)
        meta = out[start : start + size]
        message = number(meta, 0, 4)
        version = entry(meta, message, 0)[1]
        body = entry(meta, message, 3)[1]
        kind, header = entry(meta, message, 1)[1], entry(meta, message, 2)[1]
        if meta[kind] == 3:  # a record batch
            batch = header + number(meta, header, 4)
            compression = entry(meta, batch, 3)[0]
            out[start + compression : start + compression + 2] = b"\x00\x00"
            out[start + version : start + version + 2] = (3).to_bytes(2, "little")
        pos = start + size + (number(meta, body, 8) if body else 0)
    return bytes(out)


def test_overlay_reader_refuses_the_legacy_compression_marker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Arrow C++ inflates the body of a V4 message whose custom metadata names a codec, with
    no ``BodyCompression`` in the record batch. The reader accepts only V5 messages without
    custom metadata, the schema message included, and decodes nothing before."""
    import pyarrow as pa

    from sprinter_data.realtime import overlay_file as of

    table = _three_rows()
    sink = pa.BufferOutputStream()
    options = pa.ipc.IpcWriteOptions(compression="zstd")
    with pa.ipc.new_file(sink, table.schema, options=options) as writer:
        for batch in table.to_batches():
            writer.write_batch(batch, custom_metadata={"ARROW:experimental_compression": "ZSTD"})
    legacy = _without_body_compression_as_v4(bytes(sink.getvalue().to_pybytes()))
    # Arrow itself reads it, inflating the body: only the version and the marker give it away.
    assert pa.ipc.open_file(pa.BufferReader(legacy)).read_all().equals(table)

    decoded: list[object] = []
    read_record_batch = pa.ipc.read_record_batch

    def recording(*args: Any, **kwargs: Any) -> Any:
        decoded.append(args[0])
        return read_record_batch(*args, **kwargs)

    monkeypatch.setattr(pa.ipc, "read_record_batch", recording)
    with pytest.raises(of.OverlayFileError, match="metadata version is not V5"):
        of.overlay_from_bytes(legacy)

    # Uncompressed, but with message custom metadata (V5), or written as V4 throughout.
    sink = pa.BufferOutputStream()
    with pa.ipc.new_file(sink, table.schema) as writer:
        for batch in table.to_batches():
            writer.write_batch(batch, custom_metadata={"note": "x"})
    with pytest.raises(of.OverlayFileError, match="message with custom metadata"):
        of.overlay_from_bytes(bytes(sink.getvalue().to_pybytes()))
    sink = pa.BufferOutputStream()
    v4 = pa.ipc.IpcWriteOptions(metadata_version=pa.ipc.MetadataVersion.V4)
    with pa.ipc.new_file(sink, table.schema, options=v4) as writer:
        writer.write_table(table)
    with pytest.raises(of.OverlayFileError, match="metadata version is not V5"):
        of.overlay_from_bytes(bytes(sink.getvalue().to_pybytes()))
    assert decoded == []
    # The writer's own file is V5 without custom metadata.
    assert of.overlay_from_bytes(_overlay_ipc(table)).stop_count == 2
    assert len(decoded) == 1


_READ_IN_SUBPROCESS = """
import sys
from pathlib import Path
from sprinter_data.realtime.overlay_file import OverlayFileError, read_overlay
for name in sys.argv[1:]:
    try:
        read_overlay(Path(name))
        print("accepted")
    except OverlayFileError:
        print("OverlayFileError")
"""


def test_overlay_reader_refuses_corrupt_arrow_buffers(tmp_path: Path) -> None:
    """String offsets out of range or decreasing, and text that is not UTF-8, inside an
    otherwise well-formed file: refused before any column is read. The files are read in a
    subprocess, so a reader that reads outside a buffer (and crashes) fails this test without
    stopping the test run."""
    import struct
    import subprocess
    import sys

    from sprinter_data.realtime.overlay_file import overlay_bytes

    data = overlay_bytes(
        _model(
            [
                {"trip_id": "AAAA@20261218", "stops": [{"seq": 1, "departure_delay_s": 60}]},
                {"trip_id": "BBBB@20261218", "cancelled": True},
            ]
        )
    )
    offsets = struct.pack("<iii", 0, 13, 26)  # the trip_id column's offsets
    assert data.count(offsets) == 1
    at = data.index(offsets)
    corrupt = {
        "offset past the data": struct.pack("<i", 1 << 20),
        "negative offset": struct.pack("<i", -5),
        "offsets decrease": struct.pack("<i", 30),
    }
    files = []
    for name, value in corrupt.items():
        blob = bytearray(data)
        blob[at + 4 : at + 8] = value
        files.append(tmp_path / f"{name}.arrow")
        files[-1].write_bytes(bytes(blob))
    blob = bytearray(data)
    blob[blob.index(b"AAAA@")] = 0xFF
    files.append(tmp_path / "invalid-utf8.arrow")
    files[-1].write_bytes(bytes(blob))
    files.append(tmp_path / "intact.arrow")
    files[-1].write_bytes(data)
    run = subprocess.run(  # noqa: S603  (this interpreter, the test's own files)
        [sys.executable, "-c", _READ_IN_SUBPROCESS, *map(str, files)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert run.returncode == 0, run.stderr[-2000:]
    assert run.stdout.split() == ["OverlayFileError"] * 4 + ["accepted"]
