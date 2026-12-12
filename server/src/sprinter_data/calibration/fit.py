"""The calibration fit: your speed factors (α) and per-pair corrections (β) from your outcomes.

**Model.** For an outcome (``observe.py``) at platform pair and time bucket k, logged with
profile p, the movement you needed is

    W = α_p × M + β_k + ε,    α_p = 1 + a_p,    ε ~ N(0, σ²)

with M the uncalibrated model's movement and σ the observation's spread. The engine uses the
same form: ``needed = fixed + max(0, α × M + β)``. The fit treats the corrected walk as linear;
the engine's floor at 0 can only matter for walks shorter than 30 s / 0.7 ≈ 43 s.

**Priors (decision M13).** Each parameter is shrunk toward "the model as it is" with a normal
prior worth ``PRIOR_OUTCOMES`` (10) of the most precise observations (live data, seconds noted;
``observe.SIGMA_REFERENCE_S``):

- β_k ~ N(0, σ_ref² / 10): with n such outcomes on the pair, β reaches n / (n + 10) of what
  they show, so half after 10.
- The speed factor borrows strength across profiles: a shared a_0 ~ N(0, σ_ref² / (10 M̄²)) and
  a_p ~ N(a_0, σ_ref² / (10 M̄_p²)), where M̄² is the weighted mean of M² over the outcomes that
  inform it (all, or the profile's). Every outcome informs α, so it moves sooner than one
  pair's β. A profile without outcomes of its own gets α = 1 + a_0.

**Caps (decision M14).** α_p and 1 + a_0 stay within [``ALPHA_MIN``, ``ALPHA_MAX``]; β within
[``BETA_MIN_S``, ``BETA_MAX_S``]. The upper bound on β is a data-quality guard: a pair that
seems to need three extra minutes points at a wrong path or platform, not at your pace.

**Weights (decision M15).** Each outcome's likelihood is weighted by 0.5 ** (age / 1 year); the
``n`` handed to the engine is the sum of these weights (the effective count).

**Estimate.** The maximum of the weighted, penalised censored likelihood, found with EM: the
E-step replaces each observation by the expected W given its bound and the current parameters
(for a miss without fresh live data, a mixture with the chance that the miss says nothing); the
M-step is one pass of exact coordinate updates (every β, then every a_p, then a_0), each clipped
to its cap. Records are processed in (``at``, id) order, so the result does not depend on the
order they arrive in.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final

import numpy as np

from sprinter_contracts.common import ProfileId
from sprinter_contracts.outcome import OutcomeRecord
from sprinter_engine.time_ams import TimeBucket
from sprinter_engine.types import CalibrationState, PairCalibrationEntry, PersonalCalibration

from . import normal
from .observe import (
    SIGMA_REFERENCE_S,
    Excluded,
    Exclusion,
    Observation,
    TransferInterpreter,
    observe,
)

PRIOR_OUTCOMES: Final = 10.0
"""Decision M13: every prior is worth this many precise outcomes."""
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
    """Posterior spread of the correction (approximate: censored outcomes count as precise)."""
    outcomes: int
    effective: float


@dataclass(frozen=True, slots=True)
class CalibrationFit:
    state: CalibrationState | None
    """What the engine plans with; None when no outcome was used."""
    overall: SpeedEstimate
    profiles: dict[str, SpeedEstimate]
    pairs: dict[str, PairEstimate]
    """By the engine's key ``complexId|fromPlatformId|toPlatformId|timeBucket``."""
    observations: tuple[Observation, ...]
    """Every outcome that could be interpreted, used or not (``used_ids``)."""
    used_ids: frozenset[str]
    excluded: dict[Exclusion, int]
    iterations: int

    @property
    def used(self) -> int:
        return len(self.used_ids)

    @property
    def effective(self) -> float:
        return self.overall.effective


def _bincount(index: np.ndarray, values: np.ndarray, size: int) -> np.ndarray:
    return np.bincount(index, weights=values, minlength=size).astype(np.float64)


def _impute(
    kind: np.ndarray,
    lower: np.ndarray,
    upper: np.ndarray,
    sigma: np.ndarray,
    informative: np.ndarray,
    mu: np.ndarray,
) -> np.ndarray:
    """E[W | the observation, W ~ N(mu, sigma²)] for every observation."""
    y = lower.copy()  # points
    below = kind == 1
    if below.any():
        zu = (upper[below] - mu[below]) / sigma[below]
        y[below] = mu[below] + sigma[below] * normal.mean_below(zu)
    between = kind == 2
    if between.any():
        zl = (lower[between] - mu[between]) / sigma[between]
        zu = (upper[between] - mu[between]) / sigma[between]
        y[between] = mu[between] + sigma[between] * normal.mean_between(zl, zu)
    above = kind == 3
    if above.any():
        zl = (lower[above] - mu[above]) / sigma[above]
        share = informative[above]
        p_above = normal.cdf(-zl)
        # The chance that the bound is what produced the outcome (not an unseen delay).
        rho = share * p_above / (share * p_above + (1 - share))
        y[above] = mu[above] + rho * sigma[above] * normal.mean_above(zl)
    return y


_KIND_CODE = {"point": 0, "below": 1, "between": 2, "above": 3}


def _no_fit(observations: tuple[Observation, ...], excluded: Counter[Exclusion]) -> CalibrationFit:
    none = SpeedEstimate(1.0, 0, 0.0)
    return CalibrationFit(
        state=None,
        overall=none,
        profiles=dict.fromkeys(PROFILES, none),
        pairs={},
        observations=observations,
        used_ids=frozenset(),
        excluded=dict(excluded),
        iterations=0,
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
    kind = np.array([_KIND_CODE[o.kind] for o in used], dtype=np.int64)
    lower = np.array([o.lower_s for o in used])
    upper = np.array([o.upper_s for o in used])
    sigma = np.array([o.sigma_s for o in used])
    informative = np.array([o.informative for o in used])
    weight = np.array([o.weight for o in used])
    c = weight / sigma**2
    n_keys, n_profiles = len(keys), len(PROFILES)

    ref2 = SIGMA_REFERENCE_S**2
    lam_beta = PRIOR_OUTCOMES / ref2
    w_profile = _bincount(p, weight, n_profiles)
    mean_m2 = max(1.0, float(np.sum(weight * movement**2) / np.sum(weight)))
    m2_profile = np.where(
        w_profile > 0,
        _bincount(p, weight * movement**2, n_profiles) / np.where(w_profile > 0, w_profile, 1),
        mean_m2,
    )
    lam_shared = PRIOR_OUTCOMES * mean_m2 / ref2
    lam_profile = PRIOR_OUTCOMES * np.maximum(1.0, m2_profile) / ref2
    has_data = w_profile > 0

    c_key = _bincount(k, c, n_keys)
    c_m2_profile = _bincount(p, c * movement**2, n_profiles)
    a_lo, a_hi = ALPHA_MIN - 1, ALPHA_MAX - 1

    beta = np.zeros(n_keys)
    a = np.zeros(n_profiles)
    a0 = 0.0
    iterations = 0
    for iterations in range(1, MAX_ITERATIONS + 1):  # noqa: B007 - the count is reported
        mu = (1 + a[p]) * movement + beta[k]
        y = _impute(kind, lower, upper, sigma, informative, mu)
        new_beta = np.clip(
            _bincount(k, c * (y - (1 + a[p]) * movement), n_keys) / (c_key + lam_beta),
            BETA_MIN_S,
            BETA_MAX_S,
        )
        s = y - movement - new_beta[k]
        new_a = np.clip(
            (_bincount(p, c * s * movement, n_profiles) + lam_profile * a0)
            / (c_m2_profile + lam_profile),
            a_lo,
            a_hi,
        )
        new_a0 = float(
            np.clip(
                np.sum((lam_profile * new_a)[has_data])
                / (lam_shared + np.sum(lam_profile[has_data])),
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
        if moved < TOLERANCE:
            break

    total_effective = float(np.sum(weight))
    profiles = {
        pid: SpeedEstimate(
            factor=float(1 + a[i]),
            outcomes=int(np.sum(p == i)),
            effective=float(w_profile[i]),
        )
        for i, pid in enumerate(PROFILES)
    }
    w_key = _bincount(k, weight, n_keys)
    count_key = np.bincount(k, minlength=n_keys)
    pairs: dict[str, PairEstimate] = {}
    for i, key in enumerate(keys):
        complex_id, from_id, to_id, bucket = key.split("|")
        pairs[key] = PairEstimate(
            complex_id=complex_id,
            from_platform_id=from_id,
            to_platform_id=to_id,
            bucket=bucket,  # type: ignore[arg-type]
            correction_s=float(beta[i]),
            sigma_s=float(1 / math.sqrt(c_key[i] + lam_beta)),
            outcomes=int(count_key[i]),
            effective=float(w_key[i]),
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
        overall=SpeedEstimate(float(1 + a0), len(used), total_effective),
        profiles=profiles,
        pairs=pairs,
        observations=every,
        used_ids=frozenset(o.record_id for o in used),
        excluded=dict(excluded),
        iterations=iterations,
    )
