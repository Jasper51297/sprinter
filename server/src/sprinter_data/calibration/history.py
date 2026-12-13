"""Your history per platform pair: how often you made it, and how your time compared with the
model's (P1-11).

Every outcome counts, whether or not the fit used it (a reset or the switch never hides your
history). An outcome is counted under the pair the fit attributes it to (after a live platform
change, the platform walked to); one the fit could not interpret, under its logged pair.

**Compared with the model** is the median, over the outcomes with seconds noted, of the movement
you needed minus the uncalibrated model's movement, W − M (``observe.py``): the time on your feet
from getting off to the doors, minus the model's estimate of the same (margins excluded). Negative
means you were faster than the model.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np

from sprinter_contracts.common import Outcome
from sprinter_contracts.outcome import OutcomeRecord

from .observe import Observation


@dataclass(frozen=True, slots=True)
class PairHistory:
    complex_id: str
    from_platform_id: str
    to_platform_id: str
    outcomes: int
    room: int
    just: int
    missed: int
    timed: int
    """Outcomes with seconds noted, the ones the comparison uses."""
    median_vs_model_s: float | None
    """Median of W − M over the timed outcomes; None without any."""
    last_at: int
    differences: tuple[float, ...]
    """W − M of each timed outcome, in ascending order."""


@dataclass
class _Tally:
    room: int = 0
    just: int = 0
    missed: int = 0
    last_at: int = 0

    def __post_init__(self) -> None:
        self.differences: list[float] = []


def pair_history(
    records: Iterable[OutcomeRecord], observations: Iterable[Observation]
) -> list[PairHistory]:
    """One entry per pair, ordered by station, from-platform and to-platform id."""
    by_id = {o.record_id: o for o in observations}
    tallies: dict[tuple[str, str, str], _Tally] = {}
    for record in records:
        seen = by_id.get(record.id)
        t = record.transfer
        key = (
            (t.complex_id, t.from_platform_id, t.to_platform_id)
            if seen is None
            else (seen.complex_id, seen.from_platform_id, seen.to_platform_id)
        )
        tally = tallies.setdefault(key, _Tally())
        if record.outcome == Outcome.ROOM:
            tally.room += 1
        elif record.outcome == Outcome.JUST:
            tally.just += 1
        else:
            tally.missed += 1
        tally.last_at = max(tally.last_at, record.at)
        observed = None if seen is None else seen.observed_movement_s
        if seen is not None and observed is not None:
            tally.differences.append(observed - seen.movement_s)
    out: list[PairHistory] = []
    for (complex_id, from_id, to_id), tally in sorted(tallies.items()):
        diffs = sorted(tally.differences)
        out.append(
            PairHistory(
                complex_id=complex_id,
                from_platform_id=from_id,
                to_platform_id=to_id,
                outcomes=tally.room + tally.just + tally.missed,
                room=tally.room,
                just=tally.just,
                missed=tally.missed,
                timed=len(diffs),
                median_vs_model_s=float(np.median(diffs)) if diffs else None,
                last_at=tally.last_at,
                differences=tuple(diffs),
            )
        )
    return out
