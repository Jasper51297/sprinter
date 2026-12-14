"""Arrive by (decision D24): the window before the deadline, the latest official departure per
number of transfers, bets that leave later with their lateness if missed, and the edges: no
train in time, the window's start, past midnight and over 24:00, DST days, origin = destination,
realtime age and the query's own checks."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from typing import Any

import pytest

from sprinter_data.gtfs.timeutil import gtfs_time_to_epoch
from sprinter_engine.engine import SprinterEngine, deadline_bet_of
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.risk import create_risk_model
from sprinter_engine.search.journey import Journey, deadline_front
from sprinter_engine.serialize import to_json
from sprinter_engine.testing import network
from sprinter_engine.testing.dsl import BuiltNetwork, NetworkBuilder
from sprinter_engine.transfer import create_transfer_models
from sprinter_engine.types import (
    DepartureWindow,
    ExpectedTransfer,
    Fallback,
    Itinerary,
    Query,
    Risk,
    TransferLeg,
)

from .test_search_invariants import PUNCTUAL, overlay_of, stop, trip_id

RUNNING = DEFAULT_PROFILES["running"]


def engine_for(net: BuiltNetwork, **models: Any) -> SprinterEngine:
    snap = net.snapshot
    return SprinterEngine(
        snap, create_transfer_models(snap, net.stations), create_risk_model(snap, **models)
    )


def by(net: BuiltNetwork, frm: str, to: str, deadline: str, **over: Any) -> Query:
    return replace(
        Query(
            from_=f"stoparea:{frm}",
            to=f"stoparea:{to}",
            depart_after=None,
            window_s=3 * 3600,
            profile=RUNNING,
            max_transfers=3,
            arrive_by=net.time(deadline),
        ),
        **over,
    )


def times(net: BuiltNetwork, items: tuple[Itinerary, ...]) -> list[tuple[int, int, int]]:
    return [(it.departure, it.arrival, it.transfers) for it in items]


def at(net: BuiltNetwork, *hhmm: str) -> tuple[int, ...]:
    return tuple(net.time(t) for t in hhmm)


def transfers(it: Itinerary) -> list[TransferLeg]:
    return [leg for leg in it.legs if isinstance(leg, TransferLeg)]


def hub(fallback: str = "09:10", onward_at_08_08: bool = False) -> NetworkBuilder:
    """Deadline 09:00 at b.

    a ─IC 3 07:50─▶ hub 5 07:54        hub 14 08:06 ─IC 2─▶ b 08:45   (official: 12 min)
    a ─IC 1 08:00─▶ hub 5 08:04        hub 14 08:06 ─IC 2─▶ b 08:45   (tight: 2 min)
    a ─IC 9 07:30──────────────────────────────────────────▶ b 08:40   (direct)
    hub 14 08:21 ─IC 4─▶ b ``fallback`` (the fallback of the tight change)
    """
    b = (
        network()
        .station("a", "A", ["1"])
        .station("hub", "Hub", ["5", "14"])
        .station("b", "B", ["1", "2"])
        .trip("IC 3", [("a", "1", "07:50"), ("hub", "5", "07:54")])
        .trip("IC 1", [("a", "1", "08:00"), ("hub", "5", "08:04")])
        .trip("IC 2", [("hub", "14", "08:06"), ("b", "1", "08:45")])
        .trip("IC 9", [("a", "1", "07:30"), ("b", "2", "08:40")])
        .trip("IC 4", [("hub", "14", "08:21"), ("b", "1", fallback)])
    )
    if onward_at_08_08:
        b = b.trip("IC 5", [("hub", "14", "08:08"), ("b", "1", "08:59")])
    return b


NET = hub().build()
PLAN = engine_for(NET).plan(by(NET, "a", "b", "09:00"))


def test_keeps_per_number_of_transfers_the_latest_departure_arriving_in_time() -> None:
    assert times(NET, PLAN.result.baseline) == [
        (*at(NET, "07:30", "08:40"), 0),
        (*at(NET, "07:50", "08:45"), 1),
    ]
    for it in PLAN.result.baseline:
        assert (it.kind, it.saving_s, it.bet) == ("baseline", None, None)


def test_offers_a_bet_that_leaves_later_with_how_late_you_arrive_if_you_miss_it() -> None:
    assert times(NET, PLAN.result.aggressive) == [(*at(NET, "08:00", "08:45"), 1)]
    it = PLAN.result.aggressive[0]
    assert (it.kind, it.label, it.saving_s) == ("aggressive", "sprinter-estimate", 600)
    leg = transfers(it)[0]
    assert leg.tight and leg.fallback is not None
    assert leg.fallback.arrival == NET.time("09:10")
    assert leg.fallback.cost_vs_baseline_s == NET.time("09:10") - NET.time("08:45")
    bet = it.bet
    assert bet is not None
    assert bet.saving_if_made_s == 600
    assert bet.late_if_missed_s == 600
    assert bet.cost_if_missed_vs_baseline_s == NET.time("09:10") - NET.time("08:45")
    assert bet.free_bet is False
    assert bet.p_make is None and bet.expected_saving_s is None  # no delay model: unknown


def test_a_bet_whose_fallback_is_an_official_journey_in_time_is_not_shown() -> None:
    """Missing IC 2 and taking IC 4 (08:58) is itself an official journey leaving at 08:00, so
    the bet lets you leave no later than the official option."""
    net = hub(fallback="08:58").build()
    result = engine_for(net).search(by(net, "a", "b", "09:00"))
    assert times(net, result.baseline)[-1] == (*at(net, "08:00", "08:58"), 1)
    assert result.aggressive == ()


def test_a_fallback_still_in_time_makes_a_free_bet() -> None:
    """The fallback needs two more trains, more than the query's one transfer allows for an
    official journey through the same first train, so the bet leaves later than the official
    option and losing it still arrives in time."""
    net = (
        hub()
        .station("c", "C", ["1"])
        .trip("IC 6", [("hub", "14", "08:21"), ("c", "1", "08:30")])
        .trip("IC 7", [("c", "1", "08:40"), ("b", "1", "08:58")])
        .build()
    )
    result = engine_for(net).search(by(net, "a", "b", "09:00", max_transfers=1))
    assert times(net, result.baseline)[-1] == (*at(net, "07:50", "08:45"), 1)
    bet = result.aggressive[0].bet
    assert bet is not None
    assert (bet.saving_if_made_s, bet.late_if_missed_s, bet.free_bet) == (600, -120, True)


def test_hides_a_bet_that_does_not_leave_later_than_the_latest_official_option() -> None:
    """IC 1 → IC 5 (4 min, official) leaves at 08:00 too: the bet on IC 2 arrives earlier but
    lets you leave no later, so it is not shown (D24, M12 mirrored)."""
    net = hub(onward_at_08_08=True).build()
    result = engine_for(net).search(by(net, "a", "b", "09:00"))
    assert times(net, result.baseline)[-1] == (*at(net, "08:00", "08:59"), 1)
    assert result.aggressive == ()


def test_a_journey_arriving_exactly_at_the_deadline_is_in_time() -> None:
    result = engine_for(NET).search(by(NET, "a", "b", "08:45"))
    assert times(NET, result.baseline)[-1] == (*at(NET, "07:50", "08:45"), 1)
    assert times(NET, engine_for(NET).search(by(NET, "a", "b", "08:44")).baseline) == [
        (*at(NET, "07:30", "08:40"), 0)
    ]


def test_without_an_official_option_in_time_a_bet_has_no_saving_but_says_how_late() -> None:
    """Nothing official arrives by 08:50: the bet is shown without a saving, with its chance and
    its lateness if missed (IC 4 at 09:10); without any fallback the lateness is unknown."""
    early = (
        network()
        .station("a", "A", ["1"])
        .station("hub", "Hub", ["5", "14"])
        .station("b", "B", ["1"])
        .trip("IC 1", [("a", "1", "08:00"), ("hub", "5", "08:04")])
        .trip("IC 2", [("hub", "14", "08:06"), ("b", "1", "08:45")])
        .trip("IC 4", [("hub", "14", "08:21"), ("b", "1", "09:10")])
        .build()
    )
    result = engine_for(early).search(by(early, "a", "b", "08:50"))
    assert result.baseline == ()
    assert [(it.departure, it.saving_s) for it in result.aggressive] == [
        (early.time("08:00"), None)
    ]
    bet = result.aggressive[0].bet
    assert bet is not None
    assert (bet.saving_if_made_s, bet.expected_saving_s, bet.cost_if_missed_vs_baseline_s) == (
        None,
        None,
        None,
    )
    assert (bet.late_if_missed_s, bet.free_bet) == (20 * 60, False)
    lone = (
        network()
        .station("a", "A", ["1"])
        .station("hub", "Hub", ["5", "14"])
        .station("b", "B", ["1"])
        .trip("IC 1", [("a", "1", "08:00"), ("hub", "5", "08:04")])
        .trip("IC 2", [("hub", "14", "08:06"), ("b", "1", "08:45")])
        .build()
    )
    alone = engine_for(lone).search(by(lone, "a", "b", "08:50")).aggressive[0]
    leg = transfers(alone)[0]
    assert leg.fallback is not None and leg.fallback.arrival is None
    assert alone.bet is not None and alone.bet.late_if_missed_s is None


def test_a_deadline_before_any_train_finds_nothing() -> None:
    result = engine_for(NET).search(by(NET, "a", "b", "07:00"))
    assert (result.baseline, result.aggressive) == ((), ())
    assert result.arrive_by_empty is None  # nothing to say: no clock cut the window
    early = engine_for(NET).search(by(NET, "a", "b", "07:00"), None, NET.time("02:00"))
    assert (early.baseline, early.arrive_by_empty) == ((), None)  # the clock cut nothing


def test_the_window_ends_the_shortest_ride_before_the_deadline_and_lasts_window_s() -> None:
    """The fastest ride from a to b takes 10 min (IC 3, early in the morning), so nothing
    leaving later than 10 min before the deadline can arrive in time; the window holds the
    ``window_s`` seconds before that. A train leaving exactly at its start is considered, one a
    second earlier is not."""
    net = (
        network()
        .station("a", "A", ["1"])
        .station("b", "B", ["1"])
        .trip("IC 1", [("a", "1", "07:00:00"), ("b", "1", "07:30")])
        .trip("IC 2", [("a", "1", "06:59:59"), ("b", "1", "07:20")])
        .trip("IC 3", [("a", "1", "05:00"), ("b", "1", "05:10")])
        .build()
    )
    engine = engine_for(net)
    one_hour = engine.search(by(net, "a", "b", "08:00", window_s=3600))
    assert one_hour.window == DepartureWindow(*at(net, "06:50", "07:50"))
    assert times(net, one_hour.baseline) == [(*at(net, "07:00:00", "07:30"), 0)]
    # Only IC 2 arrives by 07:25; the window ends at 07:15, and IC 2 leaves 15 min 1 s before.
    edge = engine.search(by(net, "a", "b", "07:25", window_s=15 * 60 + 1))
    assert times(net, edge.baseline) == [(*at(net, "06:59:59", "07:20"), 0)]
    short = engine.search(by(net, "a", "b", "07:25", window_s=15 * 60))
    assert short.baseline == () and short.window == DepartureWindow(*at(net, "07:00", "07:15"))


def test_a_journey_longer_than_the_window_is_found() -> None:
    """A 4-hour journey with a one-hour window: the window ends 4 h before the deadline (the
    shortest ride), so the journey starts inside it."""
    net = (
        network()
        .station("a", "A", ["1"])
        .station("m", "M", ["1", "2"])
        .station("b", "B", ["1"])
        .trip("IC 1", [("a", "1", "06:00"), ("m", "1", "08:00")])
        .trip("IC 2", [("m", "2", "08:10"), ("b", "1", "10:00")])
        .build()
    )
    result = engine_for(net).search(by(net, "a", "b", "10:30", window_s=3600))
    assert times(net, result.baseline) == [(*at(net, "06:00", "10:00"), 1)]
    assert result.window == DepartureWindow(*at(net, "05:40", "06:40"))  # 3 h 50 min rides


def test_departures_before_the_callers_clock_are_not_offered() -> None:
    """Decision D24 with ``now``: a train that has left cannot be taken, so it is neither an
    option nor the reference of a bet. When nothing leaving from now on can arrive in time, the
    result says so (``past``)."""
    engine = engine_for(NET)
    query = by(NET, "a", "b", "09:00")
    later = engine.search(query, None, NET.time("07:40"))
    assert times(NET, later.baseline) == [(*at(NET, "07:50", "08:45"), 1)]
    assert later.window is not None and later.window.start == NET.time("07:40")
    after_official = engine.search(query, None, NET.time("07:55"))
    assert after_official.baseline == ()
    assert [(it.departure, it.saving_s) for it in after_official.aggressive] == [
        (NET.time("08:00"), None)
    ]
    # The shortest ride a → b takes 43 min (IC 1 or IC 3, then IC 2), so the window ends 08:17.
    # From 08:01 on nothing leaves that arrives in time: the 08:00 train has just left.
    gone = engine.search(query, None, NET.time("08:01"))
    assert (gone.baseline, gone.aggressive) == ((), ())
    assert gone.window == DepartureWindow(*at(NET, "08:01", "08:17"))
    assert gone.arrive_by_empty == "past"
    too_late = engine.search(query, None, NET.time("08:30"))
    assert (too_late.window, too_late.arrive_by_empty) == (None, "past")
    assert too_late.diagnostics.runs == 0


def test_stations_no_ride_connects_are_unreachable() -> None:
    net = (
        network()
        .station("a", "A", ["1"])
        .station("b", "B", ["1"])
        .station("c", "C", ["1"])
        .trip("IC 1", [("a", "1", "08:00"), ("b", "1", "08:30")])
        .trip("IC 2", [("c", "1", "08:00"), ("a", "1", "08:30")])
        .build()
    )
    result = engine_for(net).search(by(net, "a", "c", "10:00"))
    assert (result.baseline, result.window, result.arrive_by_empty) == ((), None, "unreachable")


def test_a_deadline_after_midnight_uses_trips_over_24_00_and_of_the_next_date() -> None:
    net = (
        network()
        .station("a", "A", ["1"])
        .station("b", "B", ["1"])
        .trip("IC 7", [("a", "1", "23:40"), ("b", "1", "24:10")])
        .trip("IC 8", [("a", "1", "00:05"), ("b", "1", "00:25")], service_date="20261212")
        .build()
    )
    engine = engine_for(net)
    late = engine.search(by(net, "a", "b", "24:30"))
    assert times(net, late.baseline) == [(net.time("00:05", "20261212"), net.time("24:25"), 0)]
    early = engine.search(by(net, "a", "b", "24:20"))
    assert times(net, early.baseline) == [(*at(net, "23:40", "24:10"), 0)]


@pytest.mark.parametrize(
    ("service_date", "noon_offset_h"),
    [("20260329", 2), ("20261025", 1)],  # spring forward, fall back
)
def test_on_dst_days_the_window_counts_elapsed_seconds(
    service_date: str, noon_offset_h: int
) -> None:
    """CLAUDE.md rule 2. GTFS times count from noon − 12 h, which the DSL reproduces with the
    UTC offset at noon; the three hours before a 04:00 deadline span the clock change, so they
    are 3 h of elapsed time but 2 or 4 h on the clock."""
    net = (
        network(service_date, utc_offset_h=noon_offset_h)
        .station("a", "A", ["1"])
        .station("b", "B", ["1"])
        .trip("IC 1", [("a", "1", "01:00:00"), ("b", "1", "03:50")])
        .trip("IC 2", [("a", "1", "00:59:59"), ("b", "1", "03:40")])
        .build()
    )
    day = date(int(service_date[:4]), int(service_date[4:6]), int(service_date[6:]))
    assert net.time("04:00") == gtfs_time_to_epoch(day, "04:00:00")
    assert net.time("01:00") == gtfs_time_to_epoch(day, "01:00:00")
    result = engine_for(net).search(by(net, "a", "b", "04:00", window_s=3 * 3600))
    assert times(net, result.baseline) == [(*at(net, "01:00:00", "03:50"), 0)]


def test_an_origin_equal_to_the_destination_finds_nothing() -> None:
    result = engine_for(NET).search(by(NET, "a", "a", "09:00"))
    assert (result.baseline, result.aggressive) == ((), ())


def test_realtime_age_counts_from_the_callers_clock_or_the_window_start() -> None:
    """The engine has no clock: an arrive-by query measures the realtime data's age against the
    later of the caller's ``now`` and the first departure it considers (decision M9)."""
    hub_net = (
        network()
        .station("a", "A", ["1"])
        .station("hub", "Hub", ["5", "14"])
        .station("b", "B", ["1"])
        .trip("IC 1", [("a", "1", "07:59"), ("hub", "5", "08:03")])
        .trip("IC 2", [("hub", "14", "08:05"), ("b", "1", "08:40")])
        .walk("hub", "5", "14", horizontal_m=150, stairs_down_rise_m=6, stairs_up_rise_m=6)
        .build()
    )
    query = by(hub_net, "a", "b", "08:45", window_s=3600)
    start = hub_net.time("07:06")  # the window: 39 min of rides before 08:45, then 1 h

    def risk(as_of: int, now: int | None = None) -> Risk:
        overlay = overlay_of(
            [
                {
                    "trip_id": trip_id(hub_net, "IC 1"),
                    "cancelled": False,
                    "stops": [stop(1, departure_delay_s=0)],
                }
            ],
            as_of,
        )
        result = engine_for(hub_net, delay_model=PUNCTUAL).search(query, overlay, now)
        return transfers(result.aggressive[0])[0].risk

    assert "realtime-stale" not in [d.kind for d in risk(start - 60).drivers]
    assert "realtime-stale" in [d.kind for d in risk(start - 61).drivers]
    # Asked at 07:50 with data from 07:49:30: fresh; with data from 07:48:59: stale.
    asked = hub_net.time("07:50")
    assert "realtime-stale" not in [d.kind for d in risk(asked - 30, asked).drivers]
    assert "realtime-stale" in [d.kind for d in risk(asked - 61, asked).drivers]
    # A clock before the window does not make older data fresh.
    assert "realtime-stale" in [d.kind for d in risk(start - 61, start - 600).drivers]


def test_a_query_names_exactly_one_of_depart_after_and_arrive_by() -> None:
    base = by(NET, "a", "b", "09:00")
    with pytest.raises(ValueError, match="either depart_after or arrive_by"):
        replace(base, depart_after=NET.time("08:00"))
    with pytest.raises(ValueError, match="either depart_after or arrive_by"):
        replace(base, arrive_by=None)
    depart = replace(base, depart_after=NET.time("08:00"), arrive_by=None, window_s=600)
    assert depart.arrive_by is None


def test_explain_transfer_takes_depart_after_queries_only() -> None:
    trips = NET.snapshot.trips
    expected = ExpectedTransfer(
        "stoparea:hub", trips[NET.trip_idx("IC 1")].id, trips[NET.trip_idx("IC 2")].id
    )
    with pytest.raises(ValueError, match="depart-after"):
        engine_for(NET).explain_transfer(by(NET, "a", "b", "09:00"), expected)


def test_serialises_the_deadline_and_the_lateness() -> None:
    query = to_json(by(NET, "a", "b", "09:00"))
    assert (query["departAfter"], query["arriveBy"], query["windowS"]) == (
        None,
        NET.time("09:00"),
        3 * 3600,
    )
    bet = to_json(PLAN.result.aggressive[0].bet)
    assert bet["lateIfMissedS"] == 600
    depart = replace(
        by(NET, "a", "b", "09:00"), depart_after=NET.time("07:59"), arrive_by=None, window_s=3600
    )
    depart_bet = to_json(engine_for(NET).search(depart).aggressive[0].bet)
    assert depart_bet["lateIfMissedS"] is None


def test_the_deadline_front_prefers_later_then_fewer_transfers_then_earlier_arrival() -> None:
    j = Journey
    journeys = [
        j((), 100, 900, 1, 0),
        j((), 100, 800, 1, 0),  # same departure and transfers, earlier: kept instead
        j((), 100, 950, 0, 0),  # same departure, fewer transfers: beats both above
        j((), 90, 700, 0, 0),  # earlier with no fewer transfers: beaten
        j((), 120, 990, 2, 3),
        j((), 110, 990, 2, 1),  # earlier but a better band: kept with bands
    ]
    assert [(x.dep, x.arr, x.transfers) for x in deadline_front(journeys, False)] == [
        (120, 990, 2),
        (100, 950, 0),
    ]
    assert [(x.dep, x.band) for x in deadline_front(journeys, True)] == [
        (120, 3),
        (110, 1),
        (100, 0),
    ]


def test_the_bet_formula() -> None:
    """Expected saving = later departure − expected lateness past the deadline."""

    def leg(p: float | None, fallback: int | None) -> TransferLeg:
        base = transfers(PLAN.result.aggressive[0])[0]
        return replace(
            base,
            tight=True,
            risk=Risk(p, "unknown" if p is None else "medium", ()),
            fallback=Fallback(None, fallback, None, None),
        )

    latest = Journey((), 1000, 5000, 1, 0)
    bet = deadline_bet_of(1300, [leg(0.8, 6000), leg(0.5, 5100)], latest, 5200)
    assert bet is not None
    assert bet.saving_if_made_s == 300
    assert bet.p_make == pytest.approx(0.4)
    # Miss the first (0.2): 800 s late; make it and miss the second (0.8 × 0.5): in time.
    assert bet.expected_saving_s == pytest.approx(300 - 0.2 * 800)
    assert (bet.late_if_missed_s, bet.free_bet) == (800, False)
    assert bet.cost_if_missed_vs_baseline_s == 1000
    unknown = deadline_bet_of(1300, [leg(None, 6000)], latest, 5200)
    assert unknown is not None and unknown.expected_saving_s is None
    missing = deadline_bet_of(1300, [leg(0.9, None)], latest, 5200)
    assert missing is not None
    assert (missing.late_if_missed_s, missing.free_bet, missing.expected_saving_s) == (
        None,
        False,
        None,
    )
    # A second fallback that is late as well: 0.2 × 800 s + 0.8 × 0.5 × 400 s expected late.
    both = deadline_bet_of(1300, [leg(0.8, 6000), leg(0.5, 5600)], latest, 5200)
    assert both.expected_saving_s == pytest.approx(300 - (0.2 * 800 + 0.8 * 0.5 * 400))
    assert both.expected_saving_s == pytest.approx(-20)
    assert (both.late_if_missed_s, both.cost_if_missed_vs_baseline_s) == (800, 1000)
    alone = deadline_bet_of(1300, [leg(0.9, 5300)], None, 5200)
    assert (alone.saving_if_made_s, alone.expected_saving_s, alone.p_make) == (None, None, 0.9)
    assert (alone.late_if_missed_s, alone.cost_if_missed_vs_baseline_s) == (100, None)


def test_a_bet_leaving_before_the_latest_official_option_is_hidden() -> None:
    """The latest official option leaves 08:30 with two changes; a tight one-change journey
    leaving 08:20 lets you leave no later, so it is not a bet (its saving would be −600 s)."""
    net = (
        network()
        .station("a", "A", ["1"])
        .station("h1", "H1", ["1", "2"])
        .station("h2", "H2", ["1", "2"])
        .station("hub", "Hub", ["5", "14"])
        .station("b", "B", ["1", "2", "3"])
        .trip("X1", [("a", "1", "08:30"), ("h1", "1", "08:35")])
        .trip("X2", [("h1", "2", "08:40"), ("h2", "1", "08:45")])
        .trip("X3", [("h2", "2", "08:50"), ("b", "1", "08:58")])
        .trip("T1", [("a", "1", "08:20"), ("hub", "5", "08:24")])
        .trip("O1", [("a", "1", "08:10"), ("hub", "5", "08:14")])
        .trip("T2", [("hub", "14", "08:26"), ("b", "2", "08:55")])
        .build()
    )
    plan = engine_for(net).plan(by(net, "a", "b", "09:00"))
    assert times(net, plan.result.baseline)[-1] == (*at(net, "08:30", "08:58"), 2)
    tight = [j for j in plan.pass2 if j.dep == net.time("08:20") and j.arr <= net.time("09:00")]
    assert tight, "pass 2 has the tight journey; only the filter keeps it out"
    assert plan.result.aggressive == ()


def test_a_bet_leaving_with_the_latest_official_option_is_hidden() -> None:
    """A tight one-change journey leaving 08:30, as the latest official option does with two
    changes: it lets you leave no later (a saving of 0), so it is not a bet."""
    net = (
        network()
        .station("a", "A", ["1"])
        .station("h1", "H1", ["1", "2"])
        .station("h2", "H2", ["1", "2"])
        .station("b", "B", ["1", "2", "3"])
        .trip("X1", [("a", "1", "08:30"), ("h1", "1", "08:35")])
        .trip("X2", [("h1", "2", "08:40"), ("h2", "1", "08:45")])
        .trip("X3", [("h2", "2", "08:50"), ("b", "1", "08:58")])
        .trip("T2", [("h1", "2", "08:37"), ("b", "2", "08:55")])
        .build()
    )
    plan = engine_for(net).plan(by(net, "a", "b", "09:00"))
    assert times(net, plan.result.baseline)[-1] == (*at(net, "08:30", "08:58"), 2)
    assert any(j.transfers == 1 and j.dep == net.time("08:30") for j in plan.pass2)
    assert plan.result.aggressive == ()


def test_a_slightly_earlier_bet_with_more_slack_is_kept_beside_the_latest() -> None:
    """Band variants, as in depart-after's pass-2 front: onto IC 2 at 08:06 from IC 1 (leaves
    08:00, 2 min to change, band 2) and from IC 1b (leaves 07:59, 2 min 30 s, band 1)."""
    net = hub().trip("IC 1b", [("a", "1", "07:59"), ("hub", "5", "08:03:30")]).build()
    result = engine_for(net).search(by(net, "a", "b", "09:00"))
    assert sorted(
        (it.departure - net.time("07:50"), it.worst_slack_band, it.saving_s)
        for it in result.aggressive
    ) == [(540, 1, 540), (600, 2, 600)]


ONE_TRAIN = (
    network()
    .station("a", "A", ["1"])
    .station("b", "B", ["1"])
    .trip("IC 1", [("a", "1", "08:00"), ("b", "1", "09:00")])
    .build()
)


def test_the_bound_follows_realtime_times() -> None:
    """The train leaves 10 min late (08:10) and arrives on time (09:00): a 50-min ride. The
    bound comes from the realtime times, so the window ends 08:10 and the train is found."""
    late = overlay_of(
        [
            {
                "trip_id": trip_id(ONE_TRAIN, "IC 1"),
                "cancelled": False,
                "stops": [
                    stop(1, arrival_delay_s=600, departure_delay_s=600),
                    stop(2, arrival_delay_s=0, departure_delay_s=0),
                ],
            }
        ],
        ONE_TRAIN.time("07:55"),
    )
    engine = engine_for(ONE_TRAIN)
    query = by(ONE_TRAIN, "a", "b", "09:00", window_s=3600)
    planned = engine.search(query)
    assert planned.window == DepartureWindow(*at(ONE_TRAIN, "07:00", "08:00"))
    live = engine.search(query, late)
    assert live.window == DepartureWindow(*at(ONE_TRAIN, "07:10", "08:10"))
    assert times(ONE_TRAIN, live.baseline) == [(*at(ONE_TRAIN, "08:10", "09:00"), 0)]


def test_asked_exactly_when_the_last_train_in_time_leaves() -> None:
    """The ride takes exactly the hour to the deadline: asked at 08:00 the 08:00 train is still
    found (the window is that one second); a second later the answer is ``past``."""
    engine = engine_for(ONE_TRAIN)
    query = by(ONE_TRAIN, "a", "b", "09:00", window_s=3600)
    on_time = engine.search(query, None, ONE_TRAIN.time("08:00"))
    assert on_time.window == DepartureWindow(*at(ONE_TRAIN, "08:00", "08:00"))
    assert times(ONE_TRAIN, on_time.baseline) == [(*at(ONE_TRAIN, "08:00", "09:00"), 0)]
    assert on_time.arrive_by_empty is None
    late = engine.search(query, None, ONE_TRAIN.time("08:00:01"))
    assert (late.baseline, late.window, late.arrive_by_empty) == ((), None, "past")


def test_a_cut_window_without_a_journey_in_time_says_past() -> None:
    """Asked at 08:20 to arrive by 09:00, with the shortest ride 40 min and the last train in
    time gone at 08:00 (IC 1 leaving 08:20 arrives 09:20): the window 08:20–08:20 holds nothing in
    time, so no train you can still take arrives by then."""
    net = (
        network()
        .station("a", "A", ["1"])
        .station("b", "B", ["1"])
        .trip("IC 0", [("a", "1", "05:00"), ("b", "1", "05:40")])
        .trip("IC 1", [("a", "1", "08:00"), ("b", "1", "09:00")])
        .trip("IC 2", [("a", "1", "08:20"), ("b", "1", "09:20")])
        .build()
    )
    result = engine_for(net).search(by(net, "a", "b", "09:00"), None, net.time("08:10"))
    assert result.window == DepartureWindow(*at(net, "08:10", "08:20"))
    assert (result.baseline, result.aggressive, result.arrive_by_empty) == ((), (), "past")
    # A 10-min window (08:10–08:20) that the clock (08:00) does not cut: empty, no reason.
    uncut = engine_for(net).search(
        by(net, "a", "b", "09:00", window_s=600), None, net.time("08:00")
    )
    assert uncut.window == DepartureWindow(*at(net, "08:10", "08:20"))
    assert (uncut.baseline, uncut.arrive_by_empty) == ((), None)
    unreachable = engine_for(net).search(by(net, "b", "a", "09:00"), None, net.time("08:10"))
    assert unreachable.arrive_by_empty == "unreachable"
