"""Decision M11: the NS door-close lead (the whistle) is a profile option, off by default."""

from __future__ import annotations

import math
from dataclasses import replace
from typing import Any

from sprinter_contracts.delay_model import DelayModel
from sprinter_engine.engine import SprinterEngine
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.risk import create_risk_model
from sprinter_engine.testing import network
from sprinter_engine.testing.dsl import BuiltNetwork
from sprinter_engine.transfer import create_transfer_models
from sprinter_engine.types import Itinerary, MobilityProfile, Query, TransferLeg

PUNCTUAL = DelayModel.model_validate(
    {
        "format_version": 1,
        "built_at": 0,
        "source": "test",
        "months": [],
        "bin_edges_s": [0, 60, 7200],
        "entries": [{"level": "global", "n": 50, "arrival_delay_counts": [50, 0]}],
    }
)


def on(p: MobilityProfile) -> MobilityProfile:
    return replace(p, respect_door_close_lead=True)


def transfers(it: Itinerary) -> list[TransferLeg]:
    return [leg for leg in it.legs if isinstance(leg, TransferLeg)]


def kinds(leg: TransferLeg) -> list[str]:
    return [d.kind for d in leg.risk.drivers]


def engine_for(net: BuiltNetwork, delay: DelayModel | None = None) -> SprinterEngine:
    snap = net.snapshot
    return SprinterEngine(
        snap, create_transfer_models(snap, net.stations), create_risk_model(snap, delay)
    )


CROSS = (
    network()
    .station("o", "O", ["1"])
    .station("s", "S", ["1a", "1b"])
    .station("d", "D", ["1"])
    .trip("SPR 1", [("o", "1", "08:00"), ("s", "1a", "08:10")])
    .trip("SPR 2", [("s", "1b", "08:10:15"), ("d", "1", "08:30")])
    .trip("SPR 3", [("s", "1b", "08:40"), ("d", "1", "09:00")])
    .walk("s", "1a", "1b", horizontal_m=10, geometry="osm")
    .build()
)


def query(net: BuiltNetwork, profile: MobilityProfile, **over: Any) -> Query:
    return replace(Query("stoparea:o", "stoparea:d", net.time("07:55"), 600, profile, 2), **over)


def test_offers_boarding_after_the_whistle_when_off_flagged_and_with_a_probability() -> None:
    off = engine_for(CROSS, PUNCTUAL).search(query(CROSS, DEFAULT_PROFILES["sprint"]))
    leg = transfers(off.aggressive[0])[0]
    assert leg.needed.breakdown.door_lead == 0
    assert leg.slack_s < 20
    assert kinds(leg)[0] == "boards-after-whistle"
    driver = leg.risk.drivers[0]
    into = math.ceil(20 - leg.slack_s)
    assert (driver.code, driver.params) == ("boards-after-whistle", {"intoS": into, "leadS": 20})
    assert driver.detail.startswith(f"boarding {into} s into the last 20 s before departure")
    assert leg.risk.p_make is not None
    bet = off.aggressive[0].bet
    assert bet is not None and bet.expected_saving_s is not None
    respected = engine_for(CROSS, PUNCTUAL).search(query(CROSS, on(DEFAULT_PROFILES["sprint"])))
    assert respected.aggressive == ()


def test_adds_the_warning_only_when_the_slack_is_shorter_than_the_lead() -> None:
    roomy = (
        network()
        .station("o", "O", ["1"])
        .station("s", "S", ["1a", "1b"])
        .station("d", "D", ["1"])
        .trip("SPR 1", [("o", "1", "08:00"), ("s", "1a", "08:10")])
        .trip("SPR 2", [("s", "1b", "08:12"), ("d", "1", "08:30")])
        .rule("s", "1a", "1b", 2, min_s=180)
        .build()
    )
    it = engine_for(roomy).search(query(roomy, DEFAULT_PROFILES["running"])).aggressive[0]
    leg = transfers(it)[0]
    assert leg.slack_s >= 20
    assert "boards-after-whistle" not in kinds(leg)
    respected = engine_for(roomy).search(query(roomy, on(DEFAULT_PROFILES["running"])))
    for x in (*respected.aggressive, *respected.baseline):
        for leg2 in transfers(x):
            assert "boards-after-whistle" not in kinds(leg2)


def test_leaves_pass_1_and_every_fallback_unchanged_whichever_way_set() -> None:
    for base in DEFAULT_PROFILES.values():
        off_plan = engine_for(CROSS, PUNCTUAL).plan(query(CROSS, base, window_s=3600))
        on_plan = engine_for(CROSS, PUNCTUAL).plan(query(CROSS, on(base), window_s=3600))
        assert on_plan.pass1 == off_plan.pass1

        def shape(it: Itinerary) -> tuple[Any, ...]:
            return (
                it.departure,
                it.arrival,
                [
                    (
                        leg.conservative_needed_s,
                        leg.needed.seconds,
                        leg.available_s,
                        leg.risk,
                        leg.required_pace_mps,
                    )
                    for leg in transfers(it)
                ],
            )

        assert [shape(b) for b in on_plan.result.baseline] == [
            shape(b) for b in off_plan.result.baseline
        ]
    off = engine_for(CROSS).search(query(CROSS, DEFAULT_PROFILES["sprint"]))
    fallback = transfers(off.aggressive[0])[0].fallback
    assert fallback is not None and fallback.arrival == CROSS.time("09:00")
    direct = engine_for(CROSS).fallback_from(
        "stoparea:s",
        "s-1a",
        CROSS.time("08:10"),
        "stoparea:d",
        [CROSS.snapshot.trips[CROSS.trip_idx("SPR 2")].id],
    )
    assert direct is not None and direct.arrival == fallback.arrival
