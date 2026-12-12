"""Compare the two engines' JSON answers: exactly, except the chance of making it (1e-9)."""

from __future__ import annotations

from typing import Any

P_MAKE_TOLERANCE = 1e-9


def differences(ts: Any, py: Any, path: str = "$") -> list[str]:
    """Every place where the answers differ (empty when they agree)."""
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
        if path.endswith(".pMake"):
            return [] if abs(ts - py) <= P_MAKE_TOLERANCE else [f"{path}: {ts!r} vs {py!r}"]
        return [] if ts == py else [f"{path}: {ts!r} vs {py!r}"]
    return [] if ts == py and type(ts) is type(py) else [f"{path}: {ts!r} vs {py!r}"]
