"""Engine tests: the two passes and the diff, bets and ranking, official rules, explain_transfer,
service dates and fallback_from."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from sprinter_contracts.delay_model import DelayModel
from sprinter_engine.engine import SprinterEngine, _official_only, bet_of, create_engine, rank
from sprinter_engine.lru import PROFILE_CACHE_SIZE
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.risk import create_risk_model
from sprinter_engine.search import raptor
from sprinter_engine.serialize import to_json
from sprinter_engine.testing import network
from sprinter_engine.testing.dsl import BuiltNetwork, NetworkBuilder
from sprinter_engine.transfer import TransferModels, create_transfer_models, validate
from sprinter_engine.transfer.rules import describe_rule
from sprinter_engine.types import (
    Bet,
    CalibrationState,
    ChangeRule,
    ExpectedTransfer,
    Fallback,
    Itinerary,
    PersonalCalibration,
    Query,
    Risk,
    TransferBreakdown,
    TransferEstimate,
    TransferLeg,
)

from .helpers import close, path

RUNNING = DEFAULT_PROFILES["running"]
HEURISTIC_RUNNING_S = 8 + 20 / 3.2 + 150 / 3.2 + 6 / 0.6 + 6 / 0.55 + 3


def engine_for(
    net: BuiltNetwork,
    *,
    stations: Any = None,
    delay_model: DelayModel | None = None,
    calibration: CalibrationState | None = None,
    snapshot: Any = None,
) -> SprinterEngine:
    snap = snapshot or net.snapshot
    return SprinterEngine(
        snap,
        create_transfer_models(snap, net.stations if stations is None else stations, calibration),
        create_risk_model(snap, delay_model, calibration),
    )


def query(net: BuiltNetwork, from_: str, to: str, time: str, **over: Any) -> Query:
    q = Query(
        from_=f"stoparea:{from_}",
        to=f"stoparea:{to}",
        depart_after=net.time(time),
        window_s=3600,
        profile=RUNNING,
        max_transfers=4,
    )
    return replace(q, **over)


def expected(net: BuiltNetwork, at: str, inbound: str, onward: str) -> ExpectedTransfer:
    trips = net.snapshot.trips
    return ExpectedTransfer(
        f"stoparea:{at}", trips[net.trip_idx(inbound)].id, trips[net.trip_idx(onward)].id
    )


def transfers(it: Itinerary) -> list[TransferLeg]:
    return [leg for leg in it.legs if isinstance(leg, TransferLeg)]


def trains(it: Itinerary) -> list[str | None]:
    return [leg.train_number for leg in it.legs if not isinstance(leg, TransferLeg)]


def hub() -> NetworkBuilder:
    """a ─IC 1 07:59─▶ hub 5 08:03 ─▶ c      hub 14 08:05 ─IC 2─▶ b 08:40 (tight: 2 min)
    a ─IC 4 08:10─▶ hub 5 08:14 ─▶ c      hub 14 08:20 ─IC 3─▶ b 08:55 (baseline)
    The hub's NS standard change time is 3 min."""
    return (
        network()
        .station("a", "A", ["1"])
        .station("hub", "Hub", ["5", "5a", "14"], standard_change_s=180)
        .station("b", "B", ["1"])
        .station("c", "C", ["1"])
        .trip("IC 1", [("a", "1", "07:59"), ("hub", "5", "08:03"), ("c", "1", "08:30")])
        .trip("IC 2", [("hub", "14", "08:05"), ("b", "1", "08:40")])
        .trip("IC 3", [("hub", "14", "08:20"), ("b", "1", "08:55")])
        .trip("IC 4", [("a", "1", "08:10"), ("hub", "5", "08:14"), ("c", "1", "08:40")])
    )


NET = hub().build()
ENGINE = engine_for(NET)
RESULT = ENGINE.search(query(NET, "a", "b", "07:59"))


# -- two passes and the diff ------------------------------------------------------------------


def test_returns_the_official_style_baseline() -> None:
    assert [(b.departure, b.arrival, b.transfers) for b in RESULT.baseline] == [
        (NET.time("08:10"), NET.time("08:55"), 1)
    ]
    leg = transfers(RESULT.baseline[0])[0]
    assert (leg.available_s, leg.conservative_needed_s, leg.slack_s, leg.tight) == (
        360,
        180,
        180,
        False,
    )
    assert leg.needed.breakdown.reserve == 180
    assert leg.fallback is None
    b = RESULT.baseline[0]
    assert (b.kind, b.label, b.saving_s, b.bet) == ("baseline", "baseline", None, None)


def test_offers_the_tight_connection_as_a_labelled_bet_with_its_fallback() -> None:
    assert len(RESULT.aggressive) == 1
    it = RESULT.aggressive[0]
    assert (it.kind, it.label, it.departure, it.arrival) == (
        "aggressive",
        "sprinter-estimate",
        NET.time("07:59"),
        NET.time("08:40"),
    )
    assert (it.transfers, it.worst_slack_band, it.saving_s) == (1, 2, 900)
    assert trains(it) == ["1", "2"]
    leg = transfers(it)[0]
    assert leg.available_s == 120
    assert close(leg.needed.seconds, HEURISTIC_RUNNING_S, 9)
    assert close(leg.slack_s, 120 - HEURISTIC_RUNNING_S, 9)
    assert (leg.conservative_needed_s, leg.tight) == (180, True)
    assert close(leg.required_pace_mps, 170 / (120 - 8 - 3 - (6 / 0.6 + 6 / 0.55)), 9)
    assert (leg.risk.p_make, leg.risk.band) == (None, "unknown")
    assert [d.kind for d in leg.risk.drivers] == [
        "no-delay-history",
        "heuristic-geometry",
        "platform-not-confirmed",
    ]
    fb = leg.fallback
    assert fb is not None and fb.itinerary is not None
    assert (fb.arrival, fb.cost_vs_plan_s, fb.cost_vs_baseline_s) == (NET.time("08:55"), 900, 0)
    assert (fb.itinerary.departure, fb.itinerary.arrival, fb.itinerary.transfers) == (
        NET.time("08:20"),
        NET.time("08:55"),
        0,
    )
    assert fb.itinerary.train_numbers == ("3",)
    assert it.bet == Bet(None, 900, 0, None, True)
    assert RESULT.diagnostics.runs > 2
    assert RESULT.diagnostics.labels > 0


def test_keeps_pass_2_at_least_as_good_as_pass_1() -> None:
    plan = ENGINE.plan(query(NET, "a", "b", "07:59"))
    assert min(j.arr for j in plan.pass2) <= min(j.arr for j in plan.pass1)


def test_is_pure_the_same_query_gives_the_same_answer() -> None:
    assert ENGINE.search(query(NET, "a", "b", "07:59")) == RESULT


def test_rejects_unknown_stations_and_answers_nothing_for_from_equal_to() -> None:
    with pytest.raises(KeyError):
        ENGINE.search(query(NET, "zz", "b", "07:59"))
    same = ENGINE.search(query(NET, "a", "a", "07:59"))
    assert (same.baseline, same.aggressive) == ((), ())


def test_respects_the_window_and_a_zero_window() -> None:
    exact = ENGINE.search(query(NET, "a", "b", "07:59", window_s=0))
    assert [i.departure for i in exact.aggressive] == [NET.time("07:59")]
    assert [trains(b) for b in exact.baseline] == [["1", "3"]]
    assert exact.aggressive[0].saving_s == 900
    between = ENGINE.search(query(NET, "a", "b", "08:00", window_s=0))
    assert (*between.baseline, *between.aggressive) == ()


def test_never_calls_a_ride_on_the_same_trip_a_transfer() -> None:
    direct = ENGINE.search(query(NET, "a", "c", "07:59"))
    assert all(not transfers(it) for it in direct.baseline)
    assert [trains(it) for it in direct.baseline] == [["1"], ["4"]]


def test_needs_the_engines_own_transfer_models() -> None:
    """The compiled search reads the transfer models' tables, so the engine accepts only the
    models made by create_transfer_models."""
    models = create_transfer_models(NET.snapshot)

    class Plain:
        kind = "aggressive"

        def estimate(self, ctx: Any) -> Any:
            return models.aggressive.estimate(ctx)

    with pytest.raises(TypeError):
        create_engine(
            NET.snapshot,
            TransferModels(models.conservative, Plain()),
            create_risk_model(NET.snapshot),
        )


class _Shifted:
    """A transfer model whose estimates are ``by`` seconds longer (None: it never finds a path),
    put on an engine after the search tables were built from the real model."""

    def __init__(self, model: Any, by: float | None) -> None:
        self.model = model
        self.by = by

    def estimate(self, ctx: Any) -> Any:
        e = self.model.estimate(ctx)
        return None if e is None or self.by is None else replace(e, seconds=e.seconds + self.by)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.model, name)


def test_refuses_to_emit_a_transfer_whose_estimate_disagrees_with_the_search(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broken = engine_for(NET)
    monkeypatch.setattr(broken, "personal", _Shifted(broken.personal, 1000))
    with pytest.raises(RuntimeError, match="internal"):
        broken.search(query(NET, "a", "b", "07:59"))


_STATE_GROUPS = {
    "labels": (
        "lab_arr",
        "lab_band",
        "lab_round",
        "lab_run",
        "lab_platform",
        "lab_trip",
        "lab_board",
        "lab_alight",
        "lab_parent",
        "lab_via",
        "lab_dep",
        "lab_cls",
        "lab_flags",
        "lab_dead",
        "node_label",
        "node_next",
    ),
    "pool": ("pool",),
    "route": ("rb_trip_pos", "rb_trip", "rb_band", "rb_parent", "rb_board", "rb_dep"),
    "targets": ("targets",),
    "found": ("found",),
}


@pytest.mark.parametrize("group", sorted(_STATE_GROUPS))
def test_runs_the_search_again_with_more_room_when_its_state_fills_up(
    group: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    q = query(NET, "a", "b", "07:59")
    normal = to_json(engine_for(NET).search(q))
    original = raptor.new_state
    rooms: list[int] = []

    def cramped(tt: Any, n_complexes: int, max_trips: int, room: int) -> raptor.State:
        state = original(tt, n_complexes, max_trips, room)
        rooms.append(room)
        if room > 8:
            return state
        return state._replace(**{name: getattr(state, name)[:1] for name in _STATE_GROUPS[group]})

    monkeypatch.setattr(raptor, "new_state", cramped)
    assert to_json(engine_for(NET).search(q)) == normal
    assert 32 in rooms


def test_keeps_per_profile_caches_bounded_without_changing_answers() -> None:
    """Profiles come with each request; the engine keeps per-profile work for the
    ``PROFILE_CACHE_SIZE`` most recently used ones."""
    engine = engine_for(NET)
    q = query(NET, "a", "b", "07:59")
    first = to_json(engine.search(q))
    for i in range(40):
        profile = replace(RUNNING, id=f"edited-{i}", flat_pace_mps=3 + i / 100)
        engine.search(replace(q, profile=profile))
    assert len(engine.personal.catalog._movements) == PROFILE_CACHE_SIZE
    assert len(engine.personal.catalog._selections) == PROFILE_CACHE_SIZE
    assert len(engine.personal._alphas) == PROFILE_CACHE_SIZE
    assert len(validate._CHECKED) == PROFILE_CACHE_SIZE
    assert RUNNING not in engine.personal.catalog._movements
    assert to_json(engine.search(q)) == first


# -- bets with known risk ---------------------------------------------------------------------

KNOWN = (
    hub()
    .walk(
        "hub", "5", "14", horizontal_m=150, stairs_down_rise_m=6, stairs_up_rise_m=6, geometry="osm"
    )
    .build()
)
PUNCTUAL = DelayModel.model_validate(
    {
        "format_version": 1,
        "built_at": 0,
        "source": "test",
        "months": [],
        "bin_edges_s": [-300, -60, 0, 60, 7200],
        "entries": [
            {
                "level": "global",
                "n": 100,
                "arrival_delay_counts": [0, 100, 0, 0],
            }
        ],
    }
)


def test_gives_p_make_band_and_the_expected_saving() -> None:
    it = (
        engine_for(KNOWN, delay_model=PUNCTUAL)
        .search(query(KNOWN, "a", "b", "07:59"))
        .aggressive[0]
    )
    leg = transfers(it)[0]
    assert leg.needed.geometry == "osm"
    p = leg.risk.p_make
    assert p is not None and p > 0.9
    assert leg.risk.band == "high"
    assert it.bet is not None
    assert close(it.bet.expected_saving_s, p * 900, 9)
    assert it.bet.p_make == p


def test_hides_known_options_below_the_confidence_floor() -> None:
    strict = replace(RUNNING, confidence_floor=1)
    engine = engine_for(KNOWN, delay_model=PUNCTUAL)
    assert engine.search(query(KNOWN, "a", "b", "07:59", profile=strict)).aggressive == ()
    unknown = engine_for(KNOWN).search(query(KNOWN, "a", "b", "07:59", profile=strict))
    assert len(unknown.aggressive) == 1


def test_explains_a_bet_hidden_by_the_confidence_floor_with_its_chance_and_the_floor() -> None:
    engine = engine_for(KNOWN, delay_model=PUNCTUAL)
    strict = replace(RUNNING, confidence_floor=1)
    q = query(KNOWN, "a", "b", "07:59", profile=strict)
    d = engine.explain_transfer(q, expected(KNOWN, "hub", "IC 1", "IC 2"))
    assert d.kind == "below-confidence-floor" and d.itinerary is not None
    shown = engine.search(query(KNOWN, "a", "b", "07:59")).aggressive[0]
    it = d.itinerary
    assert (trains(it), it.kind, it.departure, it.arrival) == (
        ["1", "2"],
        "aggressive",
        KNOWN.time("07:59"),
        KNOWN.time("08:40"),
    )
    assert shown.bet is not None and d.p_make == shown.bet.p_make
    assert d.p_make is not None and d.p_make < 1
    assert d.floor == 1


def test_uses_calibration_alpha_for_the_required_pace() -> None:
    cal = CalibrationState(personal={"running": PersonalCalibration(0.9, 30)})
    result = engine_for(KNOWN, calibration=cal).search(query(KNOWN, "a", "b", "07:59"))
    leg = transfers(result.aggressive[0])[0]
    vertical = 6 / 0.6 + 6 / 0.55
    assert close(leg.required_pace_mps, (0.9 * 170) / (120 - 8 - 3 - 0.9 * vertical), 9)


# -- level crossings (decision M21) -----------------------------------------------------------


def _hub_walk(*flags: str) -> BuiltNetwork:
    """KNOWN, with the walk 5 → 14 carrying ``flags``."""
    return (
        hub()
        .walk(
            "hub",
            "5",
            "14",
            horizontal_m=150,
            stairs_down_rise_m=6,
            stairs_up_rise_m=6,
            geometry="osm",
            safety_flags=list(flags),
        )
        .build()
    )


def test_a_tight_change_over_a_level_crossing_has_an_unknown_chance() -> None:
    net = _hub_walk("level_crossing")
    result = engine_for(net, delay_model=PUNCTUAL).search(query(net, "a", "b", "07:59"))
    (it,) = result.aggressive
    (leg,) = transfers(it)
    assert leg.tight and leg.needed.safety_flags == ("level_crossing",)
    assert (leg.risk.p_make, leg.risk.band) == (None, "unknown")
    assert leg.risk.drivers[0].code == "level-crossing"
    assert it.bet is not None and it.bet.p_make is None and it.bet.expected_saving_s is None
    # The official option's change over the same walk is unknown too, as bus-time-approximate.
    (official,) = transfers(result.baseline[0])
    assert official.risk.p_make is None
    assert official.risk.drivers[0].code == "level-crossing"


def test_crossing_tram_tracks_keeps_the_chance() -> None:
    net = _hub_walk("tram_tracks")
    it = engine_for(net, delay_model=PUNCTUAL).search(query(net, "a", "b", "07:59")).aggressive[0]
    (leg,) = transfers(it)
    assert leg.needed.safety_flags == ("tram_tracks",)
    assert leg.risk.p_make is not None and leg.risk.p_make > 0.9
    assert "level-crossing" not in [d.code for d in leg.risk.drivers]
    assert it.bet is not None and it.bet.p_make == leg.risk.p_make


def test_a_relaxed_change_over_a_level_crossing_leaves_the_bet_known() -> None:
    """M3: a bet's chance counts its tight changes only. The change at x has ten minutes and
    crosses train tracks: its own chance is unknown, the bet's is the tight change's."""
    net = (
        network()
        .station("a", "A", ["1"])
        .station("hub", "Hub", ["5", "14"], standard_change_s=180)
        .station("x", "X", ["1", "2"], standard_change_s=180)
        .station("d", "D", ["1"])
        .trip("IC 1", [("a", "1", "07:59"), ("hub", "5", "08:03")])
        .trip("IC 2", [("hub", "14", "08:05"), ("x", "1", "08:40")])
        .trip("IC 3", [("hub", "14", "08:20"), ("x", "1", "08:55")])
        .trip("IC 5", [("x", "2", "08:50"), ("d", "1", "09:20")])
        .trip("IC 6", [("x", "2", "09:20"), ("d", "1", "09:50")])
        .walk("hub", "5", "14", horizontal_m=150, stairs_down_rise_m=6, stairs_up_rise_m=6,
              geometry="osm")
        .walk("x", "1", "2", horizontal_m=120, geometry="osm", safety_flags=["level_crossing"])
        .build()
    )  # fmt: skip
    result = engine_for(net, delay_model=PUNCTUAL).search(query(net, "a", "d", "07:59"))
    (it,) = result.aggressive
    tight, relaxed = transfers(it)
    assert tight.tight and not relaxed.tight
    assert relaxed.needed.safety_flags == ("level_crossing",)
    assert relaxed.risk.p_make is None and relaxed.risk.drivers[0].code == "level-crossing"
    assert tight.risk.p_make is not None and tight.risk.p_make > 0.9
    assert it.bet is not None and it.bet.p_make == tight.risk.p_make
    assert it.bet.expected_saving_s is not None


# -- bet_of and rank --------------------------------------------------------------------------


def _leg(p: float | None, fallback: float | None, tight: bool = True) -> TransferLeg:
    # A minimal leg: only what bets and ranking read.
    return TransferLeg(
        complex_idx=0,
        inbound_trip_idx=0,
        onward_trip_idx=0,
        from_=None,  # type: ignore[arg-type]
        to=None,  # type: ignore[arg-type]
        available_s=0,
        needed=None,  # type: ignore[arg-type]
        conservative_needed_s=None,
        slack_s=0,
        required_pace_mps=None,
        tight=tight,
        risk=Risk(p, "unknown" if p is None else "high", ()),
        fallback=None if fallback is None else Fallback(None, fallback, None, None),  # type: ignore[arg-type]
        personal_needed=None,
    )


def test_chains_several_tight_transfers() -> None:
    bet = bet_of(1000, [_leg(0.8, 1300), _leg(1, None, False), _leg(0.5, 1500)], 1200)
    assert bet is not None
    expected_arrival = 0.2 * 1300 + 0.8 * 0.5 * 1500 + 0.8 * 0.5 * 1000
    assert close(bet.expected_saving_s, 1200 - expected_arrival, 9)
    assert (bet.p_make, bet.saving_if_made_s, bet.cost_if_missed_vs_baseline_s, bet.free_bet) == (
        0.4,
        200,
        300,
        False,
    )


def test_bets_unknown_without_probability_or_fallback_and_absent_without_baseline() -> None:
    a = bet_of(1000, [_leg(None, 1100)], 1200)
    assert a is not None and (a.p_make, a.expected_saving_s, a.free_bet) == (None, None, True)
    b = bet_of(1000, [_leg(0.9, None)], 1200)
    assert b is not None
    assert (b.p_make, b.expected_saving_s, b.cost_if_missed_vs_baseline_s, b.free_bet) == (
        0.9,
        None,
        None,
        False,
    )
    assert bet_of(1000, [_leg(0.9, 1100)], None) is None


def test_orders_bets_by_departure_then_arrival_then_transfers_whatever_the_chance() -> None:
    """Decision M17: departure order; the confidence floor hides only known chances below it."""

    def item(name: str, p: float | None, dep: float, arr: float, transfers: int = 1) -> Itinerary:
        return Itinerary(
            kind="aggressive",
            legs=(_leg(p, 0),),
            departure=dep,
            arrival=arr,
            transfers=transfers,
            worst_slack_band=0,
            saving_s=60,
            bet=Bet(p, 60, None, None if p is None else 30, False),
            label=name,  # type: ignore[arg-type]
        )

    ranked = rank(
        [
            item("late", 0.95, 900, 2000),
            item("unknown-early", None, 100, 1500),
            item("same-dep-later-arr", 0.6, 300, 1800),
            item("same-dep-more-transfers", 0.7, 300, 1700, transfers=2),
            item("same-dep-fewer-transfers", 0.7, 300, 1700, transfers=1),
        ],
        None,
    )
    assert [i.label for i in ranked] == [
        "unknown-early",
        "same-dep-fewer-transfers",
        "same-dep-more-transfers",
        "same-dep-later-arr",
        "late",
    ]
    floored = rank([item("a", 0.5, 1, 2), item("b", 0.8, 1, 2), item("c", None, 1, 2)], 0.7)
    assert [i.label for i in floored] == ["b", "c"]


def test_earlier_departures_are_shown_but_never_ones_that_have_left() -> None:
    """Decision M17: leaving after 08:10 with earlier_s = 30 min also considers 07:40-08:10,
    but never before the caller's clock; the 07:59 bet is still measured against the best
    official option leaving at or after it."""
    q = query(NET, "a", "b", "08:10", earlier_s=1800)
    plain = ENGINE.search(query(NET, "a", "b", "08:10"), None, NET.time("07:00"))
    assert plain.aggressive == ()
    assert plain.window is not None and plain.window.start == NET.time("08:10")

    earlier = ENGINE.search(q, None, NET.time("07:00"))
    assert earlier.window is not None and earlier.window.start == NET.time("07:40")
    assert [b.departure for b in earlier.aggressive] == [NET.time("07:59")]
    bet = earlier.aggressive[0].bet
    assert bet is not None and bet.saving_if_made_s == 15 * 60  # 08:40 against IC 3's 08:55
    assert [b.departure for b in earlier.baseline] == [NET.time("08:10")]

    left = ENGINE.search(q, None, NET.time("08:00"))  # 07:59 has left
    assert left.window is not None and left.window.start == NET.time("08:00")
    assert left.aggressive == ()
    late = ENGINE.search(q, None, NET.time("09:00"))  # asked for a time already past
    assert late.window is not None and late.window.start == NET.time("08:10")


def test_earlier_departures_change_nothing_when_arriving_by() -> None:
    q = query(NET, "a", "b", "08:00", depart_after=None, arrive_by=NET.time("09:00"))
    assert ENGINE.search(replace(q, earlier_s=1800), None, NET.time("07:00")) == ENGINE.search(
        q, None, NET.time("07:00")
    )


def test_earlier_s_must_not_be_negative() -> None:
    with pytest.raises(ValueError, match="earlier_s"):
        query(NET, "a", "b", "08:10", earlier_s=-1)


# -- official change rules --------------------------------------------------------------------


def _first(result: Any, train: str) -> Itinerary:
    return next(b for b in result.baseline if trains(b)[0] == train)


def test_type_0_makes_the_two_minute_change_official() -> None:
    net = hub().rule("hub", "5", "14", 0, from_trip="IC 1", to_trip="IC 2").build()
    engine = engine_for(net)
    r = engine.search(query(net, "a", "b", "07:59"))
    assert ["1", "2"] in [trains(b) for b in r.baseline]
    assert r.aggressive == ()
    leg = transfers(_first(r, "1"))[0]
    assert (leg.conservative_needed_s, leg.tight, leg.slack_s) == (0, False, 120)
    d = engine.explain_transfer(query(net, "a", "b", "07:59"), expected(net, "hub", "IC 1", "IC 2"))
    assert d.kind == "found"


def test_type_1_is_official_and_flagged_onward_may_wait() -> None:
    net = hub().rule("hub", "5", "14", 1, from_trip="IC 1", to_trip="IC 2").build()
    r = engine_for(net).search(query(net, "a", "b", "07:59"))
    assert "onward-may-wait" in [d.kind for d in transfers(_first(r, "1"))[0].risk.drivers]


def test_type_2_sets_the_official_minimum() -> None:
    tight = hub().rule("hub", "5", "14", 2, min_s=150, from_trip="IC 1").build()
    assert len(engine_for(tight).search(query(tight, "a", "b", "07:59")).aggressive) == 1
    official = hub().rule("hub", "5", "14", 2, min_s=100, from_trip="IC 1").build()
    r = engine_for(official).search(query(official, "a", "b", "07:59"))
    assert r.aggressive == ()
    assert transfers(_first(r, "1"))[0].conservative_needed_s == 100


def test_type_3_leaves_the_change_to_pass_2_as_a_bet() -> None:
    net = hub().rule("hub", "5", "14", 3, from_trip="IC 4", to_trip="IC 3").build()
    r = engine_for(net).search(query(net, "a", "b", "07:59"))
    assert [trains(b) for b in r.baseline] == [["1", "3"]]
    forbidden = next(it for it in r.aggressive if trains(it)[0] == "4")
    leg = transfers(forbidden)[0]
    assert (leg.conservative_needed_s, leg.tight) == (None, True)
    assert "official-change-not-allowed" in [d.kind for d in leg.risk.drivers]
    assert (forbidden.saving_s, forbidden.bet) == (None, None)


def station_time_hub(station_time_s: int | None, available_s: int) -> BuiltNetwork:
    """IC 1 reaches Hub platform 5 at 08:03:00; IC 2 leaves platform 14 ``available_s`` later and
    reaches B at 08:40; IC 3 leaves at 08:20 and reaches B at 08:55. No change rule: pass 1 uses
    Hub's NS standard change time (decision D28), or the 180 s rail default without one."""
    leave = 8 * 3600 + 3 * 60 + available_s
    at = f"{leave // 3600:02d}:{leave % 3600 // 60:02d}:{leave % 60:02d}"
    return (
        network()
        .station("a", "A", ["1"])
        .station("hub", "Hub", ["5", "14"], standard_change_s=station_time_s)
        .station("b", "B", ["1"])
        .trip("IC 1", [("a", "1", "07:59"), ("hub", "5", "08:03")])
        .trip("IC 2", [("hub", "14", at), ("b", "1", "08:40")])
        .trip("IC 3", [("hub", "14", "08:20"), ("b", "1", "08:55")])
        .build()
    )


@pytest.mark.parametrize(
    ("station_time_s", "available_s", "official"),
    [
        (120, 150, True),  # NS allows 2 min here: a 150 s change is official
        (None, 150, False),  # without a station time the relaxed walk (225 s, M18) refuses it
        (300, 240, False),  # NS asks 5 min here: a 240 s change is not official
        (None, 240, True),
        (300, 300, True),
        (420, 400, False),  # above the 300 s between modes: the rule horizon grows with it
    ],
)
def test_pass_1_uses_the_station_change_time(
    station_time_s: int | None, available_s: int, official: bool
) -> None:
    net = station_time_hub(station_time_s, available_s)
    r = engine_for(net).search(query(net, "a", "b", "07:59"))
    # Decision M18: without a station time, never less than the relaxed profile needs for the
    # estimated 150 m with 6 m of stairs each way (more than the 180 s rail default).
    relaxed = 20 + 20 / 1.3 + 150 / 1.3 + 6 / 0.25 + 6 / 0.3 + 20 + 10
    needed = station_time_s if station_time_s is not None else relaxed
    assert (["1", "2"] in [trains(b) for b in r.baseline]) is official
    if official:
        leg = transfers(_first(r, "1"))[0]
        assert close(leg.conservative_needed_s, needed, 9)
        code = "official.station-time" if station_time_s is not None else "official.relaxed-floor"
        assert [a.code for a in leg.needed.assumptions] == [code]
        assert r.aggressive == ()
    else:
        # Pass 2 (Running, about 85 s here) offers the refused change as a bet, saving 15 min.
        assert [trains(b) for b in r.baseline] == [["1", "3"]]
        bet = next(it for it in r.aggressive if trains(it) == ["1", "2"])
        assert close(transfers(bet)[0].conservative_needed_s, needed, 9)
        assert bet.saving_s == 15 * 60


def test_a_designated_connection_too_short_for_anyone_has_no_required_pace() -> None:
    net = (
        network()
        .station("a", "A", ["1"])
        .station("hub", "Hub", ["5", "14"])
        .station("b", "B", ["1"])
        .trip("IC 1", [("a", "1", "07:59"), ("hub", "5", "08:03")])
        .trip("IC 2", [("hub", "14", "08:03:30"), ("b", "1", "08:40")])
        .rule("hub", "5", "14", 0, from_trip="IC 1", to_trip="IC 2")
        .build()
    )
    leg = transfers(engine_for(net).search(query(net, "a", "b", "07:59")).baseline[0])[0]
    assert (leg.available_s, leg.required_pace_mps, leg.tight) == (30, None, False)


# -- explain_transfer -------------------------------------------------------------------------

Q = query(NET, "a", "b", "07:59")


def test_finds_the_expected_transfer() -> None:
    d = ENGINE.explain_transfer(Q, expected(NET, "hub", "IC 1", "IC 2"))
    assert d.kind == "found" and d.itinerary is not None
    assert trains(d.itinerary) == ["1", "2"]


def test_names_a_trip_that_is_not_in_the_snapshot() -> None:
    e = expected(NET, "hub", "IC 1", "IC 2")
    a = ENGINE.explain_transfer(Q, replace(e, arrive_trip_id="x@1"))
    assert (a.kind, a.trip_id) == ("trip-not-in-snapshot", "x@1")
    b = ENGINE.explain_transfer(Q, replace(e, depart_trip_id="y@1"))
    assert (b.kind, b.trip_id) == ("trip-not-in-snapshot", "y@1")


def test_gives_the_time_breakdown_when_infeasible() -> None:
    d = ENGINE.explain_transfer(
        replace(Q, profile=DEFAULT_PROFILES["relaxed"]), expected(NET, "hub", "IC 1", "IC 2")
    )
    assert d.kind == "infeasible" and d.needed is not None
    assert d.available_s == 120
    assert close(d.needed.seconds, 20 + 20 / 1.3 + 150 / 1.3 + 6 / 0.3 + 6 / 0.25 + 10, 9)


def test_says_when_the_inbound_train_cannot_be_reached_in_the_window() -> None:
    d = ENGINE.explain_transfer(query(NET, "a", "b", "08:00"), expected(NET, "hub", "IC 1", "IC 2"))
    assert d.kind == "outside-window" and "train 1" in (d.detail or "")
    trip = NET.snapshot.trips[NET.trip_idx("IC 1")]
    assert (d.code, d.params) == (
        "outside-window.inbound-unreachable",
        {
            "trainNumber": "1",
            "tripId": trip.id,
            "complexId": "stoparea:hub",
            "stationName": "Hub",
            "arrival": NET.time("08:03"),
            "windowStart": NET.time("08:00"),
            "windowEnd": NET.time("09:00"),
        },
    )


def test_explains_with_the_searchs_own_window_earlier_departures_included() -> None:
    """Decision M17: a transfer reachable only before ``depart_after`` is found when
    ``earlier_s`` reaches it, and the window reported is the one searched (not before now)."""
    e = expected(NET, "hub", "IC 1", "IC 2")
    q = query(NET, "a", "b", "08:10", earlier_s=1800)
    found = ENGINE.explain_transfer(q, e, None, NET.time("07:00"))
    assert found.kind == "found" and found.itinerary is not None
    assert found.itinerary.departure == NET.time("07:59")
    plain = ENGINE.explain_transfer(replace(q, earlier_s=0), e, None, NET.time("07:00"))
    assert plain.kind == "outside-window" and plain.params is not None
    assert plain.params["windowStart"] == NET.time("08:10")
    left = ENGINE.explain_transfer(q, e, None, NET.time("08:00"))  # 07:59 has left
    assert left.kind == "outside-window" and left.params is not None
    assert (left.params["windowStart"], left.params["windowEnd"]) == (
        NET.time("08:00"),
        NET.time("09:10"),
    )


def test_says_how_many_transfers_it_would_need() -> None:
    d = ENGINE.explain_transfer(replace(Q, max_transfers=0), expected(NET, "hub", "IC 1", "IC 2"))
    assert (d.kind, d.needed_transfers) == ("max-transfers", 1)


def test_names_the_itinerary_that_beats_it() -> None:
    better = hub().trip("IC 5", [("a", "1", "07:59"), ("b", "1", "08:35")]).build()
    d = engine_for(better).explain_transfer(
        query(better, "a", "b", "07:59"), expected(better, "hub", "IC 1", "IC 2")
    )
    assert d.kind == "dominated-by" and d.itinerary is not None
    assert (d.itinerary.arrival, d.itinerary.transfers) == (better.time("08:35"), 0)


def test_keeps_the_in_window_journey_and_hides_a_bet_that_saves_nothing() -> None:
    """IC 7 leaves after a zero window and arrives two minutes earlier, without a change. The
    07:59 journey stays in pass 2; its bet saves -120 s, so it is not shown (decision M12)."""
    net2 = hub().trip("IC 7", [("a", "1", "08:05"), ("b", "1", "08:38")]).build()
    q2 = query(net2, "a", "b", "07:59", window_s=0)
    engine2 = engine_for(net2)
    plan = engine2.plan(q2)
    assert any(j.dep == net2.time("07:59") and j.arr == net2.time("08:40") for j in plan.pass2)
    assert plan.result.aggressive == ()
    d = engine2.explain_transfer(q2, expected(net2, "hub", "IC 1", "IC 2"))
    assert d.kind == "saves-no-time" and d.itinerary is not None
    it = d.itinerary
    assert (trains(it), it.departure, it.arrival, it.kind) == (
        ["7"],
        net2.time("08:05"),
        net2.time("08:38"),
        "baseline",
    )


def test_hides_a_bet_that_saves_no_time_against_an_official_option() -> None:
    """Decision M12. An official route via c (IC 1, IC 8, IC 9, two changes) also reaches b at
    08:40: it does not dominate the 1-transfer bet, but the bet saves nothing."""
    same = (
        hub()
        .station("d", "D", ["1"])
        .trip("IC 8", [("c", "1", "08:34"), ("d", "1", "08:36")])
        .trip("IC 9", [("d", "1", "08:39:30"), ("b", "1", "08:40")])
        .build()
    )
    r = engine_for(same).search(query(same, "a", "b", "07:59"))
    assert (["1", "8", "9"], same.time("08:40")) in [(trains(b), b.arrival) for b in r.baseline]
    assert r.aggressive == ()
    d = engine_for(same).explain_transfer(
        query(same, "a", "b", "07:59"), expected(same, "hub", "IC 1", "IC 2")
    )
    assert d.kind == "saves-no-time" and d.itinerary is not None
    assert (trains(d.itinerary), d.itinerary.departure, d.itinerary.arrival) == (
        ["1", "8", "9"],
        same.time("07:59"),
        same.time("08:40"),
    )
    assert len(engine_for(NET).search(query(NET, "a", "b", "07:59")).aggressive) == 1


def test_keeps_a_bet_without_an_official_reference() -> None:
    """Decision M12 hides only bets that save no time. NS forbids IC 4 → IC 3, so no official
    journey leaves at 08:10 or later and the time saved by the IC 4 bet is unknown; it stays."""
    net = hub().rule("hub", "5", "14", 3, from_trip="IC 4", to_trip="IC 3").build()
    r = engine_for(net).search(query(net, "a", "b", "07:59"))
    unreferenced = [it for it in r.aggressive if trains(it)[0] == "4"]
    assert len(unreferenced) == 1
    assert unreferenced[0].saving_s is None


def test_reports_no_legal_path_when_the_models_have_none(monkeypatch: pytest.MonkeyPatch) -> None:
    """The plan is made with the real models (the relaxed profile cannot make IC 1 → IC 2);
    the change is then judged by models that find no path at all."""
    none = engine_for(NET)
    plan = none.plan

    def plan_then_lose_every_path(q: Query, overlay: Any = None, now: Any = None) -> Any:
        made = plan(q, overlay, now)
        monkeypatch.setattr(none, "personal", _Shifted(none.personal, None))
        monkeypatch.setattr(none, "conservative", _Shifted(none.conservative, None))
        return made

    monkeypatch.setattr(none, "plan", plan_then_lose_every_path)
    d = none.explain_transfer(
        replace(Q, profile=DEFAULT_PROFILES["relaxed"]), expected(NET, "hub", "IC 1", "IC 2")
    )
    assert d.kind == "no-path" and "no legal walking path" in (d.detail or "")
    assert (d.code, d.params) == (
        "no-path.no-walking-path",
        {"complexId": "stoparea:hub", "stationName": "Hub"},
    )


def test_says_when_the_destination_cannot_be_reached_after_the_onward_train() -> None:
    dead = hub().trip("IC 6", [("hub", "14", "08:06"), ("c", "1", "08:30")]).build()
    d = engine_for(dead).explain_transfer(
        query(dead, "a", "b", "07:59"), expected(dead, "hub", "IC 1", "IC 6")
    )
    assert d.kind == "outside-window" and "destination" in (d.detail or "")
    assert d.code == "outside-window.destination-unreachable"
    assert d.params == {
        "trainNumber": "6",
        "tripId": dead.snapshot.trips[dead.trip_idx("IC 6")].id,
        "transfers": 7,
    }


def test_reports_stations_calls_and_boarding_rules_that_make_it_impossible() -> None:
    e = expected(NET, "hub", "IC 1", "IC 2")
    zz = ENGINE.explain_transfer(Q, replace(e, complex_id="stoparea:zz"))
    assert zz.kind == "no-path" and "stoparea:zz" in (zz.detail or "")
    assert (zz.code, zz.params) == ("no-path.unknown-station", {"complexId": "stoparea:zz"})
    c = ENGINE.explain_transfer(Q, expected(NET, "c", "IC 1", "IC 2"))
    assert c.kind == "no-path" and "does not call" in (c.detail or "")
    assert c.code == "no-path.does-not-call" and c.params is not None
    assert (c.params["trainNumber"], c.params["stationName"]) == ("2", "C")
    ev = NET.snapshot.events
    ic1_hub = NET.snapshot.trips[NET.trip_idx("IC 1")].first_event + 1
    ic2_hub = NET.snapshot.trips[NET.trip_idx("IC 2")].first_event
    drop = ev.drop_off.copy()
    drop[ic1_hub] = 1
    no_alight = replace(NET.snapshot, events=replace(ev, drop_off=drop))
    d1 = engine_for(NET, snapshot=no_alight).explain_transfer(Q, e)
    assert d1.kind == "no-path" and "does not let passengers off" in (d1.detail or "")
    assert d1.code == "no-path.no-alighting"
    pick = ev.pickup.copy()
    pick[ic2_hub] = 1
    blocked = engine_for(NET, snapshot=replace(NET.snapshot, events=replace(ev, pickup=pick)))
    assert blocked.search(Q).aggressive == ()
    d2 = blocked.explain_transfer(Q, e)
    assert d2.kind == "no-path" and "does not take passengers" in (d2.detail or "")
    assert d2.code == "no-path.no-boarding"


# -- overnight and across service dates -------------------------------------------------------


def test_plans_through_midnight_with_absolute_times() -> None:
    net = (
        network("20261211")
        .station("a", "A", ["1"])
        .station("hub", "Hub", ["5", "14"])
        .station("b", "B", ["1"])
        .trip("IC 9", [("a", "1", "23:50"), ("hub", "5", "24:10")])
        .trip("IC 10", [("hub", "14", "00:12"), ("b", "1", "00:40")], service_date="20261212")
        .trip("IC 11", [("hub", "14", "00:30"), ("b", "1", "01:00")], service_date="20261212")
        .build()
    )
    r = engine_for(net).search(query(net, "a", "b", "23:45"))
    assert net.time("24:10") == net.time("00:10", "20261212")
    it = r.aggressive[0]
    assert it.arrival == net.time("00:40", "20261212")
    assert trains(it) == ["9", "10"]
    fb = transfers(it)[0].fallback
    assert fb is not None and fb.arrival == net.time("01:00", "20261212")
    assert [b.arrival for b in r.baseline] == [net.time("01:00", "20261212")]


# -- fallback_from ----------------------------------------------------------------------------


def test_finds_the_best_conservative_continuation_skipping_excluded_trips() -> None:
    ic2 = NET.snapshot.trips[NET.trip_idx("IC 2")].id
    it = ENGINE.fallback_from(
        "stoparea:hub", "hub-5", NET.time("08:03"), "stoparea:b", [ic2, "unknown@1"]
    )
    assert it is not None and (it.kind, it.arrival) == ("baseline", NET.time("08:55"))
    assert trains(it) == ["3"]
    again = ENGINE.fallback_from("stoparea:hub", "hub-5", NET.time("08:03"), "stoparea:b", [])
    assert again is not None and again.arrival == NET.time("08:55")
    # Modes in any order, or named twice, mean the same choice (decision D34).
    t = NET.time("08:03")
    sorted_ = ENGINE.fallback_from("stoparea:hub", "hub-5", t, "stoparea:b", [], modes=("rail",))
    messy = ENGINE.fallback_from(
        "stoparea:hub", "hub-5", t, "stoparea:b", [], modes=("rail", "metro", "rail")
    )
    assert sorted_ is not None and messy is not None
    assert (messy.arrival, trains(messy)) == (sorted_.arrival, trains(sorted_))


def test_fallback_from_returns_none_when_nothing_or_wrong_input() -> None:
    t = NET.time("09:00")
    assert ENGINE.fallback_from("stoparea:hub", "hub-5", t, "stoparea:b", []) is None
    assert ENGINE.fallback_from("stoparea:zz", "hub-5", t, "stoparea:b", []) is None
    assert ENGINE.fallback_from("stoparea:hub", "zz", t, "stoparea:b", []) is None
    assert ENGINE.fallback_from("stoparea:hub", "a-1", t, "stoparea:b", []) is None
    assert ENGINE.fallback_from("stoparea:hub", "hub-5", t, "stoparea:zz", []) is None


def test_the_official_only_driver_says_when_your_model_has_no_path() -> None:
    """Decision D27: each wording of the official-only driver has its own code."""

    def official(rule_type: int, seconds: float) -> TransferEstimate:
        why = describe_rule(ChangeRule(0, 1, 0, 1, rule_type, None), seconds)  # type: ignore[arg-type]
        return TransferEstimate(
            seconds, 30, TransferBreakdown(0, 0, 0, 0, 0, 0, seconds, 0), path(), "osm", (why,), ()
        )

    designated = _official_only(official(0, 0), None, 120)
    assert (designated.kind, designated.code, designated.params) == (
        "official-only",
        "official-only.designated-no-path",
        {},
    )
    assert (
        designated.detail
        == "allowed by an NS-designated connection; your model has no walking path"
    )
    change = _official_only(official(2, 179.6), None, 185)
    assert (change.code, change.params) == ("official-only.change-time-no-path", {"officialS": 180})
    assert change.detail == "meets NS's change time (180 s); your model has no walking path"
