"""The calibration fit: your speed factors (α) and per-pair corrections (β) from your outcomes.

**Model.** For an outcome (``observe.py``) at platform pair and time bucket k, logged with
profile p, the movement you needed is

    W = α_p × M + β_k + ε,    α_p = 1 + a_p,    ε ~ N(0, σ²)

with M your uncalibrated personal model's movement and ε the observation's noise: normal with
spread σ, or for an outlier ``observe.OUTLIER_SPREAD`` times wider (``observe.py``). The engine
uses the same form: ``needed = fixed + max(0, α × M + β)``. The fit treats the corrected walk as
linear; the engine's floor at 0 can only matter for walks shorter than 30 s / 0.7 ≈ 43 s.

**Priors (decision M13).** "The model as it is" is the prior centre. Each prior is worth
``PRIOR_OUTCOMES`` (10) of the most precise observations (live data, seconds noted;
σ_ref = ``observe.SIGMA_REFERENCE_S``):

- β_k ~ N(0, σ_ref² / 10): n such outcomes on a pair give β n / (n + 10) of what they show, so
  half after 10.
- The speed factor: a shared a_0 ~ N(0, s × σ_ref² / (10 M̄²)) and per profile
  a_p ~ N(a_0, s × σ_ref² / (10 M̄²)), M̄² the weighted mean of M² over the outcomes used. A
  profile without outcomes of its own gets 1 + a_0.

The spread s (``_speed_spread``) says how far the outcomes can tell a speed factor apart from
per-pair corrections: s = (1 − 1/K) × min(1, f / ``SPREAD_REFERENCE``), over physical pairs
(every time bucket of a pair together) weighted u = n / (n + 10), with K = (Σu)² / Σu² their
effective number and f = Var_u(M) / E_u(M²) how much their walk lengths differ. One pair, or
pairs with the same walk length, give s ≈ 0: the speed factor stays at 1 and the total
correction at a single pair, (α − 1) × M + β, follows M13 exactly. Pairs of different lengths
that agree move the speed factor sooner than any one pair's β.

**Caps (decision M14).** α_p and 1 + a_0 stay within [``ALPHA_MIN``, ``ALPHA_MAX``]; β within
[``BETA_MIN_S``, ``BETA_MAX_S``]. The upper bound on β is a data-quality guard: a pair that
seems to need three extra minutes points at a wrong path or platform, not at your pace.

**Weights (decision M15).** Each outcome's likelihood is weighted by 0.5 ** (age / 1 year); the
``n`` handed to the engine is the sum of these weights (the effective count).

**Estimate**, in two stages, both with EM:

1. Classes: the probability that each outcome's noise is ordinary, wide (an outlier) or (a miss
   without live data) a late inbound train. A fit whose β prior is worth only
   ``CLASSIFY_PRIOR_OUTCOMES`` and whose β is not clipped finds each pair's level; it runs from
   the model and from each pair's median implied walk (``_median_start``) and keeps the start
   with the higher penalised likelihood. Each outcome is then judged against the level the other
   outcomes of its pair and bucket show (leave one out), so a lone outcome is judged against the
   model.
2. Corrections: the fit with the priors above, every outcome counted as its classes say. A large
   error the outcomes agree on is thus learned as M13 says (up to the caps), while an outcome far
   from the rest of its pair stays an outlier.

In the speed factor's update each physical pair has a weight (``speed_weights`` in ``_fit``): at
most the median pair's evidence and information, and a Student-t weight on its offset
(``PAIR_DF``), so one pair cannot set the factor while others agree with the model.

The E-step turns each outcome into a precision and a target: the expected W under each noise
(its value for a point, the mean of the normal truncated to its bound otherwise), weighted by
probability and precision; under a late train, the current prediction. The probabilities are
computed in log space, so they are never 0/0. The M-step is one pass of exact coordinate updates
(every β, every a_p, then a_0), each clipped to its cap. A stage stops when no parameter moved
more than its tolerance, at once on a step that is not finite, or after its iteration limit.
Records are processed in (``at``, id) order, so the result does not depend on the order they
arrive in.

**What the engine gets** is rounded: α to 0.001, β to 0.1 s, counts to 0.01, so a log that has
not changed gives the same state a moment later. A result that is not finite is refused
(``rejected``): the engine then plans without calibration.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final

import numpy as np
import numpy.typing as npt

from sprinter_contracts.common import ProfileId
from sprinter_contracts.outcome import OutcomeRecord
from sprinter_engine.time_ams import TimeBucket
from sprinter_engine.types import CalibrationState, PairCalibrationEntry, PersonalCalibration

from . import normal
from .caps import ALPHA_MAX, ALPHA_MIN, BETA_MAX_S, BETA_MIN_S
from .observe import (
    OUTLIER_SPREAD,
    SIGMA_REFERENCE_S,
    Excluded,
    Exclusion,
    Observation,
    TransferInterpreter,
    observe,
)

F64 = npt.NDArray[np.float64]
I64 = npt.NDArray[np.int64]

PRIOR_OUTCOMES: Final = 10.0
"""Decision M13: every prior is worth this many precise outcomes."""
MIN_SPREAD: Final = 1e-9
"""The speed factor's prior spread when nothing tells it apart from per-pair corrections
(practically: it stays put)."""
PAIR_DF: Final = 4.0
"""Degrees of freedom of the Student-t weight a pair gets in the speed factor's update."""
SPREAD_REFERENCE: Final = 0.1
"""Walk lengths that differ at least this much (variance / mean square over pairs; walks spread
evenly from 40 to 150 s give about 0.1) leave the speed factor's prior as wide as K allows."""
MAX_ITERATIONS: Final = 5000
TOLERANCE: Final = 1e-7
"""EM stops when no parameter moved more than this (seconds, or factor) in an iteration."""
CLASSIFY_PRIOR_OUTCOMES: Final = 0.1
"""Stage 1's prior on β: worth a tenth of an outcome, so each pair's own outcomes decide."""
CLASSIFY_TOLERANCE: Final = 1e-4
CLASSIFY_MAX_ITERATIONS: Final = 1000
"""Stage 1 only sorts outcomes into classes, so it stops sooner."""

PROFILES: Final[tuple[str, ...]] = tuple(str(p) for p in ProfileId)


@dataclass(frozen=True, slots=True)
class SpeedEstimate:
    factor: float
    outcomes: int
    """Outcomes behind it (all used outcomes for the shared factor, the profile's own for a
    profile)."""
    effective: float
    """The same, weighted by age."""


@dataclass(frozen=True, slots=True)
class PairEstimate:
    complex_id: str
    from_platform_id: str
    to_platform_id: str
    bucket: TimeBucket
    correction_s: float
    sigma_s: float
    """Prior-and-data spread of the correction (approximate: every outcome counts as precise)."""
    outcomes: int
    effective: float


@dataclass(frozen=True, slots=True)
class CalibrationFit:
    state: CalibrationState | None
    """What the engine plans with; None when no outcome was used or the result was refused."""
    overall: SpeedEstimate
    profiles: dict[str, SpeedEstimate]
    pairs: dict[str, PairEstimate]
    """By the engine's key ``complexId|fromPlatformId|toPlatformId|timeBucket``."""
    observations: tuple[Observation, ...]
    """Every outcome that could be interpreted, used or not (``used_ids``)."""
    used_ids: frozenset[str]
    excluded: dict[Exclusion, int]
    iterations: int
    """EM iterations, both starts together."""
    rejected: bool = False
    """True when the estimate was not finite and was refused."""

    @property
    def used(self) -> int:
        return len(self.used_ids)

    @property
    def effective(self) -> float:
        return self.overall.effective


def _log0(x: F64) -> F64:
    """log x, with log 0 = -inf (and no warning)."""
    return np.log(x, out=np.full_like(x, -np.inf), where=x > 0)


def _bincount(index: I64, values: F64, size: int) -> F64:
    return np.bincount(index, weights=values, minlength=size).astype(np.float64)


@dataclass(frozen=True, slots=True)
class _Data:
    kind: I64
    lower: F64
    upper: F64
    sigma: F64
    log_ordinary: F64
    log_outlier: F64
    log_explained: F64
    """-inf where nothing but W explains the outcome."""


@dataclass(frozen=True, slots=True)
class _Part:
    log_likelihood: F64
    """log of the outcome's likelihood given mu, for this noise."""
    expected: F64
    """E[W | the outcome, this noise]."""


def _part(d: _Data, mu: F64, sigma: F64) -> _Part:
    """The outcome's likelihood and the expected W under normal noise with ``sigma``."""
    log_m = np.empty_like(mu)
    expected = d.lower.copy()  # points: the value itself
    point = d.kind == 0
    if point.any():
        z = (d.lower[point] - mu[point]) / sigma[point]
        log_m[point] = normal.log_pdf(z) - np.log(sigma[point])
    below = d.kind == 1
    if below.any():
        zu = (d.upper[below] - mu[below]) / sigma[below]
        log_m[below] = normal.log_cdf(zu)
        expected[below] = mu[below] + sigma[below] * normal.mean_below(zu)
    between = d.kind == 2
    if between.any():
        zl = (d.lower[between] - mu[between]) / sigma[between]
        zu = (d.upper[between] - mu[between]) / sigma[between]
        log_m[between] = normal.log_mass_between(zl, zu)
        expected[between] = mu[between] + sigma[between] * normal.mean_between(zl, zu)
    above = d.kind == 3
    if above.any():
        zl = (d.lower[above] - mu[above]) / sigma[above]
        log_m[above] = normal.log_cdf(-zl)
        expected[above] = mu[above] + sigma[above] * normal.mean_above(zl)
    return _Part(log_m, expected)


@dataclass(frozen=True, slots=True)
class _Classes:
    """For each outcome, the probability that it is ordinary, an outlier, or explained by a late
    inbound train (they add up to 1)."""

    ordinary: F64
    outlier: F64
    explained: F64


def _e_step(d: _Data, mu: F64, classes: _Classes | None = None) -> tuple[F64, F64, F64, _Classes]:
    """The precision (per s²) and the target value each outcome gives the M-step, the log of
    each outcome's likelihood given mu, and its classes: computed from mu, or ``classes`` as
    given.

    The responsibilities of the ordinary noise, the wide noise and (for misses without live
    data) a late inbound train are computed in log space, so they never become 0/0. Under the
    last one W keeps its current prediction mu."""
    wide = d.sigma * OUTLIER_SPREAD
    ordinary = _part(d, mu, d.sigma)
    outlier = _part(d, mu, wide)
    log_o = d.log_ordinary + ordinary.log_likelihood
    log_w = d.log_outlier + outlier.log_likelihood
    log_total = np.logaddexp(np.logaddexp(log_o, log_w), d.log_explained)
    if classes is None:
        classes = _Classes(
            ordinary=np.exp(log_o - log_total),
            outlier=np.exp(log_w - log_total),
            explained=np.exp(d.log_explained - log_total),
        )
    r_o, r_w, r_e = classes.ordinary, classes.outlier, classes.explained
    p_o = r_o / d.sigma**2
    p_w = r_w / wide**2
    p_e = r_e / d.sigma**2
    precision = p_o + p_w + p_e
    target = (p_o * ordinary.expected + p_w * outlier.expected + p_e * mu) / precision
    return precision, target, log_total, classes


_KIND_CODE = {"point": 0, "below": 1, "between": 2, "above": 3}


def _no_fit(
    observations: tuple[Observation, ...],
    excluded: Counter[Exclusion],
    *,
    rejected: bool = False,
    iterations: int = 0,
) -> CalibrationFit:
    none = SpeedEstimate(1.0, 0, 0.0)
    return CalibrationFit(
        state=None,
        overall=none,
        profiles=dict.fromkeys(PROFILES, none),
        pairs={},
        observations=observations,
        used_ids=frozenset(),
        excluded=dict(excluded),
        iterations=iterations,
        rejected=rejected,
    )


def fit_calibration(
    records: Iterable[OutcomeRecord],
    now: int,
    model: TransferInterpreter,
    *,
    learn_from: int | None = None,
) -> CalibrationFit:
    """Fit α and β from ``records`` as of ``now``; only outcomes logged at or after
    ``learn_from`` are used (all when None). Pure: no clock, no I/O."""
    ordered = sorted(records, key=lambda r: (r.at, r.id))
    excluded: Counter[Exclusion] = Counter()
    observations: list[Observation] = []
    for record in ordered:
        seen = observe(record, now, model)
        if isinstance(seen, Excluded):
            excluded[seen.reason] += 1
        else:
            observations.append(seen)
    every = tuple(observations)
    used = [o for o in every if learn_from is None or o.at >= learn_from]
    if len(used) < len(every):
        excluded["before-reset"] += len(every) - len(used)
    if not used:
        return _no_fit(every, excluded)
    return _fit(used, every, excluded)


def _speed_spread(used: Sequence[Observation], weight: F64, movement: F64) -> float:
    """The speed factor's prior spread s (see the module text): how far the outcomes can tell a
    speed factor apart from per-pair corrections. Physical pairs (station, from, to; every time
    bucket together) count with a weight that levels off, u = n / (n + PRIOR_OUTCOMES); s grows
    with their effective number K and with how much their walk lengths differ."""
    pair_of = {pk: i for i, pk in enumerate(sorted({o.pair_key.rsplit("|", 1)[0] for o in used}))}
    j = np.array([pair_of[o.pair_key.rsplit("|", 1)[0]] for o in used], dtype=np.int64)
    n_pairs = len(pair_of)
    w = _bincount(j, weight, n_pairs)
    m = _bincount(j, weight * movement, n_pairs) / w
    u = w / (w + PRIOR_OUTCOMES)
    pairs_effective = float(np.sum(u)) ** 2 / float(np.sum(u**2))
    mean = float(np.sum(u * m) / np.sum(u))
    variance = float(np.sum(u * (m - mean) ** 2) / np.sum(u))
    mean_square = variance + mean**2
    lengths_differ = variance / mean_square if mean_square > 0 else 0.0
    return max(MIN_SPREAD, (1 - 1 / pairs_effective) * min(1.0, lengths_differ / SPREAD_REFERENCE))


def _median_start(data: _Data, movement: F64, k: I64, n_keys: int) -> F64:
    """Per pair and bucket, the median of what each outcome implies about W − M (a point: its
    value; just: the middle of its band; room: its upper bound; missed: its lower bound)."""
    implied = np.where(
        data.kind == 0,
        data.lower,
        np.where(
            data.kind == 2,
            0.5 * (data.lower + data.upper),
            np.where(data.kind == 1, data.upper, data.lower),
        ),
    )
    residual = implied - movement
    start = np.zeros(n_keys)
    for key in range(n_keys):
        start[key] = float(np.median(residual[k == key]))
    return start


def _fit(
    used: Sequence[Observation], every: tuple[Observation, ...], excluded: Counter[Exclusion]
) -> CalibrationFit:
    keys = sorted({o.pair_key for o in used})
    key_index = {k: i for i, k in enumerate(keys)}
    profile_index = {p: i for i, p in enumerate(PROFILES)}
    k = np.array([key_index[o.pair_key] for o in used], dtype=np.int64)
    p = np.array([profile_index[o.profile_id] for o in used], dtype=np.int64)
    movement = np.array([o.movement_s for o in used])
    data = _Data(
        kind=np.array([_KIND_CODE[o.kind] for o in used], dtype=np.int64),
        lower=np.array([o.lower_s for o in used]),
        upper=np.array([o.upper_s for o in used]),
        sigma=np.array([o.sigma_s for o in used]),
        log_ordinary=np.log(np.array([o.ordinary for o in used])),
        log_outlier=np.log(np.array([o.outlier for o in used])),
        log_explained=_log0(np.array([o.explained for o in used])),
    )
    weight = np.array([o.weight for o in used])
    n_keys, n_profiles = len(keys), len(PROFILES)

    ref2 = SIGMA_REFERENCE_S**2
    mean_m2 = max(1.0, float(np.sum(weight * movement**2) / np.sum(weight)))
    spread = _speed_spread(used, weight, movement)
    lam_beta = PRIOR_OUTCOMES / ref2
    lam_speed = PRIOR_OUTCOMES * mean_m2 / (spread * ref2)
    w_profile = _bincount(p, weight, n_profiles)
    has_data = w_profile > 0
    a_lo, a_hi = ALPHA_MIN - 1, ALPHA_MAX - 1

    # For the speed factor (β's own fit is unchanged), each physical pair counts with at most
    # the evidence of the median pair, 1 / (τ² + 1 / Σc) as a random effect weighs it, and at
    # most the median pair's information about the factor, M² times that: one well-sampled
    # pair, or one long walk, cannot set it alone. And a pair whose offset (what α does not explain)
    # lies far beyond β's prior is an unusual pair, not evidence about your pace: its weight
    # falls as a Student-t's would. Pairs that agree keep their weight.
    pair_of = {pk: i for i, pk in enumerate(sorted({o.pair_key.rsplit("|", 1)[0] for o in used}))}
    j = np.array([pair_of[o.pair_key.rsplit("|", 1)[0]] for o in used], dtype=np.int64)
    n_pairs = len(pair_of)
    beta_variance = ref2 / PRIOR_OUTCOMES
    pair_m2 = _bincount(j, weight * movement**2, n_pairs) / _bincount(j, weight, n_pairs)

    def speed_weights(c: F64, offset: F64) -> F64:
        """``c`` for the speed factor's update: each observation's weight times its pair's."""
        pair_c = _bincount(j, c, n_pairs)
        safe = np.maximum(pair_c, 1e-300)
        pair_offset = _bincount(j, c * offset, n_pairs) / safe
        spread2 = beta_variance + 1 / safe
        evidence = 1 / spread2
        information = pair_m2 * evidence
        cap = np.minimum(
            float(np.median(evidence)) / evidence,
            float(np.median(information)) / np.maximum(information, 1e-300),
        )
        pair_weight = np.minimum(1.0, cap) * ((PAIR_DF + 1) / (PAIR_DF + pair_offset**2 / spread2))
        return c * pair_weight[j]

    def em(
        beta: F64, a: F64, a0: float, lam_b: float, classes: _Classes | None
    ) -> tuple[F64, F64, float, int]:
        # Stage 1 (classes None) does not clip β: outcomes are classed against the level their
        # pair's outcomes show, however far beyond the bounds; stage 2 clips.
        tolerance = TOLERANCE if classes is not None else CLASSIFY_TOLERANCE
        limit = MAX_ITERATIONS if classes is not None else CLASSIFY_MAX_ITERATIONS
        b_lo, b_hi = (BETA_MIN_S, BETA_MAX_S) if classes is not None else (-np.inf, np.inf)
        iterations = 0
        for iterations in range(1, limit + 1):  # noqa: B007 - the count is reported
            mu = (1 + a[p]) * movement + beta[k]
            precision, y, _, _ = _e_step(data, mu, classes)
            c = weight * precision
            c_key = _bincount(k, c, n_keys)
            new_beta = np.clip(
                _bincount(k, c * (y - (1 + a[p]) * movement), n_keys) / (c_key + lam_b),
                b_lo,
                b_hi,
            )
            s = y - movement - new_beta[k]
            c_speed = speed_weights(c, y - (1 + a[p]) * movement)
            c_m2_profile = _bincount(p, c_speed * movement**2, n_profiles)
            new_a = np.clip(
                (_bincount(p, c_speed * s * movement, n_profiles) + lam_speed * a0)
                / (c_m2_profile + lam_speed),
                a_lo,
                a_hi,
            )
            n_with = int(np.sum(has_data))
            new_a0 = float(
                np.clip(
                    lam_speed * float(np.sum(new_a[has_data])) / (lam_speed * (1 + n_with)),
                    a_lo,
                    a_hi,
                )
            )
            new_a = np.where(has_data, new_a, new_a0)
            moved = max(
                float(np.max(np.abs(new_beta - beta))),
                float(np.max(np.abs(new_a - a))),
                abs(new_a0 - a0),
            )
            beta, a, a0 = new_beta, new_a, new_a0
            if not np.isfinite(moved) or moved < tolerance:
                break
        return beta, a, a0, iterations

    lam_classify = CLASSIFY_PRIOR_OUTCOMES / ref2

    def stage1_value(beta: F64, a: F64, a0: float) -> float:
        """Stage 1's penalised likelihood (EM's objective there)."""
        _, _, log_total, _ = _e_step(data, (1 + a[p]) * movement + beta[k])
        deviations = (a - a0)[has_data]
        return float(
            np.sum(weight * log_total)
            - 0.5 * lam_classify * float(np.sum(beta**2))
            - 0.5 * lam_speed * (a0**2 + float(np.sum(deviations**2)))
        )

    def leave_one_out(beta: F64, a: F64) -> _Classes:
        """Each outcome's classes against the level the *other* outcomes of its pair and time
        bucket show (with stage 1's weak prior): a lone outcome is judged against the model."""
        speed = (1 + a[p]) * movement
        precision, y, _, _ = _e_step(data, speed + beta[k])
        c = weight * precision
        r = y - speed
        others = _bincount(k, c * r, n_keys)[k] - c * r
        weight_others = _bincount(k, c, n_keys)[k] - c
        level = others / (np.maximum(weight_others, 0.0) + lam_classify)
        return _e_step(data, speed + level)[3]

    # Stage 1: what each pair's own outcomes show, without the pull toward the model, decides
    # which outcomes are ordinary and which are outliers. EM runs from the model and from each
    # pair's median implied walk; the start with the higher likelihood is kept, and each outcome
    # is then classed against the others of its pair.
    zeros_a = np.zeros(n_profiles)
    b1, a1, a01, iterations = em(np.zeros(n_keys), zeros_a, 0.0, lam_classify, None)
    start = _median_start(data, movement, k, n_keys)
    b2, a2, a02, its = em(start, zeros_a, 0.0, lam_classify, None)
    iterations += its
    value = stage1_value(b1, a1, a01)
    if not np.isfinite(value) or stage1_value(b2, a2, a02) > value:
        b1, a1 = b2, a2
    classes = leave_one_out(b1, a1)
    # Stage 2: the corrections with M13's prior, every outcome counted as its class says.
    beta, a, a0, its = em(np.zeros(n_keys), zeros_a, 0.0, lam_beta, classes)
    iterations += its

    if not (np.all(np.isfinite(beta)) and np.all(np.isfinite(a)) and np.isfinite(a0)):
        return _no_fit(every, excluded, rejected=True, iterations=iterations)

    total_effective = round(float(np.sum(weight)), 2)
    profiles = {
        pid: SpeedEstimate(
            factor=round(float(1 + a[i]), 3),
            outcomes=int(np.sum(p == i)),
            effective=round(float(w_profile[i]), 2),
        )
        for i, pid in enumerate(PROFILES)
    }
    count_key = np.bincount(k, minlength=n_keys)
    w_key = _bincount(k, weight, n_keys)
    ordinary_c_key = _bincount(k, weight / data.sigma**2, n_keys)
    pairs: dict[str, PairEstimate] = {}
    for i, key in enumerate(keys):
        complex_id, from_id, to_id, bucket = key.split("|")
        pairs[key] = PairEstimate(
            complex_id=complex_id,
            from_platform_id=from_id,
            to_platform_id=to_id,
            bucket=bucket,  # type: ignore[arg-type]
            correction_s=round(float(beta[i]), 1),
            sigma_s=round(float(1 / np.sqrt(ordinary_c_key[i] + lam_beta)), 1),
            outcomes=int(count_key[i]),
            effective=round(float(w_key[i]), 2),
        )
    state = CalibrationState(
        # Every outcome informs every profile's factor through the shared one.
        personal={
            pid: PersonalCalibration(alpha=est.factor, n=total_effective)
            for pid, est in profiles.items()
        },
        pairs={
            key: PairCalibrationEntry(beta_s=e.correction_s, sigma_s=e.sigma_s, n=e.effective)
            for key, e in pairs.items()
        },
    )
    return CalibrationFit(
        state=state,
        overall=SpeedEstimate(round(float(1 + a0), 3), len(used), total_effective),
        profiles=profiles,
        pairs=pairs,
        observations=every,
        used_ids=frozenset(o.record_id for o in used),
        excluded=dict(excluded),
        iterations=iterations,
    )
