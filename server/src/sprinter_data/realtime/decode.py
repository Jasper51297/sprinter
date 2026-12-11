"""Decode OVapi GTFS-Realtime trip updates, including the OVapi extensions, into plain records.

What the feeds actually contain (observed 2026-12-11, see docs/data-sources.md section 2):

- ``trainUpdates``: rail only. ``stop_sequence`` is *never* set; stops carry ``stop_id`` (a GTFS
  platform stop) and the OVapi ``station_id`` (lowercase IFF code) plus ``scheduled_track`` /
  ``actual_track``. Passing points appear as ``SKIPPED`` stops without times.
- ``tripUpdates``: everything else. ``stop_sequence`` and ``stop_id`` are set, no tracks. GVB
  metro trips carry no OVapi ``realtime_trip_id``, only the GTFS ``trip_id``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from google.protobuf.message import DecodeError

from .proto import gtfs_realtime_OVapi_pb2 as ovapi_pb2
from .proto import gtfs_realtime_pb2 as rt_pb2

# GTFS-RT enum values (gtfs-realtime.proto).
TRIP_CANCELED = 3
STOP_SKIPPED = 1
STOP_NO_DATA = 2


class FeedDecodeError(ValueError):
    """The payload is not a GTFS-Realtime FeedMessage."""


@dataclass(frozen=True)
class RtStop:
    seq: int | None
    stop_id: str | None
    station_code: str | None
    arrival_delay_s: int | None
    departure_delay_s: int | None
    scheduled_track: str | None
    actual_track: str | None
    skipped: bool
    no_data: bool


@dataclass(frozen=True)
class RtTrip:
    trip_id: str | None
    start_date: str | None
    realtime_trip_id: str | None
    train_number: str | None
    cancelled: bool
    stops: tuple[RtStop, ...]


@dataclass(frozen=True)
class DecodedFeed:
    timestamp: int | None
    trips: tuple[RtTrip, ...]


def _text(value: str) -> str | None:
    value = value.strip()
    return value or None


def _delay(event: Any) -> int | None:
    return int(event.delay) if event.HasField("delay") else None


def _stop(update: Any) -> RtStop:
    ext = update.Extensions[ovapi_pb2.ovapi_stop_time_update]
    station = _text(ext.station_id)
    return RtStop(
        seq=int(update.stop_sequence) if update.HasField("stop_sequence") else None,
        stop_id=_text(update.stop_id),
        station_code=station.lower() if station else None,
        arrival_delay_s=_delay(update.arrival) if update.HasField("arrival") else None,
        departure_delay_s=_delay(update.departure) if update.HasField("departure") else None,
        scheduled_track=_text(ext.scheduled_track),
        actual_track=_text(ext.actual_track),
        skipped=update.schedule_relationship == STOP_SKIPPED,
        no_data=update.schedule_relationship == STOP_NO_DATA,
    )


def decode_feed(data: bytes) -> DecodedFeed:
    message = rt_pb2.FeedMessage()
    try:
        message.ParseFromString(data)
    except DecodeError as exc:
        raise FeedDecodeError("not a GTFS-Realtime FeedMessage") from exc
    trips: list[RtTrip] = []
    for entity in message.entity:
        if not entity.HasField("trip_update"):
            continue
        update = entity.trip_update
        descriptor = update.trip
        ext = descriptor.Extensions[ovapi_pb2.ovapi_tripdescriptor]
        trips.append(
            RtTrip(
                trip_id=_text(descriptor.trip_id),
                start_date=_text(descriptor.start_date),
                realtime_trip_id=_text(ext.realtime_trip_id),
                train_number=_text(ext.trip_short_name),
                cancelled=descriptor.schedule_relationship == TRIP_CANCELED,
                stops=tuple(_stop(s) for s in update.stop_time_update),
            )
        )
    timestamp = int(message.header.timestamp) if message.header.HasField("timestamp") else None
    return DecodedFeed(timestamp=timestamp, trips=tuple(trips))
