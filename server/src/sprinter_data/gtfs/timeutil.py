"""GTFS time semantics, done once and tested on DST days.

A GTFS stop time like ``25:10:00`` is *not* a clock time. It is an offset from "noon minus
12 hours" of the service date in the agency's timezone. On normal days that is local midnight;
on DST-change days it is not (it is 23:00 or 01:00 local), which is exactly what keeps trips
running through the change correct. See https://gtfs.org/schedule/reference/#stop_timestxt.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

AMSTERDAM = ZoneInfo("Europe/Amsterdam")
_GTFS_TIME = re.compile(r"^(\d{1,3}):([0-5]\d)(?::([0-5]\d))?$")


def parse_service_date(value: str) -> date:
    """Parse 'YYYYMMDD'."""
    if len(value) != 8 or not value.isdigit():
        raise ValueError(f"service date must be YYYYMMDD, got {value!r}")
    return date(int(value[:4]), int(value[4:6]), int(value[6:]))


def gtfs_seconds(value: str) -> int:
    """'25:10:00' or '25:10' -> seconds since the service-day origin. Rejects clock nonsense."""
    match = _GTFS_TIME.match(value.strip())
    if not match:
        raise ValueError(f"not a GTFS time: {value!r}")
    hours, minutes, seconds = int(match[1]), int(match[2]), int(match[3] or 0)
    if hours > 47:
        raise ValueError(f"GTFS time beyond 48h is not supported: {value!r}")
    return hours * 3600 + minutes * 60 + seconds


def service_day_origin(service_date: date, tz: ZoneInfo = AMSTERDAM) -> int:
    """Epoch seconds of 'noon minus 12h' local time on the service date."""
    noon = datetime(service_date.year, service_date.month, service_date.day, 12, tzinfo=tz)
    # Subtract in absolute time. `noon - timedelta(hours=12)` on an aware datetime does
    # wall-clock arithmetic and returns local midnight, which is wrong on DST days.
    return int(noon.timestamp()) - 12 * 3600


def gtfs_time_to_epoch(service_date: date, value: str, tz: ZoneInfo = AMSTERDAM) -> int:
    """Absolute UTC epoch seconds for a GTFS time on a service date."""
    return service_day_origin(service_date, tz) + gtfs_seconds(value)


def epoch_to_local(epoch: int, tz: ZoneInfo = AMSTERDAM) -> datetime:
    """For display and debugging only. The engine never works in local time."""
    return datetime.fromtimestamp(epoch, tz=UTC).astimezone(tz)
