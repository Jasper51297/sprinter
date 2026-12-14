"""The conservative model (pass 1 and every fallback): the change time NS-style rules require.

1. Official change rules for this platform pair, most specific first (rules.py).
2. rail → rail: the complex's NS standard change time when known, else ModeConfig rail.
3. Same other mode: that mode's conservative time; across modes, or for a mode the
   configuration does not list: cross_mode_change_s.

NS change times already include boarding, so no door lead is added: the whole value is reported
as ``breakdown.reserve``. The path reported is the physical path the personal model would use
(for display and for the risk model's geometry check); it does not change ``seconds``.
"""

from __future__ import annotations

from ..types import (
    Assumption,
    CalibrationState,
    Mode,
    TimetableSnapshot,
    TransferBreakdown,
    TransferContext,
    TransferEstimate,
)
from .modes import default_change_s, describe_default_change, trip_mode, trip_modes_of
from .paths import PathCatalog, SelectedPath
from .personal import calibration_for, sigma_s
from .rules import ChangeRuleIndex, describe_rule


class ConservativeModel:
    kind = "conservative"

    def __init__(
        self,
        snapshot: TimetableSnapshot,
        catalog: PathCatalog,
        rules: ChangeRuleIndex,
        calibration: CalibrationState | None = None,
    ) -> None:
        self.snapshot = snapshot
        self.catalog = catalog
        self.rules = rules
        self.calibration = calibration
        self._trip_modes = trip_modes_of(snapshot)

    def _mode_of(self, trip: int, platform: int) -> Mode:
        if 0 <= trip < len(self._trip_modes):
            return self._trip_modes[trip]
        return str(self.snapshot.platforms[platform].mode)

    def needed_seconds(self, ctx: TransferContext) -> float | None:
        """The decision without words (hot path): seconds, or None when a rule forbids the
        change or the platforms are not in one complex."""
        platforms = self.snapshot.platforms
        if not (
            0 <= ctx.from_platform_idx < len(platforms)
            and 0 <= ctx.to_platform_idx < len(platforms)
        ):
            return None
        from_ = platforms[ctx.from_platform_idx]
        to = platforms[ctx.to_platform_idx]
        if from_.complex_idx != to.complex_idx:
            return None
        outcome = self.rules.lookup(
            ctx.from_platform_idx, ctx.to_platform_idx, ctx.inbound_trip_idx, ctx.onward_trip_idx
        )
        if outcome.kind != "none":
            return None if outcome.kind == "forbidden" else outcome.seconds
        return default_change_s(
            self.snapshot.modes,
            self.snapshot.complexes[from_.complex_idx],
            self._mode_of(ctx.inbound_trip_idx, ctx.from_platform_idx),
            self._mode_of(ctx.onward_trip_idx, ctx.to_platform_idx),
        )

    def estimate(self, ctx: TransferContext) -> TransferEstimate | None:
        s = self.needed_seconds(ctx)
        if s is None:
            return None
        selected = self.catalog.select(ctx.from_platform_idx, ctx.to_platform_idx, ctx.profile)
        assert selected is not None  # same complex: geometry always exists
        outcome = self.rules.lookup(
            ctx.from_platform_idx, ctx.to_platform_idx, ctx.inbound_trip_idx, ctx.onward_trip_idx
        )
        if outcome.kind == "seconds" and outcome.rule is not None:
            why = describe_rule(outcome.rule, outcome.seconds)
        else:
            why = describe_default_change(
                self.snapshot.modes,
                self.snapshot.complexes[selected.pair.complex_idx],
                trip_mode(self.snapshot, ctx.inbound_trip_idx, ctx.from_platform_idx),
                trip_mode(self.snapshot, ctx.onward_trip_idx, ctx.to_platform_idx),
            )
        return _conservative_estimate(
            selected,
            s,
            why,
            sigma_s(selected, calibration_for(self.snapshot, self.calibration, ctx)),
        )


def _conservative_estimate(
    selected: SelectedPath, seconds: float, why: Assumption, sigma: float
) -> TransferEstimate:
    return TransferEstimate(
        seconds=seconds,
        sigma_s=sigma,
        breakdown=TransferBreakdown(
            alight=0,
            on_platform=0,
            horizontal=0,
            vertical=0,
            gates=0,
            door_lead=0,
            reserve=seconds,
            calibration=0,
        ),
        path=selected.path,
        geometry=str(selected.path.geometry),
        assumptions=(why,),
        safety_flags=tuple(str(f) for f in selected.path.safety_flags),
    )
