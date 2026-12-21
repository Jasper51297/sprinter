"""The compiled overlay application and pattern grouping against their plain-Python references
(``timetable_reference.py``), on random networks and random overlays (hypothesis).

The overlays go beyond what the worker writes: unknown trip ids, a trip updated twice, a seq
given twice or matching no stop, platform codes no platform has. Every effective column and
every pattern array must be equal, and so must the ride graph of arrive-by searches; a realtime
timetable built next to the planned one (sharing its unchanged arrays) must equal one built
alone.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

from sprinter_contracts.realtime import RealtimeOverlay
from sprinter_engine.realtime.overlay import (
    EffectiveEvents,
    OverlayColumns,
    apply_overlay,
    planned_events,
)
from sprinter_engine.search.bounds import ride_graph
from sprinter_engine.search.timetable import build_timetable
from sprinter_engine.testing import network

from .test_properties import build, cases
from .timetable_reference import (
    reference_apply_overlay,
    reference_patterns,
    reference_ride_graph,
)

EV_FIELDS = (
    "arrival", "departure", "platform_idx", "pickup", "drop_off", "trip_cancelled",
    "trip_realtime", "platform_unresolved", "arrival_known",
)  # fmt: skip
PATTERN_FIELDS = (
    "pat_trips", "pat_trip_start", "pat_stop_start", "pat_stops", "pat_start", "plat_pat_start",
    "plat_pat_pattern", "plat_pat_pos",
)  # fmt: skip

stop_ = st.fixed_dictionaries(
    {
        "seq": st.integers(0, 7),
        "arrival": st.one_of(st.none(), st.integers(-3600, 1200)),
        "departure": st.one_of(st.none(), st.integers(-3600, 1200)),
        "skipped": st.integers(0, 9).map(lambda v: v < 2),
        "platform": st.one_of(st.none(), st.sampled_from(["1", "2", "3", "5a", "X"])),
    }
)
update_ = st.fixed_dictionaries(
    {
        "trip": st.integers(-1, 60),
        "cancelled": st.integers(0, 9).map(lambda v: v == 0),
        "stops": st.lists(stop_, max_size=6),
    }
)


def overlay_of(snapshot: Any, updates: list[dict[str, Any]]) -> RealtimeOverlay:
    n = len(snapshot.trips)
    trips = [
        {
            "trip_id": "unknown@20261211" if u["trip"] < 0 else snapshot.trips[u["trip"] % n].id,
            "cancelled": u["cancelled"],
            "stops": [
                {
                    "seq": s["seq"],
                    "arrival_delay_s": s["arrival"],
                    "departure_delay_s": s["departure"],
                    "skipped": s["skipped"],
                    "actual_platform_code": s["platform"],
                }
                for s in u["stops"]
            ],
        }
        for u in updates
    ]
    return RealtimeOverlay.model_validate(
        {"format_version": 1, "as_of": 0, "snapshot_id": "dsl", "sources": [], "trips": trips}
    )


def same_events(a: EffectiveEvents, b: EffectiveEvents) -> None:
    for name in EV_FIELDS:
        x, y = getattr(a, name), getattr(b, name)
        assert x.dtype == y.dtype, name
        assert np.array_equal(x, y), name


@settings(max_examples=400, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(cases, st.lists(update_, max_size=10))
def test_apply_overlay_equals_the_reference(c: dict[str, Any], extra: list[dict[str, Any]]) -> None:
    built = build(c)
    assume(built is not None)
    assert built is not None
    snap = built.net.snapshot
    updates = [*(built.overlay.trips if built.overlay else [])]
    overlay = overlay_of(snap, extra)
    overlay = overlay.model_copy(update={"trips": [*updates, *overlay.trips]})
    index = {t.id: i for i, t in enumerate(snap.trips)}
    expected = reference_apply_overlay(snap, overlay, index)
    same_events(apply_overlay(snap, overlay), expected)
    same_events(apply_overlay(snap, OverlayColumns.of(overlay), index), expected)
    same_events(apply_overlay(snap, overlay, snap.trips.id_index), expected)


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(cases, st.lists(update_, max_size=10))
def test_patterns_equal_the_reference_and_sharing_changes_nothing(
    c: dict[str, Any], extra: list[dict[str, Any]]
) -> None:
    built = build(c)
    assume(built is not None)
    assert built is not None
    snap = built.net.snapshot
    planned = build_timetable(snap)
    for overlay in (None, overlay_of(snap, extra)):
        ev = (
            planned_events(snap)
            if overlay is None
            else reference_apply_overlay(snap, overlay, {t.id: i for i, t in enumerate(snap.trips)})
        )
        expected = reference_patterns(snap, ev)
        shared = build_timetable(snap, None, overlay, planned=planned)
        alone = build_timetable(snap, None, overlay)
        assert shared.pattern_count == alone.pattern_count == expected["pattern_count"]
        for name in PATTERN_FIELDS:
            assert getattr(shared.a, name).tolist() == expected[name], name
        for name, x in shared.a._asdict().items():
            y = getattr(alone.a, name)
            assert x.dtype == y.dtype and np.array_equal(x, y), name
            assert not x.flags.writeable, name
        graph = ride_graph(shared)
        start, to, mode, seconds = reference_ride_graph(shared)
        assert (
            graph.start.tolist(),
            graph.to.tolist(),
            graph.mode.tolist(),
            graph.seconds.tolist(),
        ) == (start, to, mode, seconds)


def test_unchanged_arrays_are_shared_with_the_planned_timetable() -> None:
    net = (
        network()
        .station("a", "A", ["1"])
        .station("b", "B", ["1", "2"])
        .trip("IC 1", [("a", "1", "08:00"), ("b", "1", "08:10")])
        .trip("IC 2", [("a", "1", "09:00"), ("b", "1", "09:10")])
        .build()
    )
    snap = net.snapshot
    planned = build_timetable(snap)
    assert (
        planned.arrival is snap.events.arrival and planned.platform_idx is snap.events.platform_idx
    )

    def tt(trips: list[dict[str, Any]]) -> Any:
        overlay = RealtimeOverlay.model_validate(
            {"format_version": 1, "as_of": 0, "snapshot_id": "dsl", "sources": [], "trips": trips}
        )
        return build_timetable(snap, None, overlay, planned=planned)

    first = snap.trips[0].id
    delayed = tt([{"trip_id": first, "stops": [{"seq": 1, "departure_delay_s": 60}]}])
    assert delayed.arrival is not snap.events.arrival
    assert delayed.platform_idx is snap.events.platform_idx
    assert delayed.pickup is snap.events.pickup
    assert delayed.a.event_rule_flags is planned.a.event_rule_flags
    cancelled = tt([{"trip_id": first, "cancelled": True}])
    assert cancelled.arrival is snap.events.arrival
    assert cancelled.a.trip_min_dep is planned.a.trip_min_dep
    assert cancelled.pickup is not snap.events.pickup
    moved = tt([{"trip_id": first, "stops": [{"seq": 2, "actual_platform_code": "2"}]}])
    assert moved.platform_idx is not snap.events.platform_idx
    assert moved.a.event_rule_flags is not planned.a.event_rule_flags
    assert int(moved.platform_idx[1]) == net.platform_idx("b", "2")
