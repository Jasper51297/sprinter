"""Risk model tests: the normal distribution, delay histograms and the risk model."""

from __future__ import annotations

import math
from dataclasses import replace
from typing import Any

from sprinter_contracts.delay_model import DelayEntry, DelayModel
from sprinter_engine.risk import (
    REALTIME_STALE_S,
    DelayIndex,
    band_of,
    create_risk_model,
    erfc,
    normal_cdf,
    series_of,
)
from sprinter_engine.risk.delay import DelayKey
from sprinter_engine.testing import network
from sprinter_engine.types import (
    CalibrationState,
    LiveInput,
    PairCalibrationEntry,
    RiskInput,
    TransferBreakdown,
    TransferEstimate,
)

from .helpers import close, path

EDGES = [-300, -60, 0, 60, 120, 180, 240, 300, 420, 600, 900, 1800, 7200]


def entry(level: str, counts: list[int], **keys: Any) -> DelayEntry:
    full = counts + [0] * (12 - len(counts))
    return DelayEntry.model_validate(
        {
            "level": level,
            "series": keys.get("series"),
            "station": keys.get("station"),
            "bucket": keys.get("bucket"),
            "n": sum(full),
            "arrival_delay_counts": full,
            "p_platform_change": keys.get("p_platform_change"),
        }
    )


def model(entries: list[DelayEntry]) -> DelayModel:
    return DelayModel(
        built_at=0, source="test", months=["2026-09"], bin_edges_s=EDGES, entries=entries
    )


def estimate(**over: Any) -> TransferEstimate:
    base = TransferEstimate(
        seconds=100,
        sigma_s=10,
        breakdown=TransferBreakdown(8, 6, 40, 20, 0, 20, 3, 3),
        path=path(horizontal_m=120, stairs_up_rise_m=6, stairs_down_rise_m=6),
        geometry="osm",
        assumptions=(),
        safety_flags=(),
    )
    return replace(base, **over)


PEAK = 1797231780  # 2026-12-14 (Monday) 08:03 Amsterdam: weekday-peak

NET = (
    network("20261214")
    .station("sdm", "Schiedam Centrum", ["1"], iff_code="sdm")
    .station("rtd", "Rotterdam Centraal", ["6", "14", None], iff_code="RTD")
    .station("ut", "Utrecht Centraal", ["5"])
    .trip("SPR 5015", [("sdm", "1", "07:59"), ("rtd", "6", "08:03")])
    .trip("SPR 28527", [("rtd", "14", "08:05"), ("ut", "5", "08:45")])
    .trip("MET 7", [("sdm", "1", "07:50"), ("rtd", None, "08:00")], mode="metro")
    .trip("TRAM 4", [("sdm", "1", "07:51"), ("rtd", None, "08:01")], mode="tram")
    .trip("BUS 9", [("sdm", "1", "07:52"), ("rtd", None, "08:02")], mode="bus")
    .trip("FERRY 2", [("sdm", "1", "07:53"), ("rtd", None, "08:03")], mode="ferry")
    .trip("X", [("rtd", "6", "08:10"), ("ut", "5", "08:50")])
    .rule("rtd", "6", "14", 3, from_trip="SPR 5015", to_trip="SPR 28527")
    .rule("rtd", "6", "14", 1, from_trip="SPR 5015", to_trip="X")
    .build()
)
SNAP = NET.snapshot


def inp(**over: Any) -> RiskInput:
    base = RiskInput(
        slack_s=15,
        needed=estimate(),
        complex_idx=1,
        inbound_trip_idx=NET.trip_idx("SPR 5015"),
        onward_trip_idx=NET.trip_idx("SPR 28527"),
        at=PEAK,
        onward_timepoint=True,
    )
    return replace(base, **over)


def kinds(risk: Any) -> list[str]:
    return [d.kind for d in risk.drivers]


def test_normal_distribution_matches_known_values() -> None:
    assert close(erfc(0), 1, 7)
    assert close(normal_cdf(0), 0.5, 7)
    assert close(normal_cdf(1.959964), 0.975, 6)
    assert close(normal_cdf(-1.959964), 0.025, 6)
    assert close(normal_cdf(8), 1, 9)
    assert close(normal_cdf(-8), 0, 9)


def test_derives_the_train_series() -> None:
    assert series_of("3567") == "3500"
    assert series_of("28527") == "28500"
    assert series_of("99") == "0"
    assert series_of(None) is None
    assert series_of("IC12") is None


def test_takes_the_most_specific_entry_with_at_least_30_samples() -> None:
    idx = DelayIndex(
        model(
            [
                entry(
                    "series_station_bucket",
                    [0, 0, 40],
                    series="5000",
                    station="rtd",
                    bucket="weekday-peak",
                ),
                entry(
                    "series_station_bucket",
                    [0, 0, 10],
                    series="28500",
                    station="rtd",
                    bucket="weekday-peak",
                ),
                entry("station_bucket", [0, 0, 0, 50], station="rtd", bucket="weekday-peak"),
                entry("station", [0, 0, 0, 0, 60], station="ut"),
                entry("global", [0, 0, 0, 0, 0, 70]),
            ]
        )
    )

    def at(series: str | None, station: str | None) -> str | None:
        e = idx.select(DelayKey(series, station, "weekday-peak"))
        return None if e is None else str(e.level)

    assert at("5000", "rtd") == "series_station_bucket"
    assert at("28500", "rtd") == "station_bucket"
    assert at(None, "rtd") == "station_bucket"
    assert at("5000", "ut") == "station"
    assert at("5000", "asd") == "global"
    assert at("5000", None) == "global"
    weekend = idx.select(DelayKey(None, "ut", "weekend"))
    assert weekend is not None and weekend.level == "station"


def test_has_no_entry_without_a_usable_global_one() -> None:
    key = DelayKey(None, None, "weekend")
    assert DelayIndex(model([])).select(key) is None
    assert DelayIndex(model([entry("global", [])])).select(key) is None
    small = DelayIndex(model([entry("global", [5])])).select(key)
    assert small is not None and small.n == 5


def test_finds_the_platform_change_share() -> None:
    idx = DelayIndex(
        model(
            [
                entry(
                    "station_bucket",
                    [40],
                    station="rtd",
                    bucket="weekday-peak",
                    p_platform_change=0.2,
                ),
                entry("station_bucket", [40], station="rtd", bucket="weekend"),
                entry("station", [40], station="rtd", p_platform_change=0.05),
            ]
        )
    )
    assert idx.platform_change(DelayKey(None, "rtd", "weekday-peak")) == 0.2
    assert idx.platform_change(DelayKey(None, "rtd", "weekend")) == 0.05
    assert idx.platform_change(DelayKey(None, "ut", "weekend")) is None
    assert idx.platform_change(DelayKey(None, None, "weekend")) is None


def test_reads_the_histogram_as_whole_minutes_on_the_lower_edges() -> None:
    zero = entry("global", [0, 0, 100])
    idx = DelayIndex(model([zero]))
    sigma = math.sqrt(10**2 + 300)
    for slack in (-30, 0, 30, 60, 90):
        assert close(idx.p_make(zero, slack, sigma), normal_cdf(slack / sigma), 12)
    wide = entry("global", [0, 0, 0, 0, 0, 0, 0, 10])
    p = DelayIndex(model([wide])).p_make(wide, 400, sigma)
    assert close(
        p, 0.5 * normal_cdf((400 - 300) / sigma) + 0.5 * normal_cdf((400 - 360) / sigma), 12
    )
    mixed = entry("global", [3, 10, 40, 25, 10, 5, 3, 2, 1, 1, 0, 1])
    mixed_idx = DelayIndex(model([mixed]))
    expected = 0.0
    for b, count in enumerate(mixed.arrival_delay_counts):
        minutes = list(range(EDGES[b], EDGES[b + 1], 60))
        for v in minutes:
            expected += (count / mixed.n / len(minutes)) * normal_cdf((45 - v) / sigma)
    first = mixed_idx.p_make(mixed, 45, sigma)
    assert close(first, expected, 12)
    # Same entry again: the cached minute weights give exactly the same answer.
    assert mixed_idx.p_make(mixed, 45, sigma) == first
    assert idx.delay_variance(zero) == 0
    assert close(DelayIndex(model([wide])).delay_variance(wide), 900, 9)


def test_risk_bands_use_0_9_and_0_7() -> None:
    assert band_of(0.9) == "high"
    assert band_of(0.8999) == "medium"
    assert band_of(0.7) == "medium"
    assert band_of(0.69) == "low"


ON_TIME = model(
    [
        entry(
            "station_bucket",
            [5, 30, 60, 5],
            station="rtd",
            bucket="weekday-peak",
            p_platform_change=0.3,
        ),
        entry("global", [5, 20, 50, 15, 10]),
    ]
)


def test_unknown_without_a_delay_model() -> None:
    risk = create_risk_model(SNAP).assess(inp())
    assert (risk.p_make, risk.band) == (None, "unknown")
    assert risk.drivers[0].kind == "no-delay-history"
    assert "platform-not-confirmed" in kinds(risk)


def test_unknown_for_a_metro_inbound_trip() -> None:
    risk = create_risk_model(SNAP, ON_TIME).assess(inp(inbound_trip_idx=NET.trip_idx("MET 7")))
    assert risk.p_make is None
    assert risk.drivers[0].kind == "no-delay-history"
    assert "metro" in risk.drivers[0].detail


def test_unknown_for_every_inbound_mode_but_rail_with_or_without_live_data() -> None:
    """Decisions R2, D31 and D32: the delay model covers rail only, so a metro, tram, bus (or any
    other) inbound trip never has a known chance, not even with live data or a lot of slack."""
    rm = create_risk_model(SNAP, ON_TIME)
    expected = {
        "MET 7": ("no-delay-history.metro", {}, "no delay history for metro yet"),
        "TRAM 4": ("no-delay-history.tram", {}, "no delay history for tram yet"),
        "BUS 9": ("no-delay-history.bus", {}, "no delay history for bus yet"),
        "FERRY 2": (
            "no-delay-history.other-mode",
            {"mode": "ferry"},
            "no delay history for ferry yet",
        ),
    }
    for label, (code, params, detail) in expected.items():
        for live in (
            None,
            LiveInput(0, 10),
            LiveInput(120, 10),
            LiveInput(0, REALTIME_STALE_S + 1),
        ):
            for slack in (15, 900):
                risk = rm.assess(
                    inp(inbound_trip_idx=NET.trip_idx(label), live=live, slack_s=slack)
                )
                assert (risk.p_make, risk.band) == (None, "unknown")
                first = risk.drivers[0]
                assert (first.kind, first.code, first.params, first.detail) == (
                    "no-delay-history",
                    code,
                    params,
                    detail,
                )
    # Without a delay model the reason is the missing model, whatever the mode.
    tram = create_risk_model(SNAP).assess(inp(inbound_trip_idx=NET.trip_idx("TRAM 4")))
    assert [d.code for d in tram.drivers][:1] == ["no-delay-history.no-model"]


def test_unknown_with_heuristic_geometry_until_outcomes_are_logged() -> None:
    heuristic = inp(
        needed=estimate(geometry="heuristic", sigma_s=30),
        from_platform_idx=NET.platform_idx("rtd", "6"),
        to_platform_idx=NET.platform_idx("rtd", "14"),
    )
    risk = create_risk_model(SNAP, ON_TIME).assess(heuristic)
    assert (risk.p_make, risk.band) == (None, "unknown")
    assert risk.drivers[0].kind == "heuristic-geometry"
    cal = CalibrationState(
        pairs={"stoparea:rtd|rtd-6|rtd-14|weekend": PairCalibrationEntry(0, 10, 4)}
    )
    assert create_risk_model(SNAP, ON_TIME, cal).assess(heuristic).p_make is not None
    no_pair = replace(heuristic, from_platform_idx=None, to_platform_idx=None)
    assert create_risk_model(SNAP, ON_TIME, cal).assess(no_pair).p_make is None
    # Rule R3 counts outcomes with their age weights: one old outcome is not enough, ...
    faded = CalibrationState(
        pairs={
            "stoparea:rtd|rtd-6|rtd-14|weekend": PairCalibrationEntry(0, 10, 0.4),
            "stoparea:rtd|rtd-6|rtd-14|weekday-peak": PairCalibrationEntry(0, 10, 0.5),
        }
    )
    old = create_risk_model(SNAP, ON_TIME, faded).assess(heuristic)
    assert (old.p_make, old.drivers[0].kind) == (None, "heuristic-geometry")
    assert "fewer than one logged outcome" in old.drivers[0].detail
    # ... but together over the time buckets they may be.
    enough = CalibrationState(
        pairs={
            "stoparea:rtd|rtd-6|rtd-14|weekend": PairCalibrationEntry(0, 10, 0.5),
            "stoparea:rtd|rtd-6|rtd-14|weekday-peak": PairCalibrationEntry(0, 10, 0.5),
        }
    )
    assert create_risk_model(SNAP, ON_TIME, enough).assess(heuristic).p_make is not None


def test_unknown_when_the_only_path_needs_a_lift() -> None:
    lift = estimate(path=path(horizontal_m=120, stairs_up_rise_m=6, stairs_down_rise_m=6, lifts=1))
    risk = create_risk_model(SNAP, ON_TIME).assess(inp(needed=lift))
    assert risk.p_make is None
    assert risk.drivers[0].kind == "lift-required"


def test_unknown_when_a_train_position_is_not_validated() -> None:
    # Decision D30: a stop-board position, or an NS position with too few agreeing items.
    rm = create_risk_model(SNAP, ON_TIME)
    assert rm.assess(inp()).p_make is not None
    for sources in (("stop-board",), ("ns",), ("ns", "stop-board")):
        risk = rm.assess(inp(unvalidated_positions=sources))
        assert (risk.p_make, risk.band) == (None, "unknown")
        drivers = [d for d in risk.drivers if d.code == "position-unvalidated"]
        assert [d.params["source"] for d in drivers] == list(sources)
        assert all("not yet validated" in d.detail for d in drivers)


def test_unknown_for_a_change_onto_a_bus_whose_time_is_an_estimate() -> None:
    """Decision D32: where the onward bus's stop is not a timing point it may leave early, so
    the chance is unknown, live or not, whatever the slack. Only a bus: another onward mode at
    such a stop keeps its chance."""
    rm = create_risk_model(SNAP, ON_TIME)
    bus = NET.trip_idx("BUS 9")
    assert rm.assess(inp(onward_trip_idx=bus)).p_make is not None
    for live in (None, LiveInput(0, 10)):
        for slack in (15, 900):
            risk = rm.assess(
                inp(onward_trip_idx=bus, onward_timepoint=False, live=live, slack_s=slack)
            )
            assert (risk.p_make, risk.band) == (None, "unknown")
            assert risk.drivers[0].code == "bus-time-approximate"
    for label in ("SPR 28527", "TRAM 4", "MET 7"):
        risk = rm.assess(inp(onward_trip_idx=NET.trip_idx(label), onward_timepoint=False))
        assert risk.p_make is not None, label
    # After the inbound mode's reason, before the geometry's.
    both = rm.assess(
        inp(
            inbound_trip_idx=NET.trip_idx("TRAM 4"),
            onward_trip_idx=bus,
            onward_timepoint=False,
            needed=estimate(geometry="heuristic", sigma_s=30),
        )
    )
    assert [d.code for d in both.drivers][:3] == [
        "no-delay-history.tram",
        "bus-time-approximate",
        "heuristic-geometry.no-outcomes",
    ]


def test_unknown_when_the_walk_crosses_train_tracks_at_a_level_crossing() -> None:
    """Decision M21: the barriers may close for the very train you are running to, so a change
    whose walk crosses train tracks at grade has no chance, live or not, whatever the slack.
    Crossing tram tracks is a warning only."""
    rm = create_risk_model(SNAP, ON_TIME)
    crossing = estimate(safety_flags=("level_crossing",))
    for live in (None, LiveInput(0, 10)):
        for slack in (15, 900):
            risk = rm.assess(inp(needed=crossing, live=live, slack_s=slack))
            assert (risk.p_make, risk.band) == (None, "unknown")
            first = risk.drivers[0]
            assert (first.kind, first.code, first.params) == (
                "level-crossing",
                "level-crossing",
                {},
            )
            assert first.detail == (
                "this walk crosses train tracks at a level crossing: the barriers may close for "
                "the train you're running to, so the chance is not estimated"
            )
    for flags in (("tram_tracks",), ("crowded", "narrow_platform"), ()):
        risk = rm.assess(inp(needed=estimate(safety_flags=flags)))
        assert risk.p_make is not None, flags
        assert "level-crossing" not in kinds(risk)
    # Listed first, before every other reason the chance is unknown.
    both = rm.assess(
        inp(
            inbound_trip_idx=NET.trip_idx("TRAM 4"),
            needed=estimate(safety_flags=("level_crossing", "tram_tracks"), geometry="heuristic"),
        )
    )
    assert [d.code for d in both.drivers][:3] == [
        "level-crossing",
        "no-delay-history.tram",
        "heuristic-geometry.no-outcomes",
    ]


def test_unknown_when_no_histogram_applies() -> None:
    risk = create_risk_model(SNAP, model([])).assess(inp())
    assert risk.p_make is None
    assert risk.drivers[0].kind == "no-delay-history"
    assert "usable" in risk.drivers[0].detail


def test_estimates_p_make_from_the_histogram_and_lists_the_drivers() -> None:
    rm = create_risk_model(SNAP, ON_TIME)
    tight = rm.assess(inp(slack_s=15))
    roomy = rm.assess(inp(slack_s=400))
    assert tight.p_make is not None and roomy.p_make is not None
    assert 0 < tight.p_make < roomy.p_make
    assert roomy.band == "high"
    assert rm.assess(inp(slack_s=-200)).band == "low"
    assert kinds(tight)[:2] == ["inbound-delay", "model-uncertainty"]
    assert "platform-change-likely" in kinds(tight)
    assert "platform-not-confirmed" in kinds(tight)
    narrow = create_risk_model(SNAP, model([entry("global", [0, 0, 100])]))
    assert narrow.assess(inp(needed=estimate(sigma_s=60))).drivers[0].kind == "model-uncertainty"


def test_names_the_platform_change_share_only_for_an_inbound_train() -> None:
    """The share comes from NS train statistics: a metro, tram or bus arriving at the same
    station does not have it."""
    rm = create_risk_model(SNAP, ON_TIME)
    assert "platform-change-likely" in kinds(rm.assess(inp()))
    assert "platform-change-likely" in kinds(rm.assess(inp(inbound_trip_idx=-1)))
    for label in ("MET 7", "TRAM 4", "BUS 9"):
        risk = rm.assess(inp(inbound_trip_idx=NET.trip_idx(label)))
        assert "platform-change-likely" not in kinds(risk), label


def test_uses_the_realtime_delay_in_live_mode_and_flags_stale_data() -> None:
    rm = create_risk_model(SNAP, ON_TIME)
    live = rm.assess(inp(slack_s=20, live=LiveInput(90, 30)))
    assert close(live.p_make, normal_cdf(20 / math.sqrt(100 + 900)), 9)
    assert live.drivers[0].kind == "inbound-delay"
    assert "platform-not-confirmed" not in kinds(live)
    on_time_live = rm.assess(inp(live=LiveInput(0, REALTIME_STALE_S)))
    assert on_time_live.drivers[0].kind == "model-uncertainty"
    assert close(on_time_live.p_make, normal_cdf(15 / math.sqrt(100 + 900)), 9)
    stale = rm.assess(inp(live=LiveInput(0, REALTIME_STALE_S + 1)))
    history = rm.assess(inp()).p_make
    assert stale.p_make is not None and history is not None
    assert close(stale.p_make, history, 12)
    assert "realtime-stale" in kinds(stale)
    unresolved = rm.assess(inp(live=LiveInput(0, 10), platform_confirmed=False))
    assert "platform-not-confirmed" in kinds(unresolved)
    assert REALTIME_STALE_S == 60


def test_names_the_official_rule() -> None:
    rm = create_risk_model(SNAP, ON_TIME)
    pair = {
        "from_platform_idx": NET.platform_idx("rtd", "6"),
        "to_platform_idx": NET.platform_idx("rtd", "14"),
    }
    assert "official-change-not-allowed" in kinds(rm.assess(inp(**pair)))
    assert "onward-may-wait" in kinds(rm.assess(inp(**pair, onward_trip_idx=NET.trip_idx("X"))))
    plain = rm.assess(inp(**pair, inbound_trip_idx=NET.trip_idx("MET 7")))
    assert "onward-may-wait" not in kinds(plain)


def test_copes_with_a_station_without_ns_code_and_an_unknown_trip() -> None:
    no_code = replace(SNAP, complexes=tuple(replace(c, iff_code=None) for c in SNAP.complexes))
    assert create_risk_model(no_code, ON_TIME).assess(inp()).p_make is not None
    assert create_risk_model(SNAP, ON_TIME).assess(inp(inbound_trip_idx=-1)).p_make is not None


def test_every_driver_carries_a_code_and_the_numbers_of_its_text() -> None:
    """Decision D27: the code is the kind (or kind.variant), and the parameters hold the numbers
    the English sentence shows."""
    rm = create_risk_model(SNAP, ON_TIME)
    pair = {
        "from_platform_idx": NET.platform_idx("rtd", "6"),
        "to_platform_idx": NET.platform_idx("rtd", "14"),
    }

    def codes(risk: Any) -> dict[str, tuple[dict[str, Any], str]]:
        return {d.code: (d.params, d.detail) for d in risk.drivers}

    history = codes(rm.assess(inp(**pair)))
    params, detail = history["inbound-delay.history"]
    assert params == {"level": "station_bucket", "samples": 100, "bucket": "weekday-peak"}
    assert detail == "inbound arrival delay (history: station bucket, n = 100)"
    assert history["model-uncertainty"] == (
        {"sigmaS": 10, "geometry": "osm"},
        "transfer time ± 10 s (osm geometry)",
    )
    assert history["platform-change-likely"] == (
        {"percent": 30},
        "30% of arrivals here use another platform than planned",
    )
    assert history["platform-not-confirmed"][0] == {}
    assert history["official-change-not-allowed"][0] == {}
    timed = codes(rm.assess(inp(**pair, onward_trip_idx=NET.trip_idx("X"))))
    assert timed["onward-may-wait"][0] == {}
    live = codes(rm.assess(inp(live=LiveInput(90.4, 61.6))))
    assert live["realtime-stale"] == ({"ageS": 62}, "realtime data is 62 s old")
    fresh = codes(rm.assess(inp(live=LiveInput(90.4, 30))))
    assert fresh["inbound-delay.realtime"] == (
        {"delayS": 90},
        "inbound running 90 s late (realtime)",
    )
    assert "no-delay-history.no-model" in codes(create_risk_model(SNAP).assess(inp()))
    metro = codes(rm.assess(inp(inbound_trip_idx=NET.trip_idx("MET 7"))))
    assert "no-delay-history.metro" in metro
    tram = codes(rm.assess(inp(inbound_trip_idx=NET.trip_idx("TRAM 4"))))
    assert tram["no-delay-history.tram"] == ({}, "no delay history for tram yet")
    bus = codes(rm.assess(inp(inbound_trip_idx=NET.trip_idx("BUS 9"))))
    assert bus["no-delay-history.bus"] == ({}, "no delay history for bus yet")
    early = codes(rm.assess(inp(onward_trip_idx=NET.trip_idx("BUS 9"), onward_timepoint=False)))
    assert early["bus-time-approximate"] == (
        {},
        "the bus's time at this stop is an estimate: it may leave early, so the chance is not "
        "estimated",
    )
    ferry = codes(rm.assess(inp(inbound_trip_idx=NET.trip_idx("FERRY 2"))))
    assert ferry["no-delay-history.other-mode"][0] == {"mode": "ferry"}
    assert "no-delay-history.no-entry" in codes(create_risk_model(SNAP, model([])).assess(inp()))
    heuristic = inp(needed=estimate(geometry="heuristic", sigma_s=30), **pair)
    assert "heuristic-geometry.no-outcomes" in codes(rm.assess(heuristic))
    faded = CalibrationState(
        pairs={"stoparea:rtd|rtd-6|rtd-14|weekend": PairCalibrationEntry(0, 10, 0.4)}
    )
    few = codes(create_risk_model(SNAP, ON_TIME, faded).assess(heuristic))
    assert "heuristic-geometry.few-outcomes" in few
    lift = estimate(path=path(horizontal_m=120, lifts=1))
    assert codes(rm.assess(inp(needed=lift)))["lift-required"][0] == {}
    crossing = estimate(safety_flags=("level_crossing",))
    assert codes(rm.assess(inp(needed=crossing)))["level-crossing"][0] == {}
    for risk in (rm.assess(inp(**pair)), rm.assess(inp(live=LiveInput(90, 30)))):
        for d in risk.drivers:
            assert d.code == d.kind or d.code.startswith(f"{d.kind}.")
