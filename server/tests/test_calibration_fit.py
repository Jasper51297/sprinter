"""The calibration fit (sprinter_data.calibration) on synthetic outcomes from known α and β."""

from __future__ import annotations

import json
import math
import random
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from sprinter_api.calibration import DEFAULT_SETTINGS, acceptable, calibration_view, learn
from sprinter_contracts.outcome import OutcomeRecord
from sprinter_data.calibration import (
    ALPHA_MAX,
    ALPHA_MIN,
    BETA_MAX_S,
    BETA_MIN_S,
    CalibrationFit,
    Excluded,
    fit_calibration,
    normal,
    observe,
    pair_history,
)
from sprinter_data.calibration import fit as fit_module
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
    """The timetable as the fit sees it: which platform a live platform code means."""

    codes: dict[str, str] = field(default_factory=dict)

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
    personal: tuple[float, float] | None = None,
) -> OutcomeRecord:
    """An outcome as the app logs it. ``official``: the prediction shown was the official change
    time; ``personal``: (movement, fixed) of your own estimate, recorded with it."""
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
    predicted: dict[str, Any] = {
        "needed_s": max(0.0, needed),
        "available_s": available,
        "breakdown": breakdown,
    }
    if personal is not None:
        predicted["personal"] = {"movement_s": personal[0], "fixed_s": personal[1]}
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
            "predicted": predicted,
            "outcome": outcome,
            "spare_s": spare,
            "live": live,
        }
    )


def live_of(
    available: float | None,
    *,
    age: int | None = 5,
    code: str | None = None,
    movement: float | None = None,
) -> dict[str, Any]:
    return {
        "platform_code": code,
        "platform_changed": code is not None,
        "available_s": available,
        "needed_s": None,
        "movement_s": movement,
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
    # log P(a ≤ Z ≤ b): in the tails (where the mass underflows), around the centre, mirrored.
    a = np.array([-40.0, -1.0, 39.0, -3.0])
    b = np.array([-39.0, 1.0, 40.0, 2.0])
    mass = normal.log_mass_between(a, b)
    assert np.all(np.isfinite(mass))
    assert mass[1] == pytest.approx(math.log(math.erf(1 / math.sqrt(2))), rel=1e-6)
    assert mass[0] == pytest.approx(mass[2], rel=1e-9)
    assert mass[3] == pytest.approx(
        math.log(0.5 * (math.erf(2 / math.sqrt(2)) + math.erf(3 / math.sqrt(2)))), rel=1e-6
    )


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
    assert missed.lower_s == budget
    # Every outcome may be an outlier (5 %); only a miss without live data may be a late train.
    assert (missed.ordinary, missed.outlier, missed.explained) == (0.95, 0.05, 0)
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
    # The personal estimate recorded with the outcome comes first.
    own = observe(make("b", movement=72, personal=(55.0, 12.0), live=live_of(120)), T0, model)
    assert not isinstance(own, Excluded) and (own.movement_s, own.fixed_s) == (55, 12)


def test_without_live_data_the_planned_time_is_used_and_noisier() -> None:
    model = FakeModel()
    seen = observe(make("a", outcome="room", spare=20, available=150), T0, model)
    stale = observe(make("b", outcome="room", spare=20, live=live_of(140, age=300)), T0, model)
    assert not isinstance(seen, Excluded) and not seen.live
    assert seen.available_s == 150 and seen.sigma_s == pytest.approx(sigma_point(False))
    assert not isinstance(stale, Excluded) and not stale.live and stale.available_s == 140
    # A miss without fresh live data only bounds W, and half the time a late train explains it.
    miss = observe(make("c", outcome="missed", spare=-30, available=150), T0, model)
    assert not isinstance(miss, Excluded)
    assert miss.kind == "above" and miss.explained == 0.5
    assert miss.ordinary + miss.outlier == pytest.approx(0.5)


def test_official_time_predictions_need_your_profile_s_estimate() -> None:
    """The server never estimates with default profile values: the outcome carries yours."""
    model = FakeModel()
    seen = observe(make("a", official=True, personal=(95.0, 18.0), live=live_of(200)), T0, model)
    assert not isinstance(seen, Excluded)
    assert seen.movement_s == 95 and seen.fixed_s == 18
    gone = observe(make("b", official=True, live=live_of(200)), T0, model)
    assert gone == Excluded("b", "no-profile-estimate")


def test_an_edited_profile_does_not_bias_the_speed_factor() -> None:
    """You set Running to 4.5 m/s and walk at 4.5 m/s. Half the outcomes showed the official time;
    every outcome carries your own estimate, so the fit sees you exactly as fast as your profile.
    (Estimating the official ones with the default 3.2 m/s would make α about 0.78.)"""
    rng = random.Random(5)  # noqa: S311 - test data
    records = []
    for j in range(30):
        metres = 150 + 15 * j
        own = metres / 4.5  # your profile's estimate: your true pace
        for i in range(20):
            walk = own + rng.gauss(0, 8)
            slack = rng.uniform(12, 60)
            available = ALIGHT + GATES + walk + slack
            records.append(
                make(
                    f"r{j}-{i}",
                    frm=f"f{j}",
                    to=f"t{j}",
                    movement=own,
                    available=available,
                    outcome="room",
                    spare=round(slack),
                    live=live_of(available),
                    official=i % 2 == 0,
                    personal=(own, ALIGHT + GATES),
                )
            )
    assert fit(records).profiles["running"].factor == pytest.approx(1, abs=0.02)
    # Without your estimate, official-time outcomes are left out rather than guessed.
    stripped = [
        r.model_copy(update={"predicted": r.predicted.model_copy(update={"personal": None})})
        for r in records
    ]
    result = fit(stripped)
    assert result.excluded == {"no-profile-estimate": 300}
    assert result.profiles["running"].factor == pytest.approx(1, abs=0.02)


def test_a_platform_changed_live_is_attributed_to_the_platform_walked_to() -> None:
    model = FakeModel(codes={"7": "p7", "2": "p2"})
    rec = make(
        "a", movement=60, outcome="room", spare=10, live=live_of(200, code="7", movement=140)
    )
    seen = observe(rec, T0, model)
    assert not isinstance(seen, Excluded)
    assert seen.platform_changed and seen.to_platform_id == "p7"
    assert seen.movement_s == 140  # the re-estimate's movement to the platform walked to
    assert seen.fixed_s == ALIGHT + GATES  # your own getting-off time from the breakdown
    assert seen.pair_key == key("p1", "p7")
    same = observe(make("s", live=live_of(200, code="2")), T0, model)
    assert not isinstance(same, Excluded) and not same.platform_changed
    no_estimate = observe(make("n", live=live_of(200, code="7")), T0, model)
    assert no_estimate == Excluded("n", "no-estimate-for-new-platform")
    unknown = observe(make("b", live=live_of(200, code="99", movement=80)), T0, model)
    assert unknown == Excluded("b", "platform-unknown")
    result = fit([rec, make("b", live=live_of(200, code="99", movement=80))], model)
    assert key("p1", "p7") in result.pairs and key() not in result.pairs
    assert result.excluded == {"platform-unknown": 1}


def test_the_time_bucket_is_taken_when_the_walk_starts() -> None:
    peak = T0 - 2 * 3600 + 15 * 60  # 08:15
    seen = observe(make("a", at=T0, arrival=peak, live=live_of(120)), T0, FakeModel())
    assert not isinstance(seen, Excluded)
    assert seen.bucket == "weekday-peak" and seen.walk_start == peak
    logged_only = observe(make("b", at=T0), T0, FakeModel())
    assert not isinstance(logged_only, Excluded) and logged_only.bucket == "weekday-offpeak"


@pytest.mark.parametrize(
    ("what", "record"),
    [
        # 300 s to spare on 120 s: a walk of -188 s.
        ("room with more to spare than available", make("a", outcome="room", spare=300)),
        ("room on a negative budget", make("b", outcome="room", available=5, live=live_of(5))),
        ("just on a negative budget", make("c", outcome="just", available=5, live=live_of(5))),
        # A walk of over 10 minutes inside a station is not a walk.
        (
            "a miss with more than ten minutes",
            make("d", outcome="missed", available=900, live=live_of(900)),
        ),
        (
            "seconds noted that imply a walk over ten minutes",
            make("e", outcome="missed", spare=-50, available=700, live=live_of(700)),
        ),
    ],
)
def test_impossible_outcomes_are_left_out(what: str, record: OutcomeRecord) -> None:
    assert observe(record, T0, FakeModel()) == Excluded(record.id, "implausible"), what


# ---- the fit ------------------------------------------------------------------------------------


def test_no_outcomes_no_calibration() -> None:
    result = fit([])
    assert result.state is None and result.used == 0
    assert result.overall.factor == 1


def test_one_pair_alone_follows_m13_exactly() -> None:
    """Decision M13 as you experience it: outcomes on one pair only, nothing else logged. The
    total correction there, (α − 1) × M + β, is n / (n + 10) of what precise outcomes show."""
    for n in (1, 3, 10, 30):
        result = fit([timed(f"t{i}", 60, 60 + 30) for i in range(n)])
        alpha = result.profiles["running"].factor
        total = (alpha - 1) * 60 + result.pairs[key()].correction_s
        assert alpha == 1  # one pair says nothing about your pace in general
        assert total == pytest.approx(30 * n / (n + 10), abs=0.4), n
    # Without live data the same seconds are noisier: half only after about 38.
    for n, share in ((10, 0.2), (38, 0.5)):
        records = [
            make(f"t{i}", movement=60, available=ALIGHT + 110, outcome="room", spare=20)
            for i in range(n)
        ]
        result = fit(records)
        total = (result.profiles["running"].factor - 1) * 60 + result.pairs[key()].correction_s
        assert total == pytest.approx(30 * share, abs=1.0), n


def test_with_other_pairs_pinning_the_speed_factor_a_pair_still_follows_m13() -> None:
    bg = background()
    for n, expected in ((1, 1 / 11), (10, 0.5), (30, 0.75), (90, 0.9)):
        result = fit(bg + [timed(f"t{i}", 60, 60 + 30) for i in range(n)])
        assert result.pairs[key()].correction_s == pytest.approx(30 * expected, abs=1.5), n
        assert result.pairs[key()].effective == pytest.approx(n)


def test_the_speed_factor_moves_sooner_when_outcomes_span_pairs() -> None:
    """One outcome on each of 20 pairs, all 20 % slower: the speed factor, learned from all of
    them, moves most of the way, where one pair's correction would move 1/11."""
    factors = []
    for pairs in (5, 20):
        step = 100 / (pairs - 1)  # walks from 40 to 140 s
        records = [
            timed(f"m{j}", 40 + step * j, 1.2 * (40 + step * j), frm=f"f{j}", to=f"t{j}")
            for j in range(pairs)
        ]
        factors.append(fit(records).profiles["running"].factor)
    assert 1.05 < factors[0] < factors[1] < 1.2
    assert factors[1] > 1 + 0.2 * 0.7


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
    # The speed factor learns from pairs, and a pair with a large offset of its own counts less
    # there (``_fit``'s pair weights), so it is within 0.015 at 32 pairs.
    assert alpha_errors[-1] < 0.015 and beta_errors[-1] < 3.5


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


def test_caps_hold(monkeypatch: pytest.MonkeyPatch) -> None:
    # Pairs with walks from 40 to 156 s, all proportionally slower or faster.
    slow = [
        timed(f"s{i}", 40 + 4 * (i % 30), (40 + 4 * (i % 30)) * 1.8, frm="b", to=f"c{i % 30}")
        for i in range(600)
    ]
    fast = [
        timed(f"f{i}", 40 + 4 * (i % 30), (40 + 4 * (i % 30)) * 0.5, frm="b", to=f"c{i % 30}")
        for i in range(600)
    ]
    assert fit(slow).profiles["running"].factor == pytest.approx(ALPHA_MAX)
    assert fit(slow).overall.factor <= ALPHA_MAX
    assert fit(fast).profiles["running"].factor == pytest.approx(ALPHA_MIN)
    bg = background()
    near = fit(bg + [timed(f"t{i}", 60, 15, slack=0) for i in range(300)])
    assert near.pairs[key()].correction_s == pytest.approx(BETA_MIN_S)
    # The +180 s guard: evidence that far counts as outliers, so it is checked with a lower bound.
    monkeypatch.setattr(fit_module, "BETA_MAX_S", 20.0)
    capped = fit(bg + [timed(f"t{i}", 60, 60 + 40, slack=0) for i in range(300)])
    assert capped.pairs[key()].correction_s == pytest.approx(20)
    assert BETA_MAX_S == 180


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
    assert mixed.state.pairs[key()].n == pytest.approx(10 + 10 * old_weight, abs=0.005)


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

    # Ten misses where the model left four minutes to spare: with live data they agree with each
    # other, so they are ordinary and move the pair as far as their bound says; without live data
    # they could all be late inbound trains and move nothing.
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

    assert unexpected(True) > 100
    assert unexpected(False) < 1


def test_the_more_time_the_model_left_the_further_misses_move_it() -> None:
    """Ten live misses on one pair where the model left S seconds: the correction grows with S
    (a model that is further off is corrected more), up to the cap."""
    betas = []
    for to_spare in (0, 30, 60, 120, 240):
        available = ALIGHT + 60 + to_spare
        records = [
            make(f"m{i}", movement=60, available=available, outcome="missed",
                 live=live_of(available))
            for i in range(10)
        ]  # fmt: skip
        betas.append(fit(records).pairs[key()].correction_s)
    assert betas == sorted(betas), betas
    assert betas[-1] > 100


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
    model = FakeModel(codes={"7": "p7"})
    records = [
        timed("a", 60, 50),  # 10 s faster than the model
        timed("b", 60, 54),
        timed("c", 60, 80),
        make("d", outcome="missed"),
        make("e", outcome="room", live=live_of(300, code="7", movement=100), spare=40),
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


# ---- robustness ---------------------------------------------------------------------------------


def test_one_outlier_cannot_drag_the_fit() -> None:
    """Twenty ordinary outcomes on five pairs, plus one that is far off. Its pull is that of
    the wide noise (1/25 of an ordinary outcome), so the speed factor barely moves."""
    history = [
        timed(f"t{i}", 40 + 10 * (i % 5), 40 + 10 * (i % 5), frm=f"f{i % 5}", to="x")
        for i in range(20)
    ]
    outliers = [
        # A miss with four minutes to spare on a 60 s walk (live data).
        make("m", movement=60, available=300, outcome="missed", live=live_of(300)),
        # Room where the walk alone takes longer than the time available.
        make("r", movement=60, available=40, outcome="room", live=live_of(40)),
        # Seconds noted that imply a 9-minute walk.
        make("w", movement=60, available=ALIGHT + 560, outcome="room", spare=10, live=live_of(568)),
    ]
    for outlier in outliers:
        result = fit([*history, outlier])
        assert result.profiles["running"].factor == pytest.approx(1, abs=0.03), outlier.id
        assert abs(result.pairs[key()].correction_s) < 5, outlier.id


@pytest.mark.parametrize(("movement", "available"), [(150, 69), (120, 60), (100, 50)])
def test_one_fast_outcome_on_a_long_walk_hardly_moves_the_speed_factor(
    movement: float, available: float
) -> None:
    """Room with 11 s to spare where the model's walk alone is 100 s longer than the time
    available: judged against the model (it is alone on its pair), it is an outlier, so its long
    walk gives it no leverage on the speed factor."""
    history = [
        timed(f"t{i}", 40 + 10 * (i % 5), 40 + 10 * (i % 5), frm=f"f{i % 5}", to="x")
        for i in range(20)
    ]
    record = make(
        "r", movement=movement, available=available, outcome="room", spare=11,
        live=live_of(available),
    )  # fmt: skip
    result = fit([*history, record])
    assert result.profiles["running"].factor >= 0.98
    assert abs(result.pairs[key()].correction_s) < 3


def _censored_outcomes(
    rng: random.Random, pairs: int, per_pair: int, alpha: float
) -> tuple[list[OutcomeRecord], dict[str, float]]:
    """Room / just / missed without seconds, generated from the definitions of the outcomes
    (not from this module's helpers): the walk is alpha × M + β + N(0, 15 s); room is more than
    10 s to spare, just 0 to 10 s, missed less than nothing. Live data measured the time."""
    records: list[OutcomeRecord] = []
    truth: dict[str, float] = {}
    for j in range(pairs):
        movement = 40.0 + 10 * (j // 2 % 12)
        beta = (15.0, -15.0, 10.0, -10.0, 20.0, -20.0, 0.0, 0.0)[j % 8]
        truth[f"stoparea:9|a{j}|b{j}|{time_bucket(T0)}"] = beta
        for i in range(per_pair):
            walk = alpha * movement + beta + rng.gauss(0, 15)
            available = 9 + alpha * movement + beta + rng.uniform(-40, 50)
            to_spare = available - 9 - walk
            outcome = "missed" if to_spare < 0 else "just" if to_spare <= 10 else "room"
            records.append(
                OutcomeRecord.model_validate(
                    {
                        "id": f"c{j}-{i}",
                        "at": T0,
                        "transfer": {
                            "complex_id": "stoparea:9",
                            "from_platform_id": f"a{j}",
                            "to_platform_id": f"b{j}",
                            "inbound_trip_id": "x@20261214",
                            "onward_trip_id": "y@20261214",
                            "service_date": "20261214",
                        },
                        "profile_id": "brisk",
                        "predicted": {
                            "needed_s": 9 + movement,
                            "available_s": available,
                            "breakdown": {"alight": 9, "horizontal": movement},
                        },
                        "outcome": outcome,
                        "live": {
                            "platform_code": None,
                            "platform_changed": False,
                            "available_s": available,
                            "needed_s": None,
                        },
                    }
                )
            )
    return records, truth


def test_the_fit_recovers_alpha_and_beta_from_censored_outcomes() -> None:
    errors = []
    for pairs, per_pair in ((16, 15), (32, 200)):
        alpha_error = beta_error = 0.0
        for seed in (1, 2):
            rng = random.Random(seed)  # noqa: S311 - test data
            records, truth = _censored_outcomes(rng, pairs, per_pair, 0.85)
            result = fit(records)
            alpha_error += abs(result.profiles["brisk"].factor - 0.85) / 2
            beta_error += max(abs(result.pairs[k].correction_s - b) for k, b in truth.items()) / 2
        errors.append((alpha_error, beta_error))
    assert errors[1][0] < 0.02 and errors[1][1] < 6
    assert errors[1][1] < errors[0][1]


def test_an_unchanged_log_gives_the_same_state_an_hour_later() -> None:
    """Ageing changes the weights continuously; the state the engine gets is rounded, so it
    stays the same and the engine is not rebuilt for nothing."""
    records = [timed(f"t{i}", 50 + i, 60 + i, frm=f"f{i % 4}", to="x") for i in range(12)]
    now = fit_calibration(records, T0 + 86400, FakeModel()).state
    later = fit_calibration(records, T0 + 86400 + 3600, FakeModel()).state
    assert now is not None and later is not None
    assert (now.personal, now.pairs) == (later.personal, later.pairs)


@pytest.mark.filterwarnings("ignore:invalid value encountered:RuntimeWarning")
def test_a_result_that_is_not_finite_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        normal, "mean_below", lambda z: np.full_like(np.asarray(z, dtype=float), np.nan)
    )
    result = fit([make("r", outcome="room", available=200, live=live_of(200))])
    assert result.rejected and result.state is None
    assert result.overall.factor == 1


_seconds = st.floats(-86_400, 86_400, allow_nan=False, allow_infinity=False)
_positive = st.floats(0, 86_400, allow_nan=False, allow_infinity=False)
_record = st.fixed_dictionaries(
    {
        "outcome": st.sampled_from(["room", "just", "missed"]),
        "spare": st.one_of(st.none(), st.integers(-600, 600)),
        "available": st.one_of(_seconds, st.sampled_from([0.0, 1e-300, -1e-300, 86_400.0])),
        "needed": _positive,
        "terms": st.lists(_seconds, min_size=8, max_size=8),
        "official": st.booleans(),
        "personal": st.one_of(st.none(), st.tuples(_positive, _positive)),
        "live": st.one_of(
            st.none(),
            st.fixed_dictionaries(
                {
                    "available": st.one_of(st.none(), _seconds),
                    "age": st.one_of(st.none(), st.integers(0, 2**32 - 1)),
                    "code": st.sampled_from([None, "7", "99"]),
                    "movement": st.one_of(st.none(), _positive),
                }
            ),
        ),
        "pair": st.integers(0, 3),
        "profile": st.sampled_from(["relaxed", "brisk", "running", "sprint"]),
        "age_days": st.integers(0, 3650),
    }
)


def _adversarial(i: int, r: dict[str, Any]) -> OutcomeRecord:
    terms = dict(zip(("alight", "on_platform", "horizontal", "vertical", "gates", "door_lead",
                      "reserve", "calibration"), r["terms"], strict=True))  # fmt: skip
    if r["official"]:
        terms = {"reserve": r["needed"]}
    live = r["live"]
    return OutcomeRecord.model_validate(
        {
            "id": f"x{i}",
            "at": T0 - r["age_days"] * 86400,
            "transfer": {
                "complex_id": "stoparea:1",
                "from_platform_id": "p1",
                "to_platform_id": f"p{2 + r['pair']}",
                "inbound_trip_id": "in@20261214",
                "onward_trip_id": "out@20261214",
                "service_date": "20261214",
            },
            "profile_id": r["profile"],
            "predicted": {
                "needed_s": r["needed"],
                "available_s": r["available"],
                "breakdown": terms,
                "personal": None
                if r["personal"] is None
                else {"movement_s": r["personal"][0], "fixed_s": r["personal"][1]},
            },
            "outcome": r["outcome"],
            "spare_s": r["spare"],
            "live": None
            if live is None
            else {
                "platform_code": live["code"],
                "platform_changed": live["code"] is not None,
                "available_s": live["available"],
                "needed_s": None,
                "movement_s": live["movement"],
                "age_s": live["age"],
            },
        }
    )


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.lists(_record, min_size=1, max_size=25))
def test_any_outcomes_give_a_finite_state_within_the_caps(raw: list[dict[str, Any]]) -> None:
    """Whatever the contract lets through, the fit's state is finite and within its caps, and
    what the API shows of it can be written as JSON."""
    records = [_adversarial(i, r) for i, r in enumerate(raw)]
    result = fit(records, FakeModel(codes={"7": "p7"}))
    assert result.iterations <= (fit_module.MAX_ITERATIONS + 2 * fit_module.CLASSIFY_MAX_ITERATIONS)
    if result.state is not None:
        assert acceptable(result.state)
        for p in result.state.personal.values():
            assert ALPHA_MIN <= p.alpha <= ALPHA_MAX and math.isfinite(p.n)
        for e in result.state.pairs.values():
            assert BETA_MIN_S <= e.beta_s <= BETA_MAX_S and math.isfinite(e.n)
    for h in pair_history(records, result.observations):
        assert h.median_vs_model_s is None or math.isfinite(h.median_vs_model_s)
    learned = learn(records, DEFAULT_SETTINGS, T0, FakeModel(codes={"7": "p7"}))  # type: ignore[arg-type]
    view = calibration_view(
        learned,
        SimpleNamespace(complexes=(), platforms=()),
        DEFAULT_SETTINGS,
        False,  # type: ignore[arg-type]
    )
    json.dumps(view, allow_nan=False)


# ---- large errors and the speed factor's identifiability ------------------------------------


def _one_pair(
    gap: float, n: int, *, censored: bool = False, movement: float = 60.0, seed: int = 1
) -> list[OutcomeRecord]:
    """n live outcomes at one pair whose real walk is the model's plus ``gap`` (15 s spread),
    on transfers offered with the model leaving at least 10 s."""
    rng = random.Random(seed)  # noqa: S311 - test data
    records = []
    for i in range(n):
        walk = movement + gap + rng.gauss(0, 15)
        available = ALIGHT + GATES + rng.uniform(movement + 10, movement + gap + 90)
        to_spare = available - ALIGHT - GATES - walk
        outcome = "missed" if to_spare < 0 else "just" if to_spare <= 10 else "room"
        spare = None if censored else abs(max(-600, min(600, round(to_spare))))
        records.append(
            make(
                f"g{i}",
                movement=movement,
                available=available,
                outcome=outcome,
                spare=spare,
                live=live_of(available),
            )
        )
    return records


@pytest.mark.parametrize("censored", [False, True])
def test_a_large_consistent_error_is_learned_steadily(censored: bool) -> None:
    """However large, a gap the outcomes agree on is learned as M13 says (up to the cap): it
    grows with every batch of outcomes, rather than being taken for outliers."""
    gaps = (60, 120, 210, 240, 270, 300, 450)
    counts = (10, 30, 100, 300)
    table = {
        gap: [fit(_one_pair(gap, n, censored=censored)).pairs[key()].correction_s for n in counts]
        for gap in gaps
    }
    for gap, betas in table.items():
        assert betas == sorted(betas), (gap, betas)
        # Room / just / missed alone carry less: at 300 outcomes most of the gap, not all.
        assert betas[-1] >= (0.85 if censored else 0.97) * min(gap, 180), (gap, betas)
        if not censored:
            # With seconds noted, close to n / (n + 10) of the gap, capped at 180 s.
            for n, beta in zip(counts, betas, strict=True):
                expected = min(180, gap * n / (n + 10))
                assert abs(beta - expected) <= 0.12 * expected + 3, (gap, n, beta)
    # A model that is further off is corrected at least as much, at every number of outcomes.
    for i in range(len(counts)):
        column = [table[gap][i] for gap in gaps]
        assert column == sorted(column), (counts[i], column)


def test_a_long_walk_near_the_cut_does_not_lean_fast() -> None:
    """A 400 s walk that really takes 640 s: every outcome stays in (the cut lies 300 s beyond
    the longest calibrated walk, 1.4 × 400 + 180 s), and the correction reaches its cap."""
    result = fit(_one_pair(240, 100, movement=400))
    assert result.excluded == {}
    assert result.pairs[key()].correction_s == pytest.approx(BETA_MAX_S)


PEAK = T0 - 2 * 3600 + 15 * 60  # Monday 08:15
WEEKEND = T0 - 2 * 86400  # Saturday 10:00


@pytest.mark.parametrize("difference", [-25, 40])
@pytest.mark.parametrize("buckets", [[T0], [PEAK, T0], [PEAK, T0, WEEKEND]])
def test_one_pair_never_moves_the_speed_factor(difference: int, buckets: list[int]) -> None:
    """One physical pair, however many time buckets it is logged in, says nothing about your
    pace elsewhere: the speed factor stays 1 and the pair's corrections carry the difference."""
    records = [
        timed(f"b{b}-{i}", 60, 60 + difference, at=t, arrival=t)
        for b, t in enumerate(buckets)
        for i in range(30)
    ]
    result = fit(records)
    assert result.profiles["running"].factor == 1
    assert result.overall.factor == 1
    for estimate in result.pairs.values():
        assert estimate.correction_s == pytest.approx(difference * 30 / 40, abs=1)


def test_pairs_with_the_same_walk_length_never_move_the_speed_factor() -> None:
    """Several pairs with the same walk cannot tell a speed factor from a per-pair offset."""
    for pairs in (2, 3):
        records = [
            timed(f"p{j}-{i}", 60, 35, frm=f"f{j}", to=f"t{j}")
            for j in range(pairs)
            for i in range(30)
        ]
        result = fit(records)
        assert result.profiles["running"].factor == 1
        assert all(e.correction_s < -15 for e in result.pairs.values())
    # Nor do many neutral pairs of the same length beside one fast pair.
    records = [timed(f"a{i}", 60, 35) for i in range(30)] + [
        timed(f"n{j}", 60, 60, frm=f"n{j}", to="z") for j in range(30)
    ]
    assert fit(records).profiles["running"].factor == 1


@pytest.mark.parametrize("each", [1, 3, 10])
def test_one_deviating_pair_beside_pairs_that_agree_with_the_model(each: int) -> None:
    """A well-sampled pair 25 s faster than the model, next to pairs of other lengths that show
    the model is right: the pair is unusual, not evidence about your pace."""
    records = [timed(f"c{i}", 60, 35) for i in range(30)]
    for length in (40, 70, 100, 130, 160):
        records += [
            timed(f"o{length}-{i}", length, length, frm=f"o{length}", to="z") for i in range(each)
        ]
    result = fit(records)
    assert result.profiles["running"].factor >= 0.98
    assert result.pairs[key()].correction_s < -15


def test_one_deviating_pair_beside_noisy_pairs_barely_moves_the_speed_factor() -> None:
    """The same pair beside 22 pairs with one honest, noisy outcome each: whatever the noise says
    about the speed factor, the deviating pair adds next to nothing."""
    for seed in range(3):

        def others(seed: int = seed) -> list[OutcomeRecord]:
            rng = random.Random(seed)  # noqa: S311 - test data
            return [
                timed(f"o{length}", length, length + rng.gauss(0, 15), frm=f"o{length}", to="z")
                for length in range(40, 260, 10)
            ]

        alone = fit(others()).profiles["running"].factor
        together = fit([timed(f"c{i}", 60, 35) for i in range(30)] + others())
        assert abs(together.profiles["running"].factor - alone) <= 0.01, seed
