"""The calibration's bounds (decision M14, plus a data-quality guard on β).

The fit clips every speed factor and correction to them, and the outcomes it accepts are bounded
relative to them (``observe.py``).
"""

from __future__ import annotations

from typing import Final

ALPHA_MIN: Final = 0.7
ALPHA_MAX: Final = 1.4
"""Decision M14: the speed factor's range."""
BETA_MIN_S: Final = -30.0
"""Decision M14: a pair's correction removes at most 30 s."""
BETA_MAX_S: Final = 180.0
"""Data-quality bound: a pair's correction adds at most 3 minutes."""
