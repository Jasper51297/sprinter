"""The standard normal distribution on numpy arrays, for the calibration fit.

``log_cdf`` uses the Chebyshev fit of erfc from Numerical Recipes (the engine's
``sprinter_engine.risk.normal``, fractional error below 1.2e-7) in log form, so it stays finite
far into the tails where the CDF itself underflows. The truncated means are what the fit's
E-step needs: the expected value of a standard normal variable given that it lies below, above
or between bounds.
"""

from __future__ import annotations

import math

import numpy as np
import numpy.typing as npt

F64 = npt.NDArray[np.float64]

_LOG_HALF = math.log(0.5)
_LOG_SQRT_2PI = 0.5 * math.log(2 * math.pi)


def _log_erfc_nonneg(x: F64) -> F64:
    """log erfc(x) for x ≥ 0, without underflow."""
    t = 1 / (1 + 0.5 * x)
    poly = -1.26551223 + t * (
        1.00002368
        + t
        * (
            0.37409196
            + t
            * (
                0.09678418
                + t
                * (
                    -0.18628806
                    + t
                    * (
                        0.27886807
                        + t * (-1.13520398 + t * (1.48851587 + t * (-0.82215223 + t * 0.17087277)))
                    )
                )
            )
        )
    )
    return np.log(t) - x * x + poly


def log_cdf(z: F64) -> F64:
    """log Φ(z), finite for every finite z."""
    z = np.asarray(z, dtype=np.float64)
    out = np.empty_like(z)
    neg = z < 0
    out[neg] = _LOG_HALF + _log_erfc_nonneg(-z[neg] / math.sqrt(2))
    pos = ~neg
    out[pos] = np.log1p(-0.5 * np.exp(_log_erfc_nonneg(z[pos] / math.sqrt(2))))
    return out


def log_pdf(z: F64) -> F64:
    return -0.5 * z * z - _LOG_SQRT_2PI


def mills(z: F64) -> F64:
    """φ(z) / Φ(z): the mean shift of a standard normal truncated to (-∞, z] is −mills(z)."""
    return np.exp(log_pdf(z) - log_cdf(z))


def cdf(z: F64) -> F64:
    return np.exp(log_cdf(z))


def mean_below(z: F64) -> F64:
    """E[Z | Z ≤ z] for a standard normal Z."""
    return -mills(z)


def mean_above(z: F64) -> F64:
    """E[Z | Z ≥ z] for a standard normal Z."""
    return mills(-z)


def mean_between(a: F64, b: F64) -> F64:
    """E[Z | a ≤ Z ≤ b] for a standard normal Z and a ≤ b (both finite)."""
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    # Mirror intervals in the right tail onto the left one, where the log form is stable.
    flip = a > 0
    lo = np.where(flip, -b, a)
    hi = np.where(flip, -a, b)
    out = np.empty_like(lo)
    narrow = hi - lo < 1e-9
    out[narrow] = 0.5 * (lo[narrow] + hi[narrow])
    left = ~narrow & (hi <= 0)
    if left.any():
        # Divide by Φ(hi): (φ(lo) − φ(hi)) / (Φ(hi) − Φ(lo)) = (mills(lo)·r − mills(hi)) / (1 − r)
        # with r = Φ(lo) / Φ(hi).
        r = np.exp(log_cdf(lo[left]) - log_cdf(hi[left]))
        out[left] = (mills(lo[left]) * r - mills(hi[left])) / (1 - r)
    middle = ~narrow & (hi > 0)
    if middle.any():
        # lo ≤ 0 < hi: the interval holds the centre, so Φ(hi) − Φ(lo) is not small.
        l_, h_ = lo[middle], hi[middle]
        mass = cdf(h_) - cdf(l_)
        out[middle] = (np.exp(log_pdf(l_)) - np.exp(log_pdf(h_))) / mass
    return np.where(flip, -out, out)


def log_mass_between(a: F64, b: F64) -> F64:
    """log P(a ≤ Z ≤ b) for a standard normal Z and a < b (both finite), without underflow."""
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    flip = a > 0  # mirror right-tail intervals onto the left
    lo = np.where(flip, -b, a)
    hi = np.where(flip, -a, b)
    out = np.empty_like(lo)
    left = hi <= 0
    if left.any():
        # Φ(hi) − Φ(lo) = Φ(hi) (1 − Φ(lo) / Φ(hi))
        log_hi = log_cdf(hi[left])
        ratio = np.exp(log_cdf(lo[left]) - log_hi)
        out[left] = log_hi + np.log1p(-np.minimum(ratio, 1 - 1e-16))
    middle = ~left
    if middle.any():
        # lo ≤ 0 < hi: the interval holds the centre, so the mass is not small.
        out[middle] = np.log(np.maximum(cdf(hi[middle]) - cdf(lo[middle]), 1e-300))
    return out
