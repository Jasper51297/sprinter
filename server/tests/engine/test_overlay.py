"""Realtime overlay tests: applying an overlay, and the engine with one."""

from __future__ import annotations

import math
from dataclasses import replace
from typing import Any

import pytest

from sprinter_contracts.delay_model import DelayModel
from sprinter_contracts.realtime import RealtimeOverlay
from sprinter_engine.engine import SprinterEngine
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.realtime.overlay import apply_overlay
from sprinter_engine.risk import create_risk_model, normal_cdf
from sprinter_engine.testing import network
from sprinter_engine.testing.dsl import BuiltNetwork, NetworkBuilder
from sprinter_engine.transfer import create_transfer_models
from sprinter_engine.types import ExpectedTransfer, Itinerary, PlatformState, Query, TransferLeg

from .helpers import close


def stop(seq: int, **over: Any) -> dict[str, Any]:
    return {
        "seq": seq,
        "arrival_delay_s": None,
        "departure_delay_s": None,
        "actual_platform_code": None,
        "skipped": False,
        **over,
    }


def overlay_of(trips: list[dict[str, Any]], as_of: int = 0) -> RealtimeOverlay:
    return RealtimeOverlay.model_validate(
        {"format_version": 1, "as_of": as_of, "snapshot_id": "dsl", "sources": [], "trips": trips}
    )


def hub() -> NetworkBuilder:
    """a → hub (5) → c with IC 1, at the hub 08:03–08:04; hub (14) → b with IC 2 at 08:05
    (2 minutes after IC 1 arrives) and IC 3 at 08:20 (17 minutes after). The hub also has
    platform 5a and a metro platform."""
    return (
        network()
        .station("a", "A", ["1"])
        .station("hub", "Hub", ["5", "5a", "14", None])
        .station("b", "B", ["1"])
        .station("c", "C", ["1"])
        .trip("IC 1", [("a", "1", "07:59"), ("hub", "5", "08:03", "08:04"), ("c", "1", "08:30")])
        .trip("IC 2", [("hub", "14", "08:05"), ("b", "1", "08:40")])
        .trip("IC 3", [("hub", "14", "08:20"), ("b", "1", "08:55")])
    )


def trip_id(net: BuiltNetwork, label: str) -> str:
    return net.snapshot.trips[net.trip_idx(label)].id


NET = hub().build()
INDEX = {t.id: i for i, t in enumerate(NET.snapshot.trips)}
FIRST = NET.snapshot.trips[NET.trip_idx("IC 1")].first_event


def test_propagates_delays_to_later_stops_and_keeps_times_consistent() -> None:
    ev = apply_overlay(
        NET.snapshot,
        overlay_of(
            [
                {
                    "trip_id": trip_id(NET, "IC 1"),
                    "cancelled": False,
                    "stops": [stop(2, arrival_delay_s=120)],
                }
            ]
        ),
        INDEX,
    )
    assert ev.arrival[FIRST] == NET.time("07:59")
    assert ev.arrival[FIRST + 1] == NET.time("08:05")
    assert ev.departure[FIRST + 1] == NET.time("08:06")
    assert ev.arrival[FIRST + 2] == NET.time("08:32")
    assert ev.trip_realtime[NET.trip_idx("IC 1")] == 1
    assert ev.trip_realtime[NET.trip_idx("IC 2")] == 0


def test_never_departs_before_arriving_or_arrives_before_the_previous_departure() -> None:
    ev = apply_overlay(
        NET.snapshot,
        overlay_of(
            [
                {
                    "trip_id": trip_id(NET, "IC 1"),
                    "cancelled": False,
                    "stops": [
                        stop(1, departure_delay_s=1800),
                        stop(2, arrival_delay_s=0, departure_delay_s=-300),
                    ],
                }
            ]
        ),
        INDEX,
    )
    assert ev.departure[FIRST] == NET.time("08:29")
    assert ev.arrival[FIRST + 1] == NET.time("08:29")
    assert ev.departure[FIRST + 1] == NET.time("08:29")
    assert ev.arrival[FIRST + 2] >= ev.departure[FIRST + 1]


def test_handles_cancellations_skipped_stops_platform_changes_and_unknown_trips() -> None:
    ev = apply_overlay(
        NET.snapshot,
        overlay_of(
            [
                {"trip_id": trip_id(NET, "IC 3"), "cancelled": True, "stops": []},
                {
                    "trip_id": trip_id(NET, "IC 1"),
                    "cancelled": False,
                    "stops": [
                        stop(2, skipped=True, actual_platform_code="5a"),
                        stop(3, actual_platform_code="99"),
                    ],
                },
                {"trip_id": "nope@20261211", "cancelled": True, "stops": []},
            ]
        ),
        INDEX,
    )
    ic3 = NET.snapshot.trips[NET.trip_idx("IC 3")].first_event
    assert ev.trip_cancelled[NET.trip_idx("IC 3")] == 1
    assert (ev.pickup[ic3], ev.drop_off[ic3 + 1]) == (1, 1)
    assert (ev.pickup[FIRST + 1], ev.drop_off[FIRST + 1]) == (1, 1)
    assert ev.platform_idx[FIRST + 1] == NET.platform_idx("hub", "5a")
    assert ev.platform_idx[FIRST + 2] == NET.platform_idx("c", "1")
    assert ev.platform_unresolved[FIRST + 2] == 1


def q(net: BuiltNetwork, **over: Any) -> Query:
    return replace(
        Query("stoparea:a", "stoparea:b", net.time("07:59"), 3600, DEFAULT_PROFILES["running"], 3),
        **over,
    )


def expected_transfer(net: BuiltNetwork) -> ExpectedTransfer:
    return ExpectedTransfer("stoparea:hub", trip_id(net, "IC 1"), trip_id(net, "IC 2"))


def engine_for(net: BuiltNetwork, delay: DelayModel | None = None) -> SprinterEngine:
    snap = net.snapshot
    return SprinterEngine(
        snap, create_transfer_models(snap, net.stations), create_risk_model(snap, delay)
    )


def leg(it: Itinerary) -> TransferLeg:
    return next(x for x in it.legs if isinstance(x, TransferLeg))


def test_drops_a_cancelled_onward_train_and_says_why() -> None:
    net = hub().build()
    engine = engine_for(net)
    overlay = overlay_of([{"trip_id": trip_id(net, "IC 2"), "cancelled": True, "stops": []}])
    assert len(engine.search(q(net)).aggressive) == 1
    assert engine.search(q(net), overlay).aggressive == ()
    d = engine.explain_transfer(q(net), expected_transfer(net), overlay)
    assert (d.kind, d.detail) == ("no-path", "train 2 is cancelled (realtime)")
    assert (d.code, d.params) == (
        "no-path.cancelled",
        {"trainNumber": "2", "tripId": trip_id(net, "IC 2")},
    )


def test_a_late_inbound_train_makes_the_change_infeasible() -> None:
    net = hub().build()
    overlay = overlay_of(
        [
            {
                "trip_id": trip_id(net, "IC 1"),
                "cancelled": False,
                "stops": [stop(2, arrival_delay_s=60)],
            }
        ]
    )
    d = engine_for(net).explain_transfer(q(net), expected_transfer(net), overlay)
    assert (d.kind, d.available_s) == ("infeasible", 60)


def test_moves_a_train_to_its_actual_platform_and_confirms_it() -> None:
    net = hub().build()
    overlay = overlay_of(
        [
            {
                "trip_id": trip_id(net, "IC 2"),
                "cancelled": False,
                "stops": [stop(1, actual_platform_code="5a")],
            }
        ]
    )
    it = engine_for(net).search(q(net), overlay).aggressive
    assert len(it) == 1
    lg = leg(it[0])
    assert close(lg.needed.seconds, 8 + 20 / 3.2 + 10 / 3.2 + 3, 9)
    assert lg.to == PlatformState(
        net.platform_idx("hub", "14"), net.platform_idx("hub", "5a"), True
    )
    assert lg.from_ == PlatformState(net.platform_idx("hub", "5"), None, False)
    assert it[0].worst_slack_band == 1


def test_keeps_the_planned_platform_unconfirmed_when_the_code_is_unknown() -> None:
    net = hub().build()
    overlay = overlay_of(
        [
            {
                "trip_id": trip_id(net, "IC 2"),
                "cancelled": False,
                "stops": [stop(1, actual_platform_code="99")],
            }
        ]
    )
    lg = leg(engine_for(net).search(q(net), overlay).aggressive[0])
    assert lg.to == PlatformState(net.platform_idx("hub", "14"), None, False)


def test_assesses_live_risk_from_the_realtime_delay() -> None:
    net = (
        hub()
        .walk(
            "hub",
            "5",
            "14",
            horizontal_m=150,
            stairs_down_rise_m=6,
            stairs_up_rise_m=6,
            geometry="osm",
        )
        .build()
    )
    model = DelayModel.model_validate(
        {
            "format_version": 1,
            "built_at": 0,
            "source": "test",
            "months": [],
            "bin_edges_s": [0, 60],
            "entries": [{"level": "global", "n": 50, "arrival_delay_counts": [50]}],
        }
    )
    overlay = overlay_of(
        [
            {
                "trip_id": trip_id(net, "IC 1"),
                "cancelled": False,
                "stops": [stop(2, arrival_delay_s=10)],
            }
        ],
        net.time("07:59") - 30,
    )
    engine = engine_for(net, model)
    first = engine.search(q(net), overlay)
    lg = leg(first.aggressive[0])
    assert lg.available_s == 110
    assert close(lg.risk.p_make, normal_cdf(lg.slack_s / math.sqrt(10**2 + 30**2)), 9)
    assert lg.risk.drivers[0].kind == "inbound-delay"
    assert engine.search(q(net), overlay) == first


def test_engines_of_one_snapshot_share_their_timetables_and_answer_the_same() -> None:
    """Engines built with one ``Timetables`` (here: one uncalibrated, one with another profile's
    models) search the very same timetable objects, and answer exactly as engines with their own."""
    from sprinter_engine.engine import Timetables, create_engine
    from sprinter_engine.types import CalibrationState, PersonalCalibration

    net = hub().build()
    snap = net.snapshot
    shared = Timetables(snap, {t.id: i for i, t in enumerate(snap.trips)})
    calibration = CalibrationState(personal={"running": PersonalCalibration(0.8, 12)}, pairs={})
    plain = create_engine(
        snap, create_transfer_models(snap, net.stations), create_risk_model(snap, None), shared
    )
    tuned = create_engine(
        snap,
        create_transfer_models(snap, net.stations, calibration),
        create_risk_model(snap, None, calibration),
        shared,
    )
    overlay = overlay_of(
        [
            {
                "trip_id": trip_id(net, "IC 1"),
                "cancelled": False,
                "stops": [stop(2, arrival_delay_s=30)],
            }
        ]
    )
    for over in (None, overlay):
        assert plain.timetable(over) is tuned.timetable(over)
        assert plain.search(q(net), over) == engine_for(net).search(q(net), over)
        alone = SprinterEngine(
            snap,
            create_transfer_models(snap, net.stations, calibration),
            create_risk_model(snap, None, calibration),
        )
        assert tuned.search(q(net), over) == alone.search(q(net), over)
    assert plain.timetable(overlay) is shared.timetable(overlay)
    # Each engine without a source keeps its own, as before.
    assert engine_for(net).timetable() is not engine_for(net).timetable()


def _shared_pair(net: BuiltNetwork, timetables: Any) -> tuple[SprinterEngine, SprinterEngine]:
    """An uncalibrated engine and a calibrated one on ``timetables``."""
    from sprinter_engine.engine import create_engine
    from sprinter_engine.types import CalibrationState, PersonalCalibration

    snap = net.snapshot
    calibration = CalibrationState(personal={"running": PersonalCalibration(0.8, 12)}, pairs={})
    plain = create_engine(
        snap, create_transfer_models(snap, net.stations), create_risk_model(snap, None), timetables
    )
    tuned = create_engine(
        snap,
        create_transfer_models(snap, net.stations, calibration),
        create_risk_model(snap, None, calibration),
        timetables,
    )
    return plain, tuned


def test_shared_engines_follow_overlay_a_then_b_then_a_like_engines_with_their_own() -> None:
    """The calibrated engine asks first, so it builds each shared timetable; both engines answer
    search, fallback and diagnosis exactly as engines with timetables of their own."""
    from sprinter_engine.engine import Timetables

    net = hub().build()
    late = overlay_of(
        [
            {
                "trip_id": trip_id(net, "IC 1"),
                "cancelled": False,
                "stops": [stop(2, arrival_delay_s=60)],
            }
        ]
    )
    gone = overlay_of([{"trip_id": trip_id(net, "IC 2"), "cancelled": True, "stops": []}], 1)
    shared = Timetables(net.snapshot)  # its own trip index
    plain, tuned = _shared_pair(net, shared)
    own_plain, own_tuned = _shared_pair(net, None)
    seen: list[Any] = []
    for over in (None, late, gone, late, None):
        if over is not None:
            assert shared.cached(over) is None  # new, or replaced by the other overlay
        for engine, own in ((tuned, own_tuned), (plain, own_plain)):
            assert engine.search(q(net), over) == own.search(q(net), over)
            assert engine.explain_transfer(q(net), expected_transfer(net), over) == (
                own.explain_transfer(q(net), expected_transfer(net), over)
            )
            assert engine.fallback_from(
                "stoparea:hub", "hub-5", net.time("08:03"), "stoparea:b", [], over
            ) == own.fallback_from(
                "stoparea:hub", "hub-5", net.time("08:03"), "stoparea:b", [], over
            )
        assert plain.timetable(over) is tuned.timetable(over) is shared.cached(over)
        seen.append(shared.cached(over))
    assert seen[0] is seen[4]  # the planned timetable is built once
    assert seen[1] is not seen[3]  # only the latest overlay's is kept: A is built again


def test_an_engine_refuses_timetables_of_another_snapshot() -> None:
    from sprinter_engine.engine import Timetables

    net, other = hub().build(), hub().build()
    plain, _ = _shared_pair(net, Timetables(other.snapshot))
    with pytest.raises(ValueError, match="another snapshot"):
        plain.search(q(net))
    with pytest.raises(ValueError, match="another snapshot"):
        plain.fallback_from("stoparea:hub", "hub-5", net.time("08:03"), "stoparea:b", [])
