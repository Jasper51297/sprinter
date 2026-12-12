"""Europe/Amsterdam local time from a UTC epoch, without a clock or a time-zone database.

The EU rule is fixed: summer time (UTC+2) runs from the last Sunday of March 01:00 UTC to the
last Sunday of October 01:00 UTC; the rest of the year is UTC+1. Local time is only used to
pick a time-of-day bucket (risk and calibration) and to write readable messages.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

DAY_S = 86400

TimeBucket = Literal["weekday-peak", "weekday-offpeak", "weekend"]


def days_from_civil(year: int, month: int, day: int) -> int:
    """Days since 1970-01-01 for a proleptic Gregorian date (H. Hinnant's algorithm)."""
    y = year - 1 if month <= 2 else year
    era = math.floor(y / 400)
    yoe = y - era * 400
    doy = math.floor((153 * (month + (-3 if month > 2 else 9)) + 2) / 5) + day - 1
    doe = yoe * 365 + math.floor(yoe / 4) - math.floor(yoe / 100) + doy
    return era * 146097 + doe - 719468


def civil_from_days(days: int) -> tuple[int, int, int]:
    """The inverse of ``days_from_civil``: (year, month, day)."""
    z = days + 719468
    era = math.floor(z / 146097)
    doe = z - era * 146097
    yoe = math.floor(
        (doe - math.floor(doe / 1460) + math.floor(doe / 36524) - math.floor(doe / 146096)) / 365
    )
    doy = doe - (365 * yoe + math.floor(yoe / 4) - math.floor(yoe / 100))
    mp = math.floor((5 * doy + 2) / 153)
    day = doy - math.floor((153 * mp + 2) / 5) + 1
    month = mp + 3 if mp < 10 else mp - 9
    return yoe + era * 400 + (1 if month <= 2 else 0), month, day


def weekday_of_days(days: int) -> int:
    """0 = Sunday … 6 = Saturday. 1970-01-01 was a Thursday."""
    return (days + 4) % 7


def _last_sunday(year: int, month: int) -> int:
    last_day = (
        days_from_civil(year + 1 if month == 12 else year, 1 if month == 12 else month + 1, 1) - 1
    )
    return last_day - weekday_of_days(last_day)


def amsterdam_offset_s(epoch: float) -> int:
    """UTC offset of Europe/Amsterdam at ``epoch``, in seconds (3600 or 7200)."""
    year, _, _ = civil_from_days(math.floor(epoch / DAY_S))
    start = _last_sunday(year, 3) * DAY_S + 3600
    end = _last_sunday(year, 10) * DAY_S + 3600
    return 7200 if start <= epoch < end else 3600


@dataclass(frozen=True, slots=True)
class LocalTime:
    year: int
    month: int
    day: int
    weekday: int
    """0 = Sunday … 6 = Saturday."""
    second_of_day: float
    """Seconds since local midnight."""


def amsterdam_local(epoch: float) -> LocalTime:
    local = epoch + amsterdam_offset_s(epoch)
    days = math.floor(local / DAY_S)
    year, month, day = civil_from_days(days)
    return LocalTime(year, month, day, weekday_of_days(days), local - days * DAY_S)


def format_local_time(epoch: float) -> str:
    """'HH:MM' in Europe/Amsterdam, for messages."""
    s = amsterdam_local(epoch).second_of_day
    hh = math.floor(s / 3600)
    mm = math.floor((s % 3600) / 60)
    return f"{hh:02d}:{mm:02d}"


PEAK_MORNING_START = 6 * 3600 + 30 * 60
PEAK_MORNING_END = 9 * 3600
PEAK_EVENING_START = 16 * 3600
PEAK_EVENING_END = 18 * 3600 + 30 * 60
"""Weekday peak periods, as seconds of the local day (end exclusive)."""

_PEAKS = ((PEAK_MORNING_START, PEAK_MORNING_END), (PEAK_EVENING_START, PEAK_EVENING_END))


def time_bucket(epoch: float) -> TimeBucket:
    """Mon–Fri 06:30–09:00 and 16:00–18:30 are peak, other weekday times off-peak, Saturday and
    Sunday weekend. Public holidays count as their weekday (v1)."""
    t = amsterdam_local(epoch)
    if t.weekday in (0, 6):
        return "weekend"
    if any(lo <= t.second_of_day < hi for lo, hi in _PEAKS):
        return "weekday-peak"
    return "weekday-offpeak"


_WEEKDAY_MARKS = (
    PEAK_MORNING_START,
    PEAK_MORNING_END,
    PEAK_EVENING_START,
    PEAK_EVENING_END,
    DAY_S,
)


def next_bucket_mark(epoch: float) -> float:
    """The next moment after ``epoch`` at which ``time_bucket`` may change: a weekday's peak
    edges, or the next local midnight. Between ``epoch`` and this moment the bucket is constant."""
    t = amsterdam_local(epoch)
    marks = (DAY_S,) if t.weekday in (0, 6) else _WEEKDAY_MARKS
    mark = next(m for m in marks if m > t.second_of_day)
    guess = epoch + (mark - t.second_of_day)
    # Across a DST switch the local clock jumps: correct by the change in offset.
    return guess - (amsterdam_offset_s(guess) - amsterdam_offset_s(epoch))
