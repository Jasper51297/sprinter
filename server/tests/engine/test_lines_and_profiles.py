"""Lines with several trains, and profile options: an earlier train of a line never hides a
journey, baseline risk does not depend on the whistle switch, diagnosis with several trains of a
line, the whistle warning only on tight changes, frozen profiles, fixed transfer terms under
extreme calibration, and the rule horizon on a line. The FIFO-consistent calibration of a single
change is tested in test_transfer.py."""

from __future__ import annotations

import dataclasses
from dataclasses import replace
from typing import Any

import pytest

from sprinter_contracts.delay_model import DelayModel
from sprinter_engine.engine import SprinterEngine
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.risk import create_risk_model
from sprinter_engine.testing import network
from sprinter_engine.testing.dsl import BuiltNetwork
from sprinter_engine.transfer import TransferInputError, create_transfer_models
from sprinter_engine.types import (
    CalibrationState,
    ExpectedTransfer,
    Itinerary,
    PairCalibrationEntry,
    PersonalCalibration,
    Query,
    TransferLeg,
)

from .helpers import close

SPRINT = DEFAULT_PROFILES["sprint"]
RELAXED = DEFAULT_PROFILES["relaxed"]


def engine_for(
    net: BuiltNetwork, delay: DelayModel | None = None, cal: CalibrationState | None = None
) -> SprinterEngine:
    snap = net.snapshot
    return SprinterEngine(
        snap, create_transfer_models(snap, net.stations, cal), create_risk_model(snap, delay, cal)
    )


def q(net: BuiltNetwork, frm: str, to: str, time: str, **over: Any) -> Query:
    return replace(
        Query(
            f"stoparea:{frm}",
            f"stoparea:{to}",
            net.time(time),
            3600,
            DEFAULT_PROFILES["running"],
            3,
        ),
        **over,
    )


def trip_id(net: BuiltNetwork, label: str) -> str:
    return net.snapshot.trips[net.trip_idx(label)].id


def trains(it: Itinerary) -> list[str]:
    return [leg.trip_id.split("@")[0] for leg in it.legs if not isinstance(leg, TransferLeg)]


def transfers(it: Itinerary) -> list[TransferLeg]:
    return [leg for leg in it.legs if isinstance(leg, TransferLeg)]


PUNCTUAL = DelayModel.model_validate(
    {
        "format_version": 1,
        "built_at": 0,
        "source": "test",
        "months": [],
        "bin_edges_s": [0, 60, 120, 7200],
        "entries": [{"level": "global", "n": 100, "arrival_delay_counts": [90, 10, 0]}],
    }
)
PEAK_SLOWER = CalibrationState(
    pairs={
        "stoparea:b|b-1|b-2|weekday-peak": PairCalibrationEntry(120, 5, 10),
        "stoparea:b|b-1|b-2|weekday-offpeak": PairCalibrationEntry(0, 5, 10),
    }
)


def line(with_ic10: bool, ic30: str = "09:01:15") -> BuiltNetwork:
    """o → x (IC 1), then the x → b line (IC 10 when ``with_ic10``, IC 20, IC 25), then b → d
    (IC 30, leaving at ``ic30``). Service date Friday 20261211."""
    b = (
        network()
        .station("o", "O", ["1"])
        .station("x", "X", ["1", "2"])
        .station("b", "B", ["1", "2"])
        .station("d", "D", ["1"])
        .trip("IC 1", [("o", "1", "08:30"), ("x", "2", "08:40")])
    )
    if with_ic10:
        b = b.trip("IC 10", [("x", "1", "08:50"), ("b", "1", "08:59")])
    return (
        b.trip("IC 20", [("x", "1", "08:51:30"), ("b", "1", "09:00:30")])
        .trip("IC 25", [("x", "1", "09:20"), ("b", "1", "09:29")])
        .trip("IC 30", [("b", "2", ic30), ("d", "1", "09:30")])
        .walk("b", "1", "2", horizontal_m=30, geometry="osm")
        .walk("x", "2", "1", horizontal_m=30, geometry="osm")
        .build()
    )


@pytest.mark.parametrize("with_ic10", [False, True])
def test_an_earlier_train_on_the_same_line_does_not_hide_the_journey(with_ic10: bool) -> None:
    net = line(with_ic10)
    r = engine_for(net, None, PEAK_SLOWER).search(q(net, "o", "d", "08:25", profile=SPRINT))
    assert net.time("09:30") in [it.arrival for it in (*r.baseline, *r.aggressive)]


def test_baseline_risk_does_not_depend_on_the_whistle_switch() -> None:
    net = (
        network()
        .station("a", "A", ["1"])
        .station("b", "B", ["1", "2"], standard_change_s=180)
        .station("c", "C", ["1"])
        .trip("IC 100", [("a", "1", "10:00"), ("b", "1", "10:10")])
        .trip("IC 200", [("b", "2", "10:13:05"), ("c", "1", "10:30")])
        .walk(
            "b",
            "1",
            "2",
            horizontal_m=105,
            stairs_up_rise_m=6,
            stairs_down_rise_m=6,
            geometry="osm",
        )
        .build()
    )
    engine = engine_for(net, PUNCTUAL)
    risks = []
    for respect in (False, True):
        profile = replace(RELAXED, respect_door_close_lead=respect)
        leg = transfers(engine.search(q(net, "a", "c", "09:55", profile=profile)).baseline[0])[0]
        risks.append((leg.risk, leg.required_pace_mps))
    assert risks[0] == risks[1]
    assert (risks[0][0].p_make, risks[0][0].band) == (None, "unknown")
    assert (
        risks[0][0].drivers[0].detail
        == "meets NS's change time (180 s), but your profile needs 190 s for the 185 s available"
    )
    assert (risks[0][0].drivers[0].code, risks[0][0].drivers[0].params) == (
        "official-only.change-time",
        {"officialS": 180, "personalS": 190, "availableS": 185},
    )


def test_explain_reports_dominated_by_not_cannot_be_reached() -> None:
    net = line(True, "09:05")
    d = engine_for(net).explain_transfer(
        q(net, "o", "d", "08:25", profile=SPRINT),
        ExpectedTransfer("stoparea:b", trip_id(net, "IC 20"), trip_id(net, "IC 30")),
    )
    assert d.kind == "dominated-by" and d.itinerary is not None
    assert trains(d.itinerary) == ["IC 1", "IC 10", "IC 30"]


def test_warns_about_the_whistle_only_on_tight_changes() -> None:
    net = (
        network()
        .station("o", "O", ["1"])
        .station("s", "S", ["1", "2"])
        .station("m", "M", ["1", "2"], standard_change_s=180)
        .station("d", "D", ["1"])
        .trip("IC 1", [("o", "1", "08:00"), ("s", "1", "08:10")])
        .trip("IC 2", [("s", "2", "08:11"), ("m", "1", "08:20")])
        .trip("IC 3", [("m", "2", "08:23:05"), ("d", "1", "08:40")])
        .trip("IC 4", [("s", "2", "08:31"), ("m", "1", "08:40")])
        .trip("IC 5", [("m", "2", "08:50"), ("d", "1", "09:10")])
        .walk("s", "1", "2", horizontal_m=30, geometry="osm")
        .walk("m", "1", "2", horizontal_m=489, geometry="osm")
        .build()
    )
    r = engine_for(net, PUNCTUAL).search(q(net, "o", "d", "07:55"))
    it = next(x for x in r.aggressive if trains(x) == ["IC 1", "IC 2", "IC 3"])
    second = transfers(it)[1]
    assert not second.tight
    assert second.slack_s < 20
    assert "boards-after-whistle" not in [d.kind for d in second.risk.drivers]
    assert second.personal_needed is not None
    assert close(second.personal_needed.seconds, 8 + 20 / 3.2 + 489 / 3.2 + 3, 9)


# One change at b: a 5 m walk with 25 s available.
SHORT_WALK = (
    network()
    .station("a", "A", ["1"])
    .station("b", "B", ["1", "2"])
    .station("c", "C", ["1"])
    .trip("IC 100", [("a", "1", "10:00"), ("b", "1", "10:10")])
    .trip("IC 200", [("b", "2", "10:10:25"), ("c", "1", "10:30")])
    .walk("b", "1", "2", horizontal_m=5, geometry="osm")
    .build()
)


def test_a_validated_profile_cannot_be_changed_to_skip_the_checks() -> None:
    """Profiles are frozen dataclasses: a mutation is refused, and a new value is checked."""
    profile = replace(SPRINT, respect_door_close_lead=True)
    engine_for(SHORT_WALK).search(q(SHORT_WALK, "a", "c", "09:55", profile=profile))
    with pytest.raises(dataclasses.FrozenInstanceError):
        profile.personal_reserve_s = -100  # type: ignore[misc]
    assert profile.personal_reserve_s == 0
    with pytest.raises(TransferInputError):
        engine_for(SHORT_WALK).search(
            q(SHORT_WALK, "a", "c", "09:55", profile=replace(profile, personal_reserve_s=-100))
        )


def test_keeps_alight_door_lead_and_reserve_under_extreme_calibration() -> None:
    """For the sprint profile with the whistle respected: alight 5 s + door lead 20 s +
    reserve 0 s."""
    cal = CalibrationState(
        personal={"sprint": PersonalCalibration(1e-9, 50)},
        pairs={"stoparea:b|b-1|b-2|weekday-offpeak": PairCalibrationEntry(-1e9, 5, 50)},
    )
    profile = replace(SPRINT, respect_door_close_lead=True)
    r = engine_for(SHORT_WALK, None, cal).search(q(SHORT_WALK, "a", "c", "09:55", profile=profile))
    for it in (*r.baseline, *r.aggressive):
        for leg in transfers(it):
            assert leg.needed.seconds >= 25 - 1e-9


def test_tries_a_close_later_train_for_its_designated_connection_not_one_far_behind() -> None:
    net = (
        network()
        .station("o", "O", ["1"])
        .station("p", "P", ["1", "2"])
        .station("s", "S", ["1"])
        .station("t", "T", ["1", "2"])
        .station("d", "D", ["1"])
        .trip("IC 1", [("o", "1", "07:50"), ("p", "1", "08:00")])
        .trip("SPR 2", [("p", "2", "08:05"), ("s", "1", "08:15"), ("t", "1", "08:25")])
        .trip("SPR 3", [("p", "2", "08:06"), ("s", "1", "08:16"), ("t", "1", "08:26")])
        .trip("SPR 9", [("p", "2", "08:20"), ("s", "1", "08:30"), ("t", "1", "08:40")])
        .trip("IC 4", [("t", "2", "08:26:30"), ("d", "1", "08:50")])
        .trip("IC 8", [("t", "2", "08:41"), ("d", "1", "09:05")])
        .rule("t", "1", "2", 0, from_trip="SPR 3", to_trip="IC 4")
        .rule("t", "1", "2", 0, from_trip="SPR 9", to_trip="IC 8")
        .build()
    )
    r = engine_for(net).search(q(net, "o", "d", "07:50", window_s=0, profile=RELAXED))
    assert [trains(b) for b in r.baseline] == [["IC 1", "SPR 3", "IC 4"]]
