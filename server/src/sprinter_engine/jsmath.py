"""Rounding and number formatting for the numbers inside the engine's texts and keys.

The two functions decide how numbers appear in the texts the engine returns (explanations, risk
drivers) and in the verification report, so changing either changes that output:

- ``js_round``: the nearest integer, with halves rounded towards +infinity (``2.5`` gives 3,
  ``-2.5`` gives -2). Python's ``round`` rounds halves to even.
- ``num_str``: the shortest decimal that reads back as the same float, without a trailing
  ``.0`` (``180.0`` gives ``"180"``); positional for magnitudes from 1e-6 up to 1e21, exponent
  form outside that range (``"1e+21"``, ``"1.5e-7"``); ``"NaN"``, ``"Infinity"`` and
  ``"-Infinity"`` for non-finite values. This is the algorithm of ECMAScript's
  ``Number::toString``.
"""

from __future__ import annotations

import math
from decimal import Decimal


def js_round(x: float) -> int:
    """The nearest integer; halves round towards +infinity."""
    r = math.floor(x)
    return int(r + 1) if x - r >= 0.5 else int(r)


def num_str(x: float) -> str:
    """The shortest decimal string for ``x`` (see the module docstring), including NaN and
    ±Infinity."""
    if isinstance(x, int) and not isinstance(x, bool):
        return str(x)
    if math.isnan(x):
        return "NaN"
    if math.isinf(x):
        return "Infinity" if x > 0 else "-Infinity"
    if x == 0:
        return "0"
    sign = "-" if x < 0 else ""
    digits_t = Decimal(repr(abs(x))).normalize().as_tuple()
    digits = "".join(str(d) for d in digits_t.digits)
    k = len(digits)
    n = int(digits_t.exponent) + k  # value = 0.digits × 10^n
    if k <= n <= 21:
        return sign + digits + "0" * (n - k)
    if 0 < n <= 21:
        return sign + digits[:n] + "." + digits[n:]
    if -6 < n <= 0:
        return sign + "0." + "0" * (-n) + digits
    e = n - 1
    mantissa = digits[0] + ("." + digits[1:] if k > 1 else "")
    return f"{sign}{mantissa}e{'+' if e >= 0 else '-'}{abs(e)}"
