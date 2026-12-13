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

The spread s = 1 − 1/K grows with how widely the outcomes spread over pairs, K = (Σ n_k)² / Σ n_k²
being the effective number of pairs and time buckets (n_k their age-weighted counts). With all
outcomes on one pair, K = 1 and s = 0: the speed factor stays at 1, and the total correction
there, (α − 1) × M + β, follows M13 exactly. With outcomes on many pairs that agree, the speed
factor moves sooner than any one pair's β, because it learns from all of them.

**Caps (decision M14).** α_p and 1 + a_0 stay within [``ALPHA_MIN``, ``ALPHA_MAX``]; β within
[``BETA_MIN_S``, ``BETA_MAX_S``]. The upper bound on β is a data-quality guard: a pair that
seems to need three extra minutes points at a wrong path or platform, not at your pace.

**Weights (decision M15).** Each outcome's likelihood is weighted by 0.5 ** (age / 1 year); the
``n`` handed to the engine is the sum of these weights (the effective count).

**Estimate.** The maximum of the weighted, penalised likelihood, found with EM. The E-step gives
each observation the probability that the ordinary noise, the wide noise or (for a miss without
live data) a late inbound train produced it, in log space so it is never 0/0, and turns it into a
precision and a target: the expected W under each noise (its value for a point, the mean of the
normal truncated to its bound otherwise), weighted by probability and precision; under a late
train, the current prediction. The M-step is one pass of exact coordinate updates (every β, every
a_p, then a_0), each clipped to its cap. It stops when no parameter moved more than
``TOLERANCE``, at once on a step that is not finite, or after ``MAX_ITERATIONS``. Records are
processed in (``at``, id) order, so the result does not depend on the order they arrive in.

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
"""The speed factor's prior spread with all outcomes on one pair (practically: it stays put)."""
ALPHA_MIN: Final = 0.7
ALPHA_MAX: Final = 1.4
"""Decision M14: the speed factor's range."""
BETA_MIN_S: Final = -30.0
"""Decision M14: a pair's correction removes at most 30 s."""
BETA_MAX_S: Final = 180.0
"""Data-quality bound: a pair's correction adds at most 3 minutes."""
MAX_ITERATIONS: Final = 5000
TOLERANCE: Final = 1e-7
"""EM stops when no parameter moved more than this (seconds, or factor) in an iteration."""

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


def _e_step(d: _Data, mu: F64) -> tuple[F64, F64]:
    """The precision (per s²) and the target value each outcome gives the M-step.

    The responsibilities of the ordinary noise, the wide noise and (for misses without live
    data) a late inbound train are computed in log space, so they never become 0/0. Under the
    last one W keeps its current prediction mu."""
    wide = d.sigma * OUTLIER_SPREAD
    ordinary = _part(d, mu, d.sigma)
    outlier = _part(d, mu, wide)
    log_o = d.log_ordinary + ordinary.log_likelihood
    log_w = d.log_outlier + outlier.log_likelihood
    log_total = np.logaddexp(np.logaddexp(log_o, log_w), d.log_explained)
    r_o = np.exp(log_o - log_total)
    r_w = np.exp(log_w - log_total)
    r_e = np.exp(d.log_explained - log_total)
    p_o = r_o / d.sigma**2
    p_w = r_w / wide**2
    p_e = r_e / d.sigma**2
    precision = p_o + p_w + p_e
    target = (p_o * ordinary.expected + p_w * outlier.expected + p_e * mu) / precision
    return precision, target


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
    w_key = _bincount(k, weight, n_keys)
    pairs_effective = float(np.sum(w_key)) ** 2 / float(np.sum(w_key**2))
    spread = max(MIN_SPREAD, 1 - 1 / pairs_effective)
    lam_beta = PRIOR_OUTCOMES / ref2
    lam_speed = PRIOR_OUTCOMES * mean_m2 / (spread * ref2)
    w_profile = _bincount(p, weight, n_profiles)
    has_data = w_profile > 0

    a_lo, a_hi = ALPHA_MIN - 1, ALPHA_MAX - 1

    beta = np.zeros(n_keys)
    a = np.zeros(n_profiles)
    a0 = 0.0
    iterations = 0
    for iterations in range(1, MAX_ITERATIONS + 1):  # noqa: B007 - the count is reported
        mu = (1 + a[p]) * movement + beta[k]
        precision, y = _e_step(data, mu)
        c = weight * precision
        c_key = _bincount(k, c, n_keys)
        c_m2_profile = _bincount(p, c * movement**2, n_profiles)
        new_beta = np.clip(
            _bincount(k, c * (y - (1 + a[p]) * movement), n_keys) / (c_key + lam_beta),
            BETA_MIN_S,
            BETA_MAX_S,
        )
        s = y - movement - new_beta[k]
        new_a = np.clip(
            (_bincount(p, c * s * movement, n_profiles) + lam_speed * a0)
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
        if not np.isfinite(moved) or moved < TOLERANCE:
            break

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
