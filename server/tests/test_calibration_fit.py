"""The calibration fit (sprinter_data.calibration) on synthetic outcomes from known α and β."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pytest

from sprinter_contracts.outcome import OutcomeRecord
from sprinter_data.calibration import (
    ALPHA_MAX,
    ALPHA_MIN,
    BETA_MAX_S,
    BETA_MIN_S,
    CalibrationFit,
    Excluded,
    ModelParts,
    fit_calibration,
    normal,
    observe,
    pair_history,
)
from sprinter_data.calibration.observe import (
    JUST_MARGIN_S,
    ROOM_MARGIN_S,
    SIGMA_REFERENCE_S,
    sigma_point,
)
from sprinter_engine.time_ams import time_bucket

T0 = 1_797_238_800  # Monday 14 December 2026 10:00 Amsterdam (weekday off-peak)
YEAR = 365 * 86400
ALIGHT = 8.0
GATES = 0.0
RESERVE = 3.0


@dataclass
class FakeModel:
    """The transfer model as a table: movement per (from, to) platform pair."""

    movement: dict[tuple[str, str], float] = field(default_factory=dict)
    codes: dict[str, str] = field(default_factory=dict)
    fixed: float = ALIGHT + GATES
    calls: int = 0

    def parts(self, **kw: Any) -> ModelParts | None:
        self.calls += 1
        m = self.movement.get((kw["from_platform_id"], kw["to_platform_id"]))
        return None if m is None else ModelParts(movement_s=m, fixed_s=self.fixed)

    def platform_id(self, complex_id: str, code: str) -> str | None:
        return self.codes.get(code.lower())


def make(
    rid: str,
    *,
    to: str = "p2",
    frm: str = "p1",
    movement: float = 60.0,
    available: float = 120.0,
    outcome: str = "just",
    spare: int | None = None,
    at: int = T0,
    arrival: int | None = None,
    profile: str = "running",
    live: dict[str, Any] | None = None,
    calibration: float = 0.0,
    official: bool = False,
) -> OutcomeRecord:
    if official:
        breakdown = {"reserve": 180.0}
        needed = 180.0
    else:
        breakdown = {
            "alight": ALIGHT,
            "on_platform": movement * 0.25,
            "horizontal": movement * 0.5,
            "vertical": movement * 0.25,
            "gates": GATES,
            "door_lead": 0.0,
            "reserve": RESERVE,
            "calibration": calibration,
        }
        needed = ALIGHT + movement + GATES + RESERVE + calibration
    return OutcomeRecord.model_validate(
        {
            "id": rid,
            "at": at,
            "transfer": {
                "complex_id": "stoparea:1",
                "from_platform_id": frm,
                "to_platform_id": to,
                "inbound_trip_id": "in@20261214",
                "onward_trip_id": "out@20261214",
                "service_date": "20261214",
                "inbound_arrival": arrival,
            },
            "profile_id": profile,
            "predicted": {
                "needed_s": max(0.0, needed),
                "available_s": available,
                "breakdown": breakdown,
            },
            "outcome": outcome,
            "spare_s": spare,
            "live": live,
        }
    )


def live_of(
    available: float | None, *, age: int | None = 5, code: str | None = None
) -> dict[str, Any]:
    return {
        "platform_code": code,
        "platform_changed": code is not None,
        "available_s": available,
        "needed_s": None,
        "age_s": age,
    }


def timed(
    rid: str, movement: float, needed_walk: float, *, slack: float = 20, **kw: Any
) -> OutcomeRecord:
    """An outcome logged in live mode with seconds noted: the walk took ``needed_walk``."""
    available = ALIGHT + GATES + needed_walk + slack
    spare = round(slack)
    outcome = "missed" if spare < 0 else "just" if spare <= JUST_MARGIN_S else "room"
    return make(
        rid,
        movement=movement,
        available=available,
        outcome=outcome,
        spare=abs(spare),
        live=live_of(available),
        **kw,
    )


def fit(records: list[OutcomeRecord], model: FakeModel | None = None, **kw: Any) -> CalibrationFit:
    return fit_calibration(records, T0, model or FakeModel(), **kw)


def key(frm: str = "p1", to: str = "p2", at: int = T0) -> str:
    return f"stoparea:1|{frm}|{to}|{time_bucket(at)}"


def background(n_pairs: int = 20, per_pair: int = 50) -> list[OutcomeRecord]:
    """Many exact outcomes on other pairs that show the model as it is (α = 1, β = 0)."""
    out = []
    for j in range(n_pairs):
        m = 30 + 6 * j
        out += [timed(f"bg{j}-{i}", m, m, frm=f"b{j}", to=f"c{j}") for i in range(per_pair)]
    return out


# ---- the normal distribution helpers ----------------------------------------------------------


def test_normal_helpers_match_closed_forms() -> None:
    z = np.array([-40.0, -8.0, -1.0, 0.0, 1.0, 8.0])
    exact = np.array(
        [math.log(0.5 * math.erfc(-v / math.sqrt(2))) if v > -30 else -np.inf for v in z]
    )
    got = normal.log_cdf(z)
    assert np.all(np.isfinite(got))
    assert np.allclose(got[1:], exact[1:], rtol=1e-6, atol=1e-7)
    # Far in the left tail, E[Z | Z ≤ z] ≈ z.
    assert normal.mean_below(np.array([-40.0]))[0] == pytest.approx(-40, abs=0.05)
    assert normal.mean_below(np.array([0.0]))[0] == pytest.approx(-math.sqrt(2 / math.pi), rel=1e-6)
    assert normal.mean_above(np.array([0.0]))[0] == pytest.approx(math.sqrt(2 / math.pi), rel=1e-6)
    # Intervals: symmetric → 0; in a tail → inside the interval; narrow → its middle.
    between = normal.mean_between(
        np.array([-1.0, -9.0, 8.0, 0.3, -3.0]), np.array([1.0, -8.5, 9.0, 0.3 + 1e-12, 2.0])
    )
    assert between[0] == pytest.approx(0, abs=1e-9)
    assert -9 < between[1] < -8.5
    assert 8 < between[2] < 9
    assert between[3] == pytest.approx(0.3)
    lo, hi = -3.0, 2.0
    xs = np.linspace(lo, hi, 200001)
    dens = np.exp(-(xs**2) / 2)
    assert between[4] == pytest.approx(float(np.sum(xs * dens) / np.sum(dens)), abs=1e-4)


# ---- observations -------------------------------------------------------------------------------


def test_observation_bounds_follow_the_outcome() -> None:
    model = FakeModel()
    budget = 120 - ALIGHT - GATES
    room = observe(make("r", outcome="room", live=live_of(120)), T0, model)
    just = observe(make("j", outcome="just", live=live_of(120)), T0, model)
    missed = observe(make("m", outcome="missed", live=live_of(120)), T0, model)
    spare = observe(make("s", outcome="room", spare=25, live=live_of(120)), T0, model)
    missed_by = observe(make("b", outcome="missed", spare=-12, live=live_of(120)), T0, model)
    assert not isinstance(room, Excluded) and room.kind == "below"
    assert room.upper_s == budget - ROOM_MARGIN_S
    assert not isinstance(just, Excluded) and just.kind == "between"
    assert (just.lower_s, just.upper_s) == (budget - JUST_MARGIN_S, budget)
    assert not isinstance(missed, Excluded) and missed.kind == "above"
    assert missed.lower_s == budget and missed.informative == 1
    assert not isinstance(spare, Excluded) and spare.kind == "point"
    assert spare.observed_movement_s == budget - 25
    assert spare.sigma_s == pytest.approx(SIGMA_REFERENCE_S)
    assert not isinstance(missed_by, Excluded) and missed_by.observed_movement_s == budget + 12


def test_the_breakdown_gives_movement_and_fixed_part_without_the_calibration_term() -> None:
    model = FakeModel()
    plain = observe(make("a", movement=72, live=live_of(120)), T0, model)
    corrected = observe(make("a", movement=72, calibration=-14, live=live_of(120)), T0, model)
    assert plain == corrected
    assert not isinstance(plain, Excluded)
    assert plain.movement_s == pytest.approx(72)
    assert plain.fixed_s == ALIGHT + GATES  # reserve and door lead are margins, not observed
    assert model.calls == 0  # a personal breakdown needs no model


def test_without_live_data_the_planned_time_is_used_and_noisier() -> None:
    model = FakeModel()
    seen = observe(make("a", outcome="room", spare=20, available=150), T0, model)
    stale = observe(make("b", outcome="room", spare=20, live=live_of(140, age=300)), T0, model)
    assert not isinstance(seen, Excluded) and not seen.live
    assert seen.available_s == 150 and seen.sigma_s == pytest.approx(sigma_point(False))
    assert not isinstance(stale, Excluded) and not stale.live and stale.available_s == 140
    # A miss without fresh live data only bounds W, and only half the time.
    miss = observe(make("c", outcome="missed", spare=-30, available=150), T0, model)
    assert not isinstance(miss, Excluded)
    assert miss.kind == "above" and miss.informative == 0.5


def test_official_time_predictions_take_the_model() -> None:
    model = FakeModel(movement={("p1", "p2"): 95.0})
    seen = observe(make("a", official=True, live=live_of(200)), T0, model)
    assert not isinstance(seen, Excluded)
    assert seen.movement_s == 95 and seen.fixed_s == ALIGHT + GATES
    gone = observe(make("b", official=True, to="p9", live=live_of(200)), T0, model)
    assert gone == Excluded("b", "no-model")


def test_a_platform_changed_live_is_attributed_to_the_platform_walked_to() -> None:
    model = FakeModel(movement={("p1", "p7"): 140.0}, codes={"7": "p7"})
    rec = make("a", movement=60, outcome="room", spare=10, live=live_of(200, code="7"))
    seen = observe(rec, T0, model)
    assert not isinstance(seen, Excluded)
    assert seen.platform_changed and seen.to_platform_id == "p7"
    assert seen.movement_s == 140  # the model's movement for the pair actually walked
    assert seen.fixed_s == ALIGHT + GATES  # your own getting-off time from the breakdown
    assert seen.pair_key == key("p1", "p7")
    unknown = observe(make("b", live=live_of(200, code="99")), T0, model)
    assert unknown == Excluded("b", "platform-unknown")
    result = fit([rec, make("b", live=live_of(200, code="99"))], model)
    assert key("p1", "p7") in result.pairs and key() not in result.pairs
    assert result.excluded == {"platform-unknown": 1}


def test_the_time_bucket_is_taken_when_the_walk_starts() -> None:
    peak = T0 - 2 * 3600 + 15 * 60  # 08:15
    seen = observe(make("a", at=T0, arrival=peak, live=live_of(120)), T0, FakeModel())
    assert not isinstance(seen, Excluded)
    assert seen.bucket == "weekday-peak" and seen.walk_start == peak
    logged_only = observe(make("b", at=T0), T0, FakeModel())
    assert not isinstance(logged_only, Excluded) and logged_only.bucket == "weekday-offpeak"


# ---- the fit ------------------------------------------------------------------------------------


def test_no_outcomes_no_calibration() -> None:
    result = fit([])
    assert result.state is None and result.used == 0
    assert result.overall.factor == 1


def test_shrinkage_reaches_half_way_after_ten_outcomes() -> None:
    """Decision M13: a pair's correction is worth n / (n + 10) of what its outcomes show."""
    bg = background()
    for n, expected in ((1, 1 / 11), (10, 0.5), (30, 0.75), (90, 0.9)):
        target = [timed(f"t{i}", 60, 60 + 30) for i in range(n)]
        result = fit(bg + target)
        beta = result.pairs[key()].correction_s
        # α absorbs a little of it (it is also learned from these outcomes).
        assert beta == pytest.approx(30 * expected, abs=1.5), n
        assert result.pairs[key()].effective == pytest.approx(n)


def test_the_fit_recovers_alpha_and_beta_as_outcomes_grow() -> None:
    """α is told apart from the β's by how the deviation scales with the walk's length across
    pairs, so recovery needs more pairs as well as more outcomes per pair. Errors are averaged
    over three seeds."""
    true_alpha = 0.85
    stages = ((4, 3), (8, 12), (16, 48), (32, 192))
    alpha_errors = [0.0] * len(stages)
    beta_errors = [0.0] * len(stages)
    for seed in (1, 2, 7):
        rng = random.Random(seed)  # noqa: S311 - test data
        for s, (pairs_n, per_pair) in enumerate(stages):
            # Pairs come in twos with the same walk and opposite corrections, so the
            # corrections neither average to anything nor grow with the walk.
            pairs = [
                (
                    f"f{j}",
                    f"t{j}",
                    40 + 10 * (j // 2 % 12),
                    (15, -15, 10, -10, 20, -20, 0, 0)[j % 8],
                )
                for j in range(pairs_n)
            ]
            records = []
            for frm, to, m, beta in pairs:
                for i in range(per_pair):
                    walk = true_alpha * m + beta + rng.gauss(0, 10)
                    slack = rng.uniform(-15, 40)
                    records.append(timed(f"{frm}-{i}", m, walk, slack=slack, frm=frm, to=to))
            result = fit(records)
            alpha_errors[s] += abs(result.profiles["running"].factor - true_alpha) / 3
            beta_errors[s] += (
                max(abs(result.pairs[key(f, t)].correction_s - b) for f, t, _, b in pairs) / 3
            )
    assert alpha_errors == sorted(alpha_errors, reverse=True)
    assert beta_errors == sorted(beta_errors, reverse=True)
    assert alpha_errors[-1] < 0.005 and beta_errors[-1] < 3.5


def test_one_profile_moves_the_shared_factor_half_as_far() -> None:
    records = background(n_pairs=10, per_pair=40)
    fast = [
        timed(
            f"x{i}",
            30 + 6 * (i % 10),
            0.8 * (30 + 6 * (i % 10)),
            frm=f"b{i % 10}",
            to=f"c{i % 10}",
            profile="sprint",
        )
        for i in range(400)
    ]
    result = fit(fast)
    sprint = result.profiles["sprint"].factor
    assert sprint < 0.9
    assert result.overall.factor == pytest.approx(1 + (sprint - 1) / 2, abs=0.01)
    # Profiles without outcomes of their own get the shared factor.
    assert result.profiles["relaxed"].factor == result.overall.factor
    assert result.profiles["relaxed"].outcomes == 0
    assert result.state is not None
    assert result.state.personal["relaxed"].alpha == result.overall.factor
    del records


def test_caps_hold() -> None:
    slow = [timed(f"s{i}", 60, 60 * 3, frm="b", to=f"c{i % 30}") for i in range(600)]
    fast = [timed(f"f{i}", 120, 120 * 0.2, frm="b", to=f"c{i % 30}") for i in range(600)]
    assert fit(slow).profiles["running"].factor == pytest.approx(ALPHA_MAX)
    assert fit(slow).overall.factor <= ALPHA_MAX
    assert fit(fast).profiles["running"].factor == pytest.approx(ALPHA_MIN)
    bg = background()
    far = fit(bg + [timed(f"t{i}", 60, 60 + 900, slack=0) for i in range(200)])
    near = fit(bg + [timed(f"t{i}", 60, 0, slack=0) for i in range(200)])
    assert far.pairs[key()].correction_s == pytest.approx(BETA_MAX_S)
    assert near.pairs[key()].correction_s == pytest.approx(BETA_MIN_S)


def test_older_outcomes_fade() -> None:
    """Decision M15: half weight after one year."""
    bg = background()
    fresh = fit(bg + [timed(f"t{i}", 60, 90, at=T0) for i in range(10)])
    old = fit(bg + [timed(f"t{i}", 60, 90, at=T0 - YEAR) for i in range(10)])
    assert old.pairs[key(at=T0 - YEAR)].effective == pytest.approx(5)
    assert fresh.pairs[key()].effective == pytest.approx(10)
    assert old.pairs[key(at=T0 - YEAR)].correction_s == pytest.approx(30 * 5 / 15, abs=1.5)
    # Ten old slow outcomes against ten new quick ones: the new ones win.
    two_years = 104 * 7 * 86400  # whole weeks: the same weekday and time bucket
    mixed = fit(
        bg
        + [timed(f"o{i}", 60, 100, at=T0 - two_years) for i in range(10)]
        + [timed(f"n{i}", 60, 60, at=T0) for i in range(10)]
    )
    assert mixed.pairs[key()].correction_s < 10
    old_weight = 0.5 ** (two_years / YEAR)
    assert mixed.state is not None
    assert mixed.state.pairs[key()].n == pytest.approx(10 + 10 * old_weight)


def test_censoring_points_the_right_way() -> None:
    bg = background()
    # The model says 60 s of walking, with 30 s to spare: misses push the correction up, ...
    misses = fit(
        bg
        + [
            make(
                f"m{i}",
                movement=60,
                available=ALIGHT + 90,
                outcome="missed",
                live=live_of(ALIGHT + 90),
            )
            for i in range(10)
        ]
    )
    assert misses.pairs[key()].correction_s > 10
    # ... "room" where the model expected none pushes it down, ...
    rooms = fit(
        bg
        + [
            make(
                f"r{i}",
                movement=60,
                available=ALIGHT + 55,
                outcome="room",
                live=live_of(ALIGHT + 55),
            )
            for i in range(10)
        ]
    )
    assert rooms.pairs[key()].correction_s < -5
    # ... "just" at the model's own time leaves it near 0.
    justs = fit(
        bg
        + [
            make(
                f"j{i}",
                movement=60,
                available=ALIGHT + 65,
                outcome="just",
                live=live_of(ALIGHT + 65),
            )
            for i in range(10)
        ]
    )
    assert abs(justs.pairs[key()].correction_s) < 3
    # Room with plenty to spare says little.
    easy = fit(
        bg
        + [
            make(
                f"e{i}",
                movement=60,
                available=ALIGHT + 300,
                outcome="room",
                live=live_of(ALIGHT + 300),
            )
            for i in range(10)
        ]
    )
    assert abs(easy.pairs[key()].correction_s) < 1


def test_a_miss_without_live_data_is_weak_evidence() -> None:
    bg = background()

    def misses(live: bool) -> float:
        records = [
            make(
                f"m{i}",
                movement=60,
                available=ALIGHT + 60,
                outcome="missed",
                live=live_of(ALIGHT + 60) if live else None,
            )
            for i in range(10)
        ]
        return fit(bg + records).pairs[key()].correction_s

    with_live, without = misses(True), misses(False)
    assert with_live > 2 * without > 0

    # Ten misses where the model left four minutes to spare: with live data they push the
    # correction to its cap; without, they could all be late inbound trains.
    def unexpected(live: bool) -> float:
        records = [
            make(
                f"u{i}",
                movement=60,
                available=ALIGHT + 300,
                outcome="missed",
                spare=-20,
                live=live_of(ALIGHT + 300) if live else None,
            )
            for i in range(10)
        ]
        return fit(bg + records).pairs[key()].correction_s

    assert unexpected(True) > 100  # half-way to +252 s after ten (decision M13)
    assert unexpected(False) < 1


def test_reset_learns_only_from_later_outcomes() -> None:
    bg = background()
    before = [timed(f"o{i}", 60, 120, at=T0 - 3600) for i in range(20)]
    after = [timed(f"n{i}", 60, 60, at=T0) for i in range(5)]
    result = fit(bg + before + after, learn_from=T0 - 60)
    # The background was logged at T0 too, so only the 20 earlier ones are left out.
    assert result.excluded == {"before-reset": 20}
    assert result.pairs[key()].outcomes == 5
    assert len(result.observations) == len(bg) + 25


def test_the_fit_is_deterministic() -> None:
    rng = random.Random(3)  # noqa: S311 - test data
    records = [
        timed(
            f"r{i}",
            30 + 5 * (i % 9),
            25 + 5 * (i % 9) + rng.uniform(-10, 20),
            frm=f"f{i % 9}",
            to="t",
            profile=("running", "brisk")[i % 2],
        )
        for i in range(300)
    ] + [
        make(f"m{i}", outcome=("room", "just", "missed")[i % 3], available=60 + i)
        for i in range(60)
    ]
    first = fit(records)
    shuffled = records[:]
    random.Random(11).shuffle(shuffled)  # noqa: S311 - test data
    second = fit(shuffled)
    assert first.state is not None and second.state is not None
    assert first.state.pairs == second.state.pairs
    assert first.state.personal == second.state.personal
    assert first.pairs == second.pairs and first.profiles == second.profiles
    assert first.iterations == second.iterations


def test_pair_history_counts_every_outcome_and_compares_with_the_model() -> None:
    model = FakeModel(movement={("p1", "p7"): 100.0}, codes={"7": "p7"})
    records = [
        timed("a", 60, 50),  # 10 s faster than the model
        timed("b", 60, 54),
        timed("c", 60, 80),
        make("d", outcome="missed"),
        make("e", outcome="room", live=live_of(300, code="7"), spare=40),
        make("f", outcome="room", live=live_of(300, code="99")),
    ]
    result = fit(records, model, learn_from=T0 + 1)  # learning reset: history still counts all
    history = {
        (h.from_platform_id, h.to_platform_id): h
        for h in pair_history(records, result.observations)
    }
    main = history[("p1", "p2")]
    assert main.outcomes == 5  # a, b, c, d and f (f's new platform is unknown)
    assert main.timed == 3
    assert main.median_vs_model_s == pytest.approx(-6)
    changed = history[("p1", "p7")]
    assert changed.outcomes == 1 and changed.timed == 1
    assert changed.median_vs_model_s == pytest.approx(300 - ALIGHT - 40 - 100)
