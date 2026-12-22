"""Risk of a change after a metro, tram or bus: the line delay model (decision R5)."""

from __future__ import annotations

import math
from dataclasses import replace
from typing import Any

import numpy as np
import pytest

from sprinter_contracts.delay_model import DelayEntry, DelayModel
from sprinter_data.delays.line_fit import LINE_BIN_EDGES_S
from sprinter_engine.columns import StringColumn
from sprinter_engine.risk import REALTIME_STALE_S, create_risk_model, normal_cdf
from sprinter_engine.risk.line import (
    LineDelayColumns,
    LineDelayIndex,
    LineEntry,
    line_key,
    line_of,
)
from sprinter_engine.testing import network
from sprinter_engine.types import LiveInput, RiskInput, TransferBreakdown, TransferEstimate

from .helpers import close, path

EDGES = LINE_BIN_EDGES_S
BINS = len(EDGES) - 1
ZERO = EDGES.index(0)  # the bin [0, 30)
PEAK = 1797231780  # 2026-12-14 (Monday) 08:03 Amsterdam: weekday-peak
WEEKEND = 1797231780 - 2 * 86400  # Saturday 12 December, 08:03

NET = (
    network("20261214")
    .station("sdm", "Schiedam Centrum", ["1"], iff_code="sdm")
    .station(
        "rtd",
        "Rotterdam Centraal",
        ["6", "14", None, (None, "tram"), (None, "bus")],
        iff_code="RTD",
    )
    .station("ut", "Utrecht Centraal", ["5"])
    .trip("SPR 5015", [("sdm", "1", "07:59"), ("rtd", "6", "08:03")])
    .trip("SPR 28527", [("rtd", "14", "08:05"), ("ut", "5", "08:45")])
    .trip(
        "MET 7",
        [("sdm", "1", "07:50"), ("rtd", None, "08:00")],
        mode="metro",
        realtime_trip_id="RET:M006:174373",
    )
    .trip(
        "TRAM 4",
        [("sdm", "1", "07:51"), ("rtd", (None, "tram"), "08:01")],
        mode="tram",
        realtime_trip_id="HTM:9:90003",
    )
    .trip(
        "TRAM 11",
        [("sdm", "1", "07:51"), ("rtd", (None, "tram"), "08:01")],
        mode="tram",
        realtime_trip_id="HTM:11:90004",
    )
    .trip(
        "BUS 9",
        [("sdm", "1", "07:52"), ("rtd", (None, "bus"), "08:02")],
        mode="bus",
        realtime_trip_id="QBUZZ:m090:1001",
    )
    .trip("BUS 2", [("sdm", "1", "07:52"), ("rtd", (None, "bus"), "08:02")], mode="bus")
    .build()
)
SNAP = NET.snapshot
STOP = {
    "MET 7": NET.platform_idx("rtd", None),
    "TRAM 4": NET.platform_idx("rtd", (None, "tram")),
    "TRAM 11": NET.platform_idx("rtd", (None, "tram")),
    "BUS 9": NET.platform_idx("rtd", (None, "bus")),
    "BUS 2": NET.platform_idx("rtd", (None, "bus")),
    "SPR 5015": NET.platform_idx("rtd", "6"),
}


def counts(**bins: int) -> list[int]:
    """Counts per bin: ``b6=40`` puts 40 arrivals in bin 6."""
    out = [0] * BINS
    for name, n in bins.items():
        out[int(name[1:])] = n
    return out


def columns(*entries: tuple[str, str, str, str | None, str | None, list[int]]) -> LineDelayColumns:
    rows = sorted(
        (line_key(lvl, mode, line, stop, bucket), c) for lvl, mode, line, stop, bucket, c in entries
    )
    return LineDelayColumns(
        built_at=0,
        bin_edges_s=tuple(EDGES),
        key=StringColumn.of(k for k, _ in rows),
        n=np.array([sum(c) for _, c in rows], dtype=np.int64),
        counts=np.array([c for _, c in rows], dtype=np.int32).reshape(len(rows), BINS),
    )


def index(*entries: tuple[str, str, str, str | None, str | None, list[int]]) -> LineDelayIndex:
    return LineDelayIndex(columns(*entries), min_samples=30)


ON_TIME_RAIL = DelayModel(
    built_at=0,
    source="test",
    months=["2026-09"],
    bin_edges_s=[-300, -60, 0, 60, 120, 180, 240, 300, 420, 600, 900, 1800, 7200],
    entries=[
        DelayEntry.model_validate(
            {"level": "global", "n": 100, "arrival_delay_counts": [0, 0, 100] + [0] * 9}
        )
    ],
)
TRAM_STOP = SNAP.platforms[STOP["TRAM 4"]].id
BUS_STOP = SNAP.platforms[STOP["BUS 9"]].id
METRO_STOP = SNAP.platforms[STOP["MET 7"]].id
LINES = index(
    ("line_stop_bucket", "tram", "HTM:9", TRAM_STOP, "weekday-peak", counts(b6=50, b7=30, b8=20)),
    ("line_stop", "tram", "HTM:9", TRAM_STOP, None, counts(b6=200)),
    ("line", "tram", "HTM:9", None, None, counts(b6=500)),
    ("line", "bus", "QBUZZ:m090", None, None, counts(b8=300, b13=100)),
    ("line_stop_bucket", "metro", "RET:M006", METRO_STOP, "weekday-peak", counts(b5=10, b6=90)),
)


def estimate(**over: Any) -> TransferEstimate:
    base = TransferEstimate(
        seconds=100,
        sigma_s=10,
        breakdown=TransferBreakdown(8, 6, 40, 20, 0, 20, 3, 3),
        path=path(horizontal_m=120),
        geometry="osm",
        assumptions=(),
        safety_flags=(),
    )
    return replace(base, **over)


def inp(label: str = "TRAM 4", **over: Any) -> RiskInput:
    base = RiskInput(
        slack_s=60,
        needed=estimate(),
        complex_idx=1,
        inbound_trip_idx=NET.trip_idx(label),
        onward_trip_idx=NET.trip_idx("SPR 28527"),
        at=PEAK,
        from_platform_idx=STOP[label],
        to_platform_idx=NET.platform_idx("rtd", "14"),
        onward_timepoint=True,
    )
    return replace(base, **over)


def codes(risk: Any) -> list[str]:
    return [d.code for d in risk.drivers]


def test_the_line_is_the_operator_and_line_of_the_realtime_trip_id() -> None:
    assert line_of("GVB:6:35032") == "GVB:6"
    assert line_of("RET:M006:174373") == "RET:M006"
    assert line_of("CXX:U020:1") == "CXX:U020"
    assert line_of("QBUZZ:m090:1001") == "QBUZZ:m090"
    for none in (None, "IFF:IC:3567", "IFF:BST:926619", "GVB:6", ":6:1", "GVB::1", ""):
        assert line_of(none) is None, none


def test_an_inbound_tram_with_history_gets_a_known_chance_and_the_line_driver() -> None:
    rm = create_risk_model(SNAP, ON_TIME_RAIL, line_delays=LINES)
    risk = rm.assess(inp())
    assert risk.p_make is not None and 0 < risk.p_make < 1
    history = next(d for d in risk.drivers if d.code == "inbound-delay.line-history")
    assert history.kind == "inbound-delay"
    assert history.params == {"level": "line_stop_bucket", "samples": 100, "bucket": "weekday-peak"}
    assert history.detail == "inbound arrival delay (line history: line stop bucket, n = 100)"
    assert "no-delay-history.tram" not in codes(risk)
    # The rail model's platform-change share never applies to a tram.
    assert "platform-change-likely" not in codes(risk)
    # Without the line model the same change is unknown, as before.
    plain = create_risk_model(SNAP, ON_TIME_RAIL).assess(inp())
    assert (plain.p_make, codes(plain)[0]) == (None, "no-delay-history.tram")


def test_the_chance_integrates_each_bin_as_a_uniform_density() -> None:
    """Delays are seconds: a bin's share is spread evenly over the bin, not on its lower edge."""
    rm = create_risk_model(SNAP, ON_TIME_RAIL, line_delays=LINES)
    sigma = math.sqrt(10**2 + 300)  # σ_model² + the ±30 s rounding of published minutes
    for slack in (-60, 0, 15, 45, 90, 400):
        expected = 0.0
        for share, lo in ((0.5, 0), (0.3, 30), (0.2, 60)):
            grid = np.arange(lo + 0.05, lo + 30, 0.1)
            expected += share * float(np.mean([normal_cdf((slack - d) / sigma) for d in grid]))
        assert close(rm.assess(inp(slack_s=slack)).p_make, expected, 5), slack


def _brute(edges: list[int], shares: dict[int, float], slack: float, sigma: float) -> float:
    """P(D + E ≤ slack) with D uniform within each bin, by a fine midpoint sum."""
    total = 0.0
    for b, share in shares.items():
        lo, hi = edges[b], edges[b + 1]
        step = (hi - lo) / 4000
        grid = lo + step * (np.arange(4000) + 0.5)
        total += share * float(np.mean([normal_cdf((slack - d) / sigma) for d in grid]))
    return total


def test_the_end_bins_and_a_negative_bin_integrate_exactly() -> None:
    """Early arrivals (the first bin, [−300, −180), and [−30, 0)) and the last bin
    ([1800, 7200), every delay of 30 minutes or more) as the brute-force sum has them."""
    assert (EDGES[0], EDGES[1], EDGES[-2], EDGES[-1]) == (-300, -180, 1800, 7200)
    entry_counts = counts(b0=10, b5=20, b6=40, **{f"b{BINS - 1}": 30})
    early_late = index(("line", "bus", "QBUZZ:m090", None, None, entry_counts))
    entry = early_late.select("bus", "QBUZZ:m090", None, "weekday-peak")
    assert entry is not None
    shares = {0: 0.1, 5: 0.2, 6: 0.4, BINS - 1: 0.3}
    for sigma in (math.sqrt(300), math.sqrt(60**2 + 300)):
        for slack in (-400, -250, -100, 0, 100, 900, 1500, 1799, 2500, 7000, 8000):
            got = early_late.p_make(entry, slack, sigma)
            assert abs(got - _brute(EDGES, shares, slack, sigma)) < 1e-6, (slack, sigma)


def test_half_an_hour_late_or_more_gives_no_chance_below_half_an_hour() -> None:
    """90 % on time and 10 % at 30 minutes or more: up to half an hour of slack, only the on-time
    90 % can make it."""
    late = index(("line", "bus", "QBUZZ:m090", None, None, counts(b6=900, **{f"b{BINS - 1}": 100})))
    entry = late.select("bus", "QBUZZ:m090", None, "weekday-peak")
    assert entry is not None
    sigma = math.sqrt(10**2 + 300)
    for slack in (1200, 1500, 1700):
        assert abs(late.p_make(entry, slack, sigma) - 0.9) < 1e-3, slack
    assert late.p_make(entry, 7300, sigma) > 0.999


def test_takes_the_most_specific_entry_with_enough_samples_of_the_same_line() -> None:
    thin = index(
        ("line_stop_bucket", "tram", "HTM:9", TRAM_STOP, "weekday-peak", counts(b6=29)),
        ("line_stop", "tram", "HTM:9", TRAM_STOP, None, counts(b6=40)),
        ("line_bucket", "tram", "HTM:9", None, "weekend", counts(b6=60)),
        ("line", "tram", "HTM:9", None, None, counts(b6=80)),
    )
    rm = create_risk_model(SNAP, ON_TIME_RAIL, line_delays=thin)

    def used(**over: Any) -> dict[str, Any]:
        risk = rm.assess(inp(**over))
        return next(d.params for d in risk.drivers if d.code == "inbound-delay.line-history")

    assert used() == {"level": "line_stop", "samples": 40, "bucket": None}
    # Without the arrival stop only the line's own levels are left.
    assert used(from_platform_idx=None) == {"level": "line", "samples": 80, "bucket": None}
    assert used(from_platform_idx=None, at=WEEKEND) == {
        "level": "line_bucket",
        "samples": 60,
        "bucket": "weekend",
    }
    entry = thin.select("tram", "HTM:9", TRAM_STOP, "weekday-peak")
    assert isinstance(entry, LineEntry)
    assert (entry.level, entry.n, entry.bucket) == ("line_stop", 40, None)


def test_no_fallback_to_other_lines_or_modes() -> None:
    rm = create_risk_model(SNAP, ON_TIME_RAIL, line_delays=LINES)
    # HTM line 11 arrives at the same stop as line 9, which has history: still unknown.
    other_line = rm.assess(inp("TRAM 11"))
    assert (other_line.p_make, other_line.band, codes(other_line)[0]) == (
        None,
        "unknown",
        "no-delay-history.tram",
    )
    # A tram that would carry a bus line's key does not use the bus's entry.
    assert LINES.select("tram", "QBUZZ:m090", None, "weekday-peak") is None
    assert LINES.select("bus", "HTM:9", TRAM_STOP, "weekday-peak") is None
    assert LINES.select("rail", "HTM:9", TRAM_STOP, "weekday-peak") is None
    # A bus without a realtime trip id has no line.
    no_id = rm.assess(inp("BUS 2"))
    assert (no_id.p_make, codes(no_id)[0]) == (None, "no-delay-history.bus")


@pytest.mark.parametrize(
    ("label", "mode"), [("TRAM 4", "tram"), ("BUS 9", "bus"), ("MET 7", "metro")]
)
def test_known_with_an_entry_and_unknown_without_for_every_line_mode(label: str, mode: str) -> None:
    known = create_risk_model(SNAP, ON_TIME_RAIL, line_delays=LINES).assess(inp(label))
    assert known.p_make is not None
    assert "inbound-delay.line-history" in codes(known)
    empty = create_risk_model(SNAP, ON_TIME_RAIL, line_delays=index())
    for live in (None, LiveInput(0, 10), LiveInput(120, 10), LiveInput(0, REALTIME_STALE_S + 1)):
        for slack in (15, 900):
            risk = empty.assess(inp(label, live=live, slack_s=slack))
            assert (risk.p_make, risk.band) == (None, "unknown")
            first = risk.drivers[0]
            assert (first.code, first.params, first.detail) == (
                f"no-delay-history.{mode}",
                {},
                f"no delay history for {mode} yet",
            )


def test_live_data_follows_the_rails_rules() -> None:
    rm = create_risk_model(SNAP, None, line_delays=LINES)
    live = rm.assess(inp(slack_s=20, live=LiveInput(90, 30)))
    assert close(live.p_make, normal_cdf(20 / math.sqrt(100 + 900)), 9)
    assert codes(live)[0] == "inbound-delay.realtime"
    on_time = rm.assess(inp(live=LiveInput(0, REALTIME_STALE_S)))
    assert codes(on_time)[0] == "model-uncertainty"
    stale = rm.assess(inp(live=LiveInput(0, REALTIME_STALE_S + 1)))
    history = rm.assess(inp())
    assert stale.p_make == history.p_make
    assert "realtime-stale" in codes(stale)
    assert "inbound-delay.line-history" in codes(stale)


def test_the_rail_model_and_the_line_model_are_independent() -> None:
    with_lines = create_risk_model(SNAP, ON_TIME_RAIL, line_delays=LINES)
    without = create_risk_model(SNAP, ON_TIME_RAIL)
    for slack in (15, 60, 400):
        a = with_lines.assess(inp("SPR 5015", slack_s=slack))
        b = without.assess(inp("SPR 5015", slack_s=slack))
        assert a == b
        assert "inbound-delay.history" in codes(a)
    # No rail model: a train is unknown, a tram with history is not.
    lines_only = create_risk_model(SNAP, None, line_delays=LINES)
    assert codes(lines_only.assess(inp("SPR 5015")))[0] == "no-delay-history.no-model"
    assert lines_only.assess(inp()).p_make is not None
    # Neither model: the reason stays the missing model, whatever the mode.
    neither = create_risk_model(SNAP).assess(inp())
    assert codes(neither)[0] == "no-delay-history.no-model"


def test_the_delay_term_is_listed_first_when_it_dominates() -> None:
    late = index(("line", "bus", "QBUZZ:m090", None, None, counts(b6=30, b17=30)))
    rm = create_risk_model(SNAP, None, line_delays=late)
    assert codes(rm.assess(inp("BUS 9")))[:2] == ["inbound-delay.line-history", "model-uncertainty"]
    narrow = create_risk_model(SNAP, None, line_delays=LINES)
    wide = inp(needed=estimate(sigma_s=60))
    assert codes(narrow.assess(wide))[:2] == ["model-uncertainty", "inbound-delay.line-history"]


def test_variance_of_uniform_bins() -> None:
    entry = LINES.select("bus", "QBUZZ:m090", None, "weekday-peak")
    assert entry is not None
    grid_lo = np.concatenate([np.arange(60.05, 90, 0.1), np.arange(240.05, 300, 0.1)])
    weights = np.concatenate(
        [np.full(len(np.arange(60.05, 90, 0.1)), 0.75 / 300), np.full(600, 0.25 / 600)]
    )
    mean = float(np.sum(weights * grid_lo))
    var = float(np.sum(weights * grid_lo**2)) - mean**2
    assert abs(LINES.delay_variance(entry) - var) < 1


def test_columns_must_agree_in_length() -> None:
    good = columns(("line", "tram", "HTM:9", None, None, counts(b6=30)))
    with pytest.raises(ValueError, match="length"):
        LineDelayColumns(0, tuple(EDGES), good.key, good.n, np.zeros((1, BINS - 1), np.int32))
