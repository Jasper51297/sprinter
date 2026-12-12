"""Rounding and number formatting with JavaScript semantics.

The engine's results, including the numbers inside its texts, must match ``web/engine`` exactly
while that engine is the parity reference (``make engine-parity``). Two functions provide the
behaviour that differs from Python's built-ins:

- ``js_round``: ``Math.round`` rounds halves towards +infinity (Python's ``round`` rounds halves
  to even).
- ``num_str``: ``String(x)`` for a number (Python prints ``180.0`` where JavaScript prints
  ``180``, and uses other exponent rules).
"""

from __future__ import annotations

import math
from decimal import Decimal


def js_round(x: float) -> int:
    """Math.round: the nearest integer, halves towards +infinity."""
    r = math.floor(x)
    return int(r + 1) if x - r >= 0.5 else int(r)


def num_str(x: float) -> str:
    """Number.prototype.toString() (ECMAScript Number::toString), including NaN and ±Infinity."""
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
