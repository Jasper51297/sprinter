"""GTFS time semantics, including both 2026 DST changes in Europe/Amsterdam."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from sprinter_data.gtfs.timeutil import (
    epoch_to_local,
    gtfs_seconds,
    gtfs_time_to_epoch,
    parse_service_date,
    service_day_origin,
)

WINTER_DAY = date(2026, 12, 11)  # CET, UTC+1
SPRING_FORWARD = date(2026, 3, 29)  # 02:00 CET -> 03:00 CEST
FALL_BACK = date(2026, 10, 25)  # 03:00 CEST -> 02:00 CET


def test_normal_day_origin_is_local_midnight() -> None:
    origin = service_day_origin(WINTER_DAY)
    assert epoch_to_local(origin).isoformat() == "2026-12-11T00:00:00+01:00"


def test_times_beyond_midnight_land_on_the_next_morning() -> None:
    epoch = gtfs_time_to_epoch(WINTER_DAY, "25:10:00")
    assert epoch_to_local(epoch).isoformat() == "2026-12-12T01:10:00+01:00"


@pytest.mark.parametrize(
    ("day", "origin_local"),
    [
        # noon-12h is 23:00 the previous evening when the day is 23 hours long...
        (SPRING_FORWARD, "2026-03-28T23:00:00+01:00"),
        # ...and 01:00 when the day is 25 hours long.
        (FALL_BACK, "2026-10-25T01:00:00+02:00"),
    ],
)
def test_dst_day_origin_is_noon_minus_12h(day: date, origin_local: str) -> None:
    assert epoch_to_local(service_day_origin(day)).isoformat() == origin_local


def test_dst_days_keep_noon_at_noon() -> None:
    for day in (SPRING_FORWARD, FALL_BACK):
        assert epoch_to_local(gtfs_time_to_epoch(day, "12:00:00")).hour == 12


def test_spring_forward_morning_train() -> None:
    # A 08:00 departure on spring-forward day is 08:00 CEST = 06:00 UTC.
    epoch = gtfs_time_to_epoch(SPRING_FORWARD, "08:00:00")
    assert epoch_to_local(epoch).isoformat() == "2026-03-29T08:00:00+02:00"


def test_origins_are_noon_to_noon_so_dst_days_differ_in_length() -> None:
    # Origins sit 12 h before local noon, so the origin-to-origin span that contains a DST
    # change is 23 h (spring) or 25 h (autumn); every other span is exactly 24 h.
    def span(day: date) -> int:
        return service_day_origin(day) - service_day_origin(day - timedelta(days=1))

    assert span(SPRING_FORWARD) == 23 * 3600
    assert span(FALL_BACK) == 25 * 3600
    assert span(date(2026, 10, 26)) == 24 * 3600
    assert span(WINTER_DAY) == 24 * 3600


@pytest.mark.parametrize(
    ("value", "seconds"), [("14:31", 52260), ("00:00:00", 0), ("47:59:59", 172799)]
)
def test_gtfs_seconds(value: str, seconds: int) -> None:
    assert gtfs_seconds(value) == seconds


@pytest.mark.parametrize("bad", ["14:60", "1431", "48:00:00", "ab:cd", ""])
def test_gtfs_seconds_rejects(bad: str) -> None:
    with pytest.raises(ValueError):
        gtfs_seconds(bad)


def test_parse_service_date() -> None:
    assert parse_service_date("20261211") == WINTER_DAY
    with pytest.raises(ValueError, match="YYYYMMDD"):
        parse_service_date("2026-12-11")
