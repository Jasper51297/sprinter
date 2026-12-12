"""Compare the two engines' JSON answers.

- Discrete values are compared exactly: strings (all texts), booleans, null, list lengths and
  order, object keys, and every number that is whole on either side (times in seconds, indices,
  counts, bands).
- Other numbers may differ by a relative 1e-12 (or 1e-12 absolute near zero): V8 and CPython use
  different libm implementations, whose exp, sin, cos and asin can differ in the last bit or
  two (erfc, computed from exp on both sides, inherits that). A ulp difference that changes any
  discrete value is still reported, because that value is compared exactly.
- ``pMake`` (any key of that name) may differ by 1e-9 absolute, whole or not.
"""

from __future__ import annotations

from typing import Any

P_MAKE_TOLERANCE = 1e-9
RELATIVE_TOLERANCE = 1e-12
ABSOLUTE_TOLERANCE = 1e-12


def _whole(x: int | float) -> bool:
    return isinstance(x, int) or x.is_integer()


def _numbers_differ(path: str, ts: int | float, py: int | float) -> bool:
    if path.endswith(".pMake"):
        return abs(ts - py) > P_MAKE_TOLERANCE
    if _whole(ts) or _whole(py):
        return ts != py
    scale = max(abs(ts), abs(py))
    return abs(ts - py) > max(RELATIVE_TOLERANCE * scale, ABSOLUTE_TOLERANCE)


def differences(ts: Any, py: Any, path: str = "$") -> list[str]:
    """Every place where the TypeScript answer ``ts`` and the Python answer ``py`` differ, one
    line each, starting with its JSON path (empty when they agree)."""
    if isinstance(ts, dict) and isinstance(py, dict):
        out: list[str] = []
        for key in sorted(set(ts) | set(py)):
            if key not in ts or key not in py:
                out.append(f"{path}.{key}: only in {'TypeScript' if key in ts else 'Python'}")
            else:
                out.extend(differences(ts[key], py[key], f"{path}.{key}"))
        return out
    if isinstance(ts, list) and isinstance(py, list):
        if len(ts) != len(py):
            return [f"{path}: {len(ts)} items in TypeScript, {len(py)} in Python"]
        out = []
        for i, (a, b) in enumerate(zip(ts, py, strict=True)):
            out.extend(differences(a, b, f"{path}[{i}]"))
        return out
    numbers = (int, float)
    if (
        isinstance(ts, numbers)
        and isinstance(py, numbers)
        and not isinstance(ts, bool)
        and not isinstance(py, bool)
    ):
        return [f"{path}: {ts!r} vs {py!r}"] if _numbers_differ(path, ts, py) else []
    return [] if ts == py and type(ts) is type(py) else [f"{path}: {ts!r} vs {py!r}"]
