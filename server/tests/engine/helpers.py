"""Shared helpers for the engine tests."""

from __future__ import annotations

import math
from dataclasses import replace
from typing import Any

from sprinter_contracts.modes import ModeSettings
from sprinter_contracts.realtime import RealtimeOverlay
from sprinter_contracts.station import Coverage, PathFeatures, StationArtefact
from sprinter_engine.engine import SprinterEngine
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.realtime.overlay import apply_overlay, planned_events
from sprinter_engine.testing import TEST_MODE_CONFIG, network
from sprinter_engine.testing.dsl import BuiltNetwork
from sprinter_engine.testing.reference import deadline_points, reference_front
from sprinter_engine.transfer import TransferModels
from sprinter_engine.types import (
    MobilityProfile,
    Query,
    RideLeg,
    SearchResult,
    TimetableSnapshot,
    TransferContext,
    TransferLeg,
)

RUNNING = DEFAULT_PROFILES["running"]
RUNNING_WITH_WHISTLE = replace(RUNNING, respect_door_close_lead=True)


def _mode(mode: str, route_type: int, change_s: int, lead_s: int) -> dict[str, Any]:
    return {
        "mode": mode,
        "enabled": True,
        "gtfs_route_types": [route_type],
        "conservative_change_s": change_s,
        "door_close_lead_s": lead_s,
        "door_close_lead_verified": False,
        "source_note": "test copy of config/modes.yaml",
    }


ALL_MODES = TEST_MODE_CONFIG.model_copy(
    update={
        "modes": [
            *TEST_MODE_CONFIG.modes,
            *(
                ModeSettings.model_validate(_mode(*m))
                for m in (("bus", 3, 180, 10), ("ferry", 4, 300, 60))
            ),
        ]
    }
)
"""``TEST_MODE_CONFIG`` with bus and ferry as config/modes.yaml lists them, all enabled."""


def rotterdam() -> tuple[BuiltNetwork, TimetableSnapshot]:
    """A Rotterdam-like complex with rail platforms 6 and 14 (74 m apart), 5a and 5b (one
    physical platform, same coordinates) and an uncoded metro platform (``rtd-m``), plus
    Schiedam Centrum (a different complex) and Metro Town (two uncoded metro platforms).

    Returns the network and a copy of its snapshot in which the Rotterdam platforms carry those
    coordinates; ``net.snapshot`` keeps the DSL default, which puts all platforms of a station
    at one point."""
    net = (
        network()
        .station("rtd", "Rotterdam Centraal", ["6", "14", "5a", "5b", None], iff_code="rtd")
        .station("sdm", "Schiedam Centrum", ["1"])
        .station("mt", "Metro Town", [None, None], mode="metro")
        .trip("SPR 5015", [("sdm", "1", "07:59"), ("rtd", "6", "08:03", "08:04")])
        .trip("SPR 28527", [("rtd", "14", "08:05"), ("sdm", "1", "08:30")])
        .trip("MET 1", [("rtd", None, "08:06"), ("mt", None, "08:20")])
        .build()
    )
    coords = {
        "rtd-6": (51.9248, 4.46864),
        "rtd-14": (51.92544, 4.46833),
        "rtd-5a": (51.9247, 4.4687),
        "rtd-5b": (51.9247, 4.4687),
        "rtd-m": (51.92395, 4.47),
    }
    snapshot = replace(
        net.snapshot,
        platforms=tuple(
            p if p.id not in coords else replace(p, lat=coords[p.id][0], lon=coords[p.id][1])
            for p in net.snapshot.platforms
        ),
    )
    return net, snapshot


def ctx_for(
    snapshot: TimetableSnapshot,
    from_: int,
    to: int,
    in_trip: int,
    out_trip: int,
    profile: MobilityProfile = RUNNING,
    at: int = 1797231780,
) -> TransferContext:
    return TransferContext(
        complex_idx=snapshot.platforms[from_].complex_idx,
        from_platform_idx=from_,
        to_platform_idx=to,
        profile=profile,
        at=at,
        inbound_trip_idx=in_trip,
        onward_trip_idx=out_trip,
    )


def path(**over: Any) -> PathFeatures:
    base: dict[str, Any] = {
        "horizontal_m": 100,
        "stairs_up_rise_m": 0,
        "stairs_down_rise_m": 0,
        "escalators": [],
        "lifts": 0,
        "safety_flags": [],
        "geometry": "osm",
        "segments": [],
    }
    base.update(over)
    return PathFeatures.model_validate(base)


def artefact(
    complex_id: str, pairs: list[dict[str, Any]], on_platform_m: float = 30
) -> StationArtefact:
    return StationArtefact.model_construct(
        format_version=1,
        complex_id=complex_id,
        name="x",
        coverage=Coverage.OSM_ROUTED,
        osm_timestamp=None,
        source_sha256=None,
        builder_version="test",
        on_platform_default_m=on_platform_m,
        platforms=[],
        pairs=[_pair(p) for p in pairs],
        unmapped_platforms=[],
        notes=[],
    )


def _pair(p: dict[str, Any]) -> Any:
    from sprinter_contracts.station import PlatformPair

    return PlatformPair.model_construct(**p)


def close(actual: float | None, expected: float, digits: int) -> bool:
    """Whether ``actual`` equals ``expected`` to ``digits`` decimal places:
    |actual − expected| < 10^−digits / 2. ``None`` is never close."""
    return actual is not None and abs(actual - expected) < 10.0**-digits / 2


def check_arrive_by(
    engine: SprinterEngine,
    models: TransferModels,
    snap: TimetableSnapshot,
    query: Query,
    overlay: RealtimeOverlay | None,
    now: int | None = None,
) -> SearchResult:
    """Decision D24 against the exhaustive reference for an arrive-by ``query``: the baseline
    is, per number of rides, the latest departure arriving by the deadline; every bet arrives in
    time, leaves later than the latest official option and has its saving, chance, lateness if
    missed, free-bet flag, cost and expected saving as defined; and (profiles without a
    confidence floor) for every best pass-2 departure in time that leaves later than the latest
    official option, a bet leaves no earlier with no more rides. The departure window loses no
    journey: nothing leaving after it, or from ``now`` on when there is none, arrives in time.
    Returns the result."""
    deadline = query.arrive_by
    assert deadline is not None
    result = engine.search(query, overlay, now)
    trip_index = {t.id: i for i, t in enumerate(snap.trips)}
    ev = planned_events(snap) if overlay is None else apply_overlay(snap, overlay, trip_index)
    complex_idx = {x.id: i for i, x in enumerate(snap.complexes)}
    profile = query.profile

    def ctx(frm: int, to: int, in_trip: int, out_trip: int, at: float) -> TransferContext:
        return TransferContext(
            snap.platforms[frm].complex_idx, frm, to, profile, at, in_trip, out_trip
        )  # type: ignore[arg-type]

    def official(frm: int, to: int, in_trip: int, out_trip: int, at: float) -> float | None:
        return models.conservative.needed_seconds(ctx(frm, to, in_trip, out_trip, at))  # type: ignore[attr-defined, no-any-return]

    def personal_or_official(
        frm: int, to: int, in_trip: int, out_trip: int, at: float
    ) -> float | None:
        cons = official(frm, to, in_trip, out_trip, at)
        pers = models.aggressive.needed_seconds(ctx(frm, to, in_trip, out_trip, at))  # type: ignore[attr-defined]
        return cons if pers is None else pers if cons is None else min(pers, cons)

    rides = max(1, query.max_transfers + 1)
    o, d = complex_idx[query.from_], complex_idx[query.to]

    modes = query.modes

    def in_time(first: float, last: float, needed: Any) -> Any:
        return deadline_points(
            reference_front(snap, ev, needed, o, d, first, last, rides, modes=modes), deadline
        )

    # Decision D34: no itinerary rides a mode the query leaves out.
    for it in (*result.baseline, *result.aggressive):
        ridden = [leg for leg in it.legs if isinstance(leg, RideLeg)]
        assert modes is None or all(leg.mode in modes for leg in ridden)
    window = result.window
    earliest = -math.inf if now is None else now
    if window is None:
        # No departure from ``now`` on can arrive in time, or no ride connects the stations.
        assert (result.baseline, result.aggressive) == ((), ())
        assert result.arrive_by_empty in ("past", "unreachable")
        assert in_time(max(earliest, deadline - 2 * 86400), deadline, lambda *_: 0) == []
        return result
    start, end = window.start, window.end
    if result.arrive_by_empty is not None:
        # Past: the clock cut the window's start and nothing from then on arrives in time.
        assert result.arrive_by_empty == "past" and start == now
        assert (result.baseline, result.aggressive) == ((), ())
        assert in_time(start, deadline, personal_or_official) == []
    assert end <= deadline and end - start <= query.window_s and start >= earliest
    assert end - start == query.window_s or start == now
    # Nothing leaving after the window arrives by the deadline, whatever the change rules.
    assert in_time(end + 1, deadline, lambda *_: 0) == []
    expected = deadline_points(
        reference_front(snap, ev, official, o, d, start, deadline, rides, modes=modes), deadline
    )
    baseline = sorted((it.departure, it.arrival, it.transfers + 1) for it in result.baseline)
    assert baseline == expected
    latest = max(expected, default=None)
    best2 = deadline_points(
        reference_front(snap, ev, personal_or_official, o, d, start, deadline, rides, modes=modes),
        deadline,
    )
    for it in result.aggressive:
        assert start <= it.departure <= deadline and it.arrival <= deadline
        assert it.transfers <= query.max_transfers
        legs = [leg for leg in it.legs if isinstance(leg, TransferLeg)]
        assert any(leg.tight for leg in legs)
        bet = it.bet
        assert bet is not None
        in_bet = [
            leg
            for leg in legs
            if leg.tight or any(dr.kind == "official-only" for dr in leg.risk.drivers)
        ]
        ps = [leg.risk.p_make for leg in in_bet]
        if any(p is None for p in ps):
            assert bet.p_make is None
        else:
            assert bet.p_make is not None
            assert abs(bet.p_make - math.prod(p for p in ps if p is not None)) < 1e-12
        fallbacks = [None if leg.fallback is None else leg.fallback.arrival for leg in in_bet]
        known = [f for f in fallbacks if f is not None]
        if len(known) < len(fallbacks):
            assert (bet.late_if_missed_s, bet.free_bet) == (None, False)
        else:
            assert bet.late_if_missed_s == max(known) - deadline
            assert bet.free_bet == all(f <= deadline for f in known)
        if latest is None:
            assert (it.saving_s, bet.saving_if_made_s, bet.expected_saving_s) == (None, None, None)
            assert bet.cost_if_missed_vs_baseline_s is None
            continue
        assert it.departure > latest[0]
        assert it.saving_s == it.departure - latest[0] == bet.saving_if_made_s
        if len(known) == len(fallbacks):
            assert bet.cost_if_missed_vs_baseline_s == max(known) - latest[1]
        if bet.p_make is None or len(known) < len(fallbacks):
            assert bet.expected_saving_s is None
        else:
            reach, lateness = 1.0, 0.0
            for leg, f in zip(in_bet, known, strict=True):
                assert leg.risk.p_make is not None
                lateness += reach * (1 - leg.risk.p_make) * max(0, f - deadline)
                reach *= leg.risk.p_make
            assert bet.expected_saving_s is not None
            assert abs(bet.expected_saving_s - (it.saving_s - lateness)) < 1e-6
    if profile.confidence_floor is None:
        for dep, _, r in best2:
            if latest is not None and dep <= latest[0]:
                continue
            assert any(it.departure >= dep and it.transfers + 1 <= r for it in result.aggressive)
    if not best2:
        assert (result.baseline, result.aggressive) == ((), ())
    return result
