"""Calibration look-ups (the engine only reads the calibration state).

- ``alpha`` multiplies movement time per profile (1 = model as-is).
- ``beta_s`` is an additive correction per ``complexId|fromPlatformId|toPlatformId|timeBucket``,
  where the bucket is the risk model's time-of-day bucket.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..time_ams import TimeBucket, time_bucket
from ..types import CalibrationState, ProfileId, TimetableSnapshot


@dataclass(frozen=True, slots=True)
class PairCalibration:
    alpha: float
    beta_s: float
    n: float
    """Logged outcomes behind beta_s (0 = none)."""
    alpha_n: float = 0
    """Logged outcomes behind alpha (0 = none)."""


NO_CALIBRATION = PairCalibration(alpha=1, beta_s=0, n=0)

_BUCKETS: tuple[TimeBucket, ...] = ("weekday-peak", "weekday-offpeak", "weekend")


def pair_key_prefix(snapshot: TimetableSnapshot, from_idx: int, to_idx: int) -> str:
    """``complexId|fromPlatformId|toPlatformId|`` (append the bucket)."""
    from_ = snapshot.platforms[from_idx]
    to = snapshot.platforms[to_idx]
    complex_ = snapshot.complexes[from_.complex_idx]
    return f"{complex_.id}|{from_.id}|{to.id}|"


def pair_calibration(
    snapshot: TimetableSnapshot,
    calibration: CalibrationState,
    profile_id: ProfileId,
    from_idx: int,
    to_idx: int,
    at: float,
) -> PairCalibration:
    personal = calibration.personal.get(profile_id)
    pair = calibration.pairs.get(pair_key_prefix(snapshot, from_idx, to_idx) + time_bucket(at))
    return PairCalibration(
        alpha=1 if personal is None else personal.alpha,
        beta_s=0 if pair is None else pair.beta_s,
        n=0 if pair is None else pair.n,
        alpha_n=0 if personal is None else personal.n,
    )


def pair_outcomes(
    snapshot: TimetableSnapshot, calibration: CalibrationState, from_idx: int, to_idx: int
) -> float:
    """Logged outcomes for a platform pair over all time buckets (risk rule R3)."""
    prefix = pair_key_prefix(snapshot, from_idx, to_idx)
    total: float = 0
    for bucket in _BUCKETS:
        entry = calibration.pairs.get(prefix + bucket)
        total = total + (0 if entry is None else entry.n)
    return total


def calibrated_pairs(snapshot: TimetableSnapshot, calibration: CalibrationState) -> frozenset[int]:
    """Platform pairs (``from × platformCount + to``) with a calibration entry in some time bucket:
    only for these does the walking time depend on the time of day."""
    by_id = {p.id: i for i, p in enumerate(snapshot.platforms)}
    pairs: set[int] = set()
    for key in calibration.pairs:
        parts = key.split("|")
        from_ = by_id.get(parts[1]) if len(parts) > 1 else None
        to = by_id.get(parts[2]) if len(parts) > 2 else None
        if from_ is not None and to is not None:
            pairs.add(from_ * len(snapshot.platforms) + to)
    return frozenset(pairs)
