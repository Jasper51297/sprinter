"""The conservative model (pass 1 and every fallback): the change time NS-style rules require.

1. Official change rules for this platform pair, most specific first (rules.py).
2. rail → rail at a station with an NS standard change time: that time.
3. Otherwise the mode's conservative time (rail, metro, tram, bus), or cross_mode_change_s across
   modes or for a mode the configuration does not list; but never less than what
   ``FLOOR_PROFILE`` (the default relaxed profile, keeping the whistle) needs for this platform
   pair with the personal model, without calibration and from the best door (decision M18).

NS change times already include boarding, so no door lead is added: the whole value is reported
as ``breakdown.reserve``. The path reported is the physical path the personal model would use
(for display and for the risk model's geometry check); it does not change ``seconds``.
"""

from __future__ import annotations

from dataclasses import replace

from ..jsmath import js_round, num_str
from ..profiles import DEFAULT_PROFILES
from ..types import (
    Assumption,
    CalibrationState,
    Complex,
    MobilityProfile,
    Mode,
    TimetableSnapshot,
    TransferBreakdown,
    TransferContext,
    TransferEstimate,
)
from .modes import (
    default_change_s,
    describe_default_change,
    door_lead_s,
    gates_s,
    trip_mode,
    trip_modes_of,
    uses_station_time,
)
from .paths import PathCatalog, SelectedPath
from .personal import calibration_for, sigma_s
from .rules import ChangeRuleIndex, describe_rule

FLOOR_PROFILE: MobilityProfile = replace(DEFAULT_PROFILES["relaxed"], respect_door_close_lead=True)
"""Decision M18: the profile whose personal estimate is the least a default change time may be
(the default relaxed profile, counting the operator's door-close lead as pass 1 always does)."""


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
        return self.default_s(
            self.snapshot.complexes[from_.complex_idx],
            ctx.from_platform_idx,
            ctx.to_platform_idx,
            self._mode_of(ctx.inbound_trip_idx, ctx.from_platform_idx),
            self._mode_of(ctx.onward_trip_idx, ctx.to_platform_idx),
        )

    def floor_s(self, from_idx: int, to_idx: int, in_mode: Mode, out_mode: Mode) -> float:
        """Decision M18: what ``FLOOR_PROFILE`` needs for this change of one complex: getting
        off, the walk from the best door, the ticket gates, the onward mode's door-close lead
        and the reserve, without calibration (the same terms, in the same order, as
        ``PersonalModel.needed_seconds``)."""
        selected = self.catalog.select(from_idx, to_idx, FLOOR_PROFILE)
        assert selected is not None  # same complex: geometry always exists
        movement = selected.on_platform_s + selected.horizontal_s + selected.vertical_s
        fixed = (
            FLOOR_PROFILE.alight_s
            + gates_s(in_mode, out_mode)
            + door_lead_s(self.snapshot.modes, out_mode)
            + FLOOR_PROFILE.personal_reserve_s
        )
        return fixed + movement

    def default_s(
        self, complex_: Complex, from_idx: int, to_idx: int, in_mode: Mode, out_mode: Mode
    ) -> float:
        """Steps 2–3: the change time when no official rule applies (the module docstring)."""
        base = default_change_s(self.snapshot.modes, complex_, in_mode, out_mode)
        if uses_station_time(complex_, in_mode, out_mode):
            return base
        floor = self.floor_s(from_idx, to_idx, in_mode, out_mode)
        return floor if floor > base else base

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
            complex_ = self.snapshot.complexes[selected.pair.complex_idx]
            in_mode = trip_mode(self.snapshot, ctx.inbound_trip_idx, ctx.from_platform_idx)
            out_mode = trip_mode(self.snapshot, ctx.onward_trip_idx, ctx.to_platform_idx)
            base = default_change_s(self.snapshot.modes, complex_, in_mode, out_mode)
            why = (
                describe_default_change(self.snapshot.modes, complex_, in_mode, out_mode)
                if s == base
                else _floor_assumption(s, base)
            )
        return _conservative_estimate(
            selected,
            s,
            why,
            sigma_s(selected, calibration_for(self.snapshot, self.calibration, ctx)),
        )


def _floor_assumption(seconds: float, default: float) -> Assumption:
    shown = js_round(seconds)
    return Assumption(
        "official.relaxed-floor",
        {"seconds": shown, "defaultS": default},
        f"no official change time here: {num_str(shown)} s is Sprinter's walking estimate for a "
        f"relaxed walker, not an NS time (longer than the {num_str(default)} s default)",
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
