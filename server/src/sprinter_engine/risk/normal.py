"""The standard normal distribution, computed purely (no libraries).

erfc uses the Chebyshev fit of Numerical Recipes ("erfcc"), whose fractional error is below
1.2e-7 everywhere: far below anything the risk model can resolve. Same formula and evaluation
order as ``web/engine/src/risk/normal.ts``.
"""

from __future__ import annotations

import math


def erfc(x: float) -> float:
    """Complementary error function."""
    z = abs(x)
    t = 1 / (1 + 0.5 * z)
    r = t * math.exp(
        -z * z
        - 1.26551223
        + t
        * (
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
                            + t
                            * (-1.13520398 + t * (1.48851587 + t * (-0.82215223 + t * 0.17087277)))
                        )
                    )
                )
            )
        )
    )
    return r if x >= 0 else 2 - r


def normal_cdf(x: float) -> float:
    """P(Z ≤ x) for a standard normal Z."""
    return 0.5 * erfc(-x / math.sqrt(2))
