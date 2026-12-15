"""The personal transfer model (pass 2), docs/transfer-model.md:

    t_needed = alight + movement' + gates + doorLead + reserve
    movement  = onPlatform + path            (walking on the platforms, the fastest path)
    movement' = max(0, α × movement + β)     (calibration; zero correction without it)

doorLead counts only when the profile respects the whistle (decision M11). Calibration only
rescales the movement and never makes it negative. Where β depends on the time of day, the
model is FIFO-consistent: ready = min over start ≥ arrival of (start + walk(start)).

With the trains' positions (``TransferContext.vehicles``, decision D30) onPlatform runs from
your coach's door to the path and from the path to the onward train's door, and the estimate
says which coach it assumes.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Protocol

from ..jsmath import js_round, num_str
from ..lru import Lru
from ..time_ams import format_local_time, next_bucket_mark, time_bucket
from ..types import (
    Assumption,
    CalibrationState,
    LearnedCorrection,
    Mode,
    PositionSource,
    TextParam,
    TimetableSnapshot,
    TransferBreakdown,
    TransferContext,
    TransferEstimate,
)
from .calibration import NO_CALIBRATION, PairCalibration, calibrated_pairs, pair_calibration
from .constants import (
    BEST_DOOR_ASSUMPTION,
    CALIBRATION_SHRINK_N,
    GATES_ASSUMPTION,
    HEURISTIC_ASSUMPTION,
    LIFT_ASSUMPTION,
    SIGMA_BY_GEOMETRY_S,
    STOP_BOARD_SIGMA_M,
)
from .modes import door_lead_s, gates_s, trip_modes_of
from .paths import DoorChoice, PathCatalog, SelectedPath
from .vehicle import position_trusted


class TransferModel(Protocol):
    kind: str

    def estimate(self, ctx: TransferContext) -> TransferEstimate | None: ...


class FastTransferModel(TransferModel, Protocol):
    def needed_seconds(self, ctx: TransferContext) -> float | None:
        """Equal to ``estimate(ctx).seconds`` (None when no estimate), without the breakdown."""
        ...


def sigma_s(
    selected: SelectedPath, calibration: PairCalibration, flat_pace_mps: float | None = None
) -> float:
    """σ of an estimate: by geometry source, shrinking with logged outcomes for the pair; then
    ``STOP_BOARD_SIGMA_M`` at ``flat_pace_mps`` added (in quadrature) per side whose train
    position comes from the stop boards. Where a train stops does not depend on the pair, so the
    outcomes do not shrink that term."""
    shrunk = SIGMA_BY_GEOMETRY_S[str(selected.path.geometry)] / math.sqrt(
        1 + calibration.n / CALIBRATION_SHRINK_N
    )
    boards = sum(
        1
        for side in (selected.inbound, selected.onward)
        if side is not None and side.train.source == "stop-board"
    )
    if boards == 0 or flat_pace_mps is None:
        return shrunk
    return math.sqrt(shrunk**2 + boards * (STOP_BOARD_SIGMA_M / flat_pace_mps) ** 2)


_SOURCE_TEXT = {
    "ns": "the train's position is from NS",
    "stop-board": "the train's position is estimated from the stop boards (OpenStreetMap)",
}


def coach_assumption(choice: DoorChoice) -> Assumption:
    """Which coach of the inbound train the estimate assumes you ride in (decision D30)."""
    door, train = choice.door, choice.train
    unit = "" if door.unit is None else f" (unit {door.unit} of {train.units})"
    return Assumption(
        "coach",
        {
            "coach": door.coach,
            "coaches": train.coaches,
            "unit": door.unit,
            "units": train.units,
            "source": train.source,
        },
        f"assumes you ride in coach {door.coach} of {train.coaches}, counted from the front"
        f"{unit}, and leave by its door nearest the path; {_SOURCE_TEXT[train.source]}",
    )


def onward_door_assumption(
    choice: DoorChoice, unit: int | None, coach: int | None = None
) -> Assumption:
    """Where the estimate assumes you board the onward train (decision D30): at the door
    nearest the path, of the unit or the coach the next change needs when it needs one."""
    train = choice.train
    if unit is not None:
        which = (
            f" of unit {unit} of {train.units} (counted from the front), which your next "
            "change needs"
        )
    elif coach is not None:
        which = f" of coach {coach} (counted from the front), which your next change needs"
    else:
        which = ""
    return Assumption(
        "onward-door",
        {"source": train.source, "unit": unit, "units": train.units, "coach": coach},
        f"assumes you board the onward train at its door nearest the path{which}; "
        f"{_SOURCE_TEXT[train.source]}",
    )


def _outcome_count(n: float) -> float:
    """An age-weighted count of outcomes as shown: one decimal below 10, whole from there."""
    return js_round(n * 10) / 10 if n < 10 else js_round(n)


def _outcomes(n: float) -> str:
    return num_str(_outcome_count(n))


def learned_assumption(learned: LearnedCorrection, bucket: str) -> Assumption:
    """The honesty line of a calibrated estimate (CLAUDE.md rule 8): what was learned, from how
    many of your outcomes; ``bucket`` is the time bucket of the pair's correction."""
    speed = js_round(learned.speed_factor * 100) / 100
    params: dict[str, TextParam] = {
        "speedFactor": speed,
        "speedOutcomes": _outcome_count(learned.speed_outcomes),
    }
    text = (
        "includes a correction learned from your logged outcomes: speed ×"
        f"{num_str(speed)} (from {_outcomes(learned.speed_outcomes)} outcomes)"
    )
    if learned.pair_outcomes <= 0:
        return Assumption("learned.speed", params, text)
    beta = js_round(learned.pair_correction_s)
    params |= {
        "pairCorrectionS": beta,
        "pairOutcomes": _outcome_count(learned.pair_outcomes),
        "bucket": bucket,
    }
    text += (
        f"; this platform pair at this time of day {'+' if beta >= 0 else '−'}"
        f"{num_str(abs(beta))} s (from {_outcomes(learned.pair_outcomes)} outcomes)"
    )
    return Assumption("learned.speed-and-pair", params, text)


def calibration_for(
    snapshot: TimetableSnapshot, calibration: CalibrationState | None, ctx: TransferContext
) -> PairCalibration:
    if calibration is None:
        return NO_CALIBRATION
    return pair_calibration(
        snapshot,
        calibration,
        ctx.profile.id,
        ctx.from_platform_idx,
        ctx.to_platform_idx,
        ctx.at,
    )


@dataclass(frozen=True, slots=True)
class _Start:
    wait_s: float
    calibrated: float
    cal: PairCalibration


@dataclass(frozen=True, slots=True)
class _Parts:
    selected: SelectedPath
    cal: PairCalibration
    wait_s: float
    door_lead: float
    gates: float
    fixed: float
    calibration_s: float
    seconds: float


class PersonalModel:
    """The personal model; also knows the flat pace that would use up the available time."""

    kind = "aggressive"

    def __init__(
        self,
        snapshot: TimetableSnapshot,
        catalog: PathCatalog,
        calibration: CalibrationState | None = None,
    ) -> None:
        self.snapshot = snapshot
        self.catalog = catalog
        self.calibration = calibration
        self._trip_modes = trip_modes_of(snapshot)
        self.timed: frozenset[int] = (
            frozenset() if calibration is None else calibrated_pairs(snapshot, calibration)
        )
        self._platform_count = len(snapshot.platforms)
        self._alphas: Lru[str, PairCalibration] = Lru()

    # -- pieces ------------------------------------------------------------------------------

    def mode_of(self, trip: int, platform: int) -> Mode:
        if 0 <= trip < len(self._trip_modes):
            return self._trip_modes[trip]
        return str(self.snapshot.platforms[platform].mode)

    def door_lead_of(self, ctx: TransferContext, out_mode: Mode) -> float:
        """The operator's door-close lead, when the profile respects it (decision M11)."""
        return (
            door_lead_s(self.snapshot.modes, out_mode) if ctx.profile.respect_door_close_lead else 0
        )

    def gates_of(self, ctx: TransferContext, out_mode: Mode) -> float:
        return gates_s(self.mode_of(ctx.inbound_trip_idx, ctx.from_platform_idx), out_mode)

    @staticmethod
    def calibrated_of(movement: float, cal: PairCalibration) -> float:
        """Movement after calibration: rescaled, never below zero."""
        return max(0, cal.alpha * movement + cal.beta_s)

    def alpha_only(self, ctx: TransferContext) -> PairCalibration:
        cal = self._alphas.get(ctx.profile.id)
        if cal is None:
            personal = (
                None if self.calibration is None else self.calibration.personal.get(ctx.profile.id)
            )
            cal = PairCalibration(
                alpha=1 if personal is None else personal.alpha,
                beta_s=0,
                n=0,
                alpha_n=0 if personal is None else personal.n,
            )
            self._alphas.put(ctx.profile.id, cal)
        return cal

    def calibration_at(self, ctx: TransferContext, at: float) -> PairCalibration:
        # Only called for timed pairs, which exist only when calibration does.
        assert self.calibration is not None
        return pair_calibration(
            self.snapshot,
            self.calibration,
            ctx.profile.id,
            ctx.from_platform_idx,
            ctx.to_platform_idx,
            at,
        )

    def best_start(self, ctx: TransferContext, movement: float) -> _Start:
        """When to start walking: at once, or at a coming bucket mark if that is sooner ready."""
        if (ctx.from_platform_idx * self._platform_count + ctx.to_platform_idx) not in self.timed:
            # No entry for this pair: only the profile's α applies, the same at every time.
            cal = self.alpha_only(ctx)
            return _Start(0, self.calibrated_of(movement, cal), cal)
        cal = self.calibration_at(ctx, ctx.at)
        best = _Start(0, self.calibrated_of(movement, cal), cal)
        t = next_bucket_mark(ctx.at)
        while t - ctx.at < best.wait_s + best.calibrated:
            c = self.calibration_at(ctx, t)
            walk = self.calibrated_of(movement, c)
            if t - ctx.at + walk < best.wait_s + best.calibrated:
                best = _Start(t - ctx.at, walk, c)
            t = next_bucket_mark(t)
        return best

    def parts(self, ctx: TransferContext) -> _Parts | None:
        selected = self.catalog.select(
            ctx.from_platform_idx, ctx.to_platform_idx, ctx.profile, ctx.vehicles
        )
        if selected is None:
            return None
        movement = selected.on_platform_s + selected.horizontal_s + selected.vertical_s
        start = self.best_start(ctx, movement)
        out_mode = self.mode_of(ctx.onward_trip_idx, ctx.to_platform_idx)
        door_lead = self.door_lead_of(ctx, out_mode)
        gates = self.gates_of(ctx, out_mode)
        # Fixed terms: never reduced by calibration (CLAUDE.md rule 7).
        fixed = ctx.profile.alight_s + gates + door_lead + ctx.profile.personal_reserve_s
        return _Parts(
            selected=selected,
            cal=start.cal,
            wait_s=start.wait_s,
            door_lead=door_lead,
            gates=gates,
            fixed=fixed,
            # The calibration term includes any wait for a quicker walk.
            calibration_s=start.wait_s + start.calibrated - movement,
            seconds=fixed + start.wait_s + start.calibrated,
        )

    # -- the model ---------------------------------------------------------------------------

    def needed_seconds(self, ctx: TransferContext) -> float | None:
        """Same number as ``parts(ctx).seconds``, without building anything."""
        selected = self.catalog.select(
            ctx.from_platform_idx, ctx.to_platform_idx, ctx.profile, ctx.vehicles
        )
        if selected is None:
            return None
        movement = selected.on_platform_s + selected.horizontal_s + selected.vertical_s
        out_mode = self.mode_of(ctx.onward_trip_idx, ctx.to_platform_idx)
        fixed = (
            ctx.profile.alight_s
            + self.gates_of(ctx, out_mode)
            + self.door_lead_of(ctx, out_mode)
            + ctx.profile.personal_reserve_s
        )
        if self.calibration is None:
            return fixed + movement
        start = self.best_start(ctx, movement)
        return fixed + start.wait_s + start.calibrated

    def unvalidated_positions(self, ctx: TransferContext) -> tuple[PositionSource, ...]:
        """The sources of the train positions this estimate uses that do not give a known risk
        (``position_trusted``), each once; empty without ``ctx.vehicles``."""
        if ctx.vehicles is None:
            return ()
        selected = self.catalog.select(
            ctx.from_platform_idx, ctx.to_platform_idx, ctx.profile, ctx.vehicles
        )
        if selected is None:
            return ()
        sources: list[PositionSource] = []
        for side in (selected.inbound, selected.onward):
            if side is not None and not position_trusted(side.train):
                if side.train.source not in sources:
                    sources.append(side.train.source)
        return tuple(sources)

    def required_pace_mps(self, ctx: TransferContext, available_s: float) -> float | None:
        p = self.parts(ctx)
        if p is None:
            return None
        # Solve fixed + wait + α × (flatMetres / v + vertical) + β = available for v.
        flat_m = p.selected.on_platform_m + p.selected.path.horizontal_m
        budget = available_s - p.fixed - p.wait_s
        denominator = budget - p.cal.beta_s - p.cal.alpha * p.selected.vertical_s
        if flat_m > 0 and budget >= 0 and denominator > 0:
            return (p.cal.alpha * flat_m) / denominator
        return None

    def estimate(self, ctx: TransferContext) -> TransferEstimate | None:
        p = self.parts(ctx)
        if p is None:
            return None
        selected, cal = p.selected, p.cal
        assumptions = [
            BEST_DOOR_ASSUMPTION if selected.inbound is None else coach_assumption(selected.inbound)
        ]
        if selected.onward is not None:
            assumptions.append(
                onward_door_assumption(selected.onward, selected.onward_unit, selected.onward_coach)
            )
        if selected.path.geometry == "heuristic":
            assumptions.append(HEURISTIC_ASSUMPTION)
        if selected.path.lifts > 0:
            assumptions.append(LIFT_ASSUMPTION)
        if p.gates > 0:
            assumptions.append(GATES_ASSUMPTION)
        learned = (
            LearnedCorrection(
                speed_factor=cal.alpha,
                speed_outcomes=cal.alpha_n,
                pair_correction_s=cal.beta_s,
                pair_outcomes=cal.n,
            )
            if cal.alpha != 1 or cal.n > 0
            else None
        )
        if learned is not None:
            assumptions.append(learned_assumption(learned, time_bucket(ctx.at + p.wait_s)))
        if p.wait_s > 0:
            wait = js_round(p.wait_s)
            until = ctx.at + p.wait_s
            assumptions.append(
                Assumption(
                    "calibration-wait",
                    {"waitS": wait, "until": until},
                    f"includes {num_str(wait)} s waiting until {format_local_time(until)}: "
                    "your logged walk here is quicker from then (counted in the correction)",
                )
            )
        return TransferEstimate(
            seconds=p.seconds,
            sigma_s=sigma_s(selected, cal, ctx.profile.flat_pace_mps),
            breakdown=TransferBreakdown(
                alight=ctx.profile.alight_s,
                on_platform=selected.on_platform_s,
                horizontal=selected.horizontal_s,
                vertical=selected.vertical_s,
                gates=p.gates,
                door_lead=p.door_lead,
                reserve=ctx.profile.personal_reserve_s,
                calibration=p.calibration_s,
            ),
            path=selected.path,
            geometry=str(selected.path.geometry),
            assumptions=tuple(assumptions),
            safety_flags=tuple(str(f) for f in selected.path.safety_flags),
            learned=learned,
        )
