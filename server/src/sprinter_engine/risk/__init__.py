"""Risk: the chance of making a transfer (docs/risk-model.md, decisions R1–R5 and M4).

Unknown (``p_make = None``, never a guess), with every reason that applies as a driver:
- a walk that crosses train tracks at a level crossing (``TransferEstimate.safety_flags`` holds
  ``level_crossing``): the barriers may close for the very train you are running to
  (``level-crossing``, decision M21); crossing tram tracks (``tram_tracks``) is not a reason;
- an inbound metro, tram or bus trip whose line has no usable entry in the line delay model, or
  no line delay model (``no-delay-history``, variant ``metro``, ``tram`` or ``bus``; decisions
  R2, D31, D32 and R5); without a line delay model and without a rail delay model the variant
  is ``no-model``;
- no rail delay model for an inbound train, or an inbound trip of another mode (``ferry``): the
  rail model covers rail only (``no-delay-history``, variant ``no-model`` or ``other-mode``);
- an onward bus boarded at a stop that is not a timing point (``RiskInput.onward_timepoint``
  False): its published time there is an estimate and it may leave early
  (``bus-time-approximate``, decision D32);
- heuristic geometry and fewer than ``KNOWN_GEOMETRY_OUTCOMES`` logged outcomes for the pair,
  counted with their age weights (``heuristic-geometry``);
- a path that needs a lift (``lift-required``, decision M4);
- a train position the estimate uses that is not validated: a stop-board position, or an NS
  position with fewer than ``TRUSTED_ALIGN_ITEMS`` agreeing items (``position-unvalidated``,
  decision D30; ``RiskInput.unvalidated_positions``);
- when none of these applies but no histogram entry is usable for the train and station
  (``no-delay-history``).
This holds in live mode too: a known probability always needs a usable histogram entry.

Otherwise, in live mode (``RiskInput.live`` set and at most ``REALTIME_STALE_S`` old):
p_make = Φ(slack / √(σ_model² + 30²)). Without live data: p_make = P(D + E ≤ slack), D the
inbound delay from the most specific histogram (rail: whole minutes; a line: seconds, uniform
within each bin), E ~ N(0, σ_model² + 300 s²). Drivers are listed most important first.
"""

from __future__ import annotations

import math
from typing import Literal

from sprinter_contracts.delay_model import DelayModel
from sprinter_contracts.station import SafetyFlag

from ..jsmath import js_round, num_str
from ..time_ams import time_bucket
from ..transfer.calibration import pair_outcomes
from ..transfer.rules import ChangeRuleIndex
from ..types import CalibrationState, Risk, RiskDriver, RiskInput, TextParams, TimetableSnapshot
from .delay import MIN_SAMPLES, DelayIndex, DelayKey, series_of
from .line import LINE_MODES, LineDelayColumns, LineDelayIndex, LineEntry, line_of
from .normal import erfc, normal_cdf

__all__ = [
    "KNOWN_GEOMETRY_OUTCOMES",
    "LIVE_RESIDUAL_SIGMA_S",
    "MIN_SAMPLES",
    "PLATFORM_CHANGE_LIKELY",
    "REALTIME_STALE_S",
    "ROUNDING_VARIANCE_S2",
    "DelayIndex",
    "LineDelayColumns",
    "LineDelayIndex",
    "RiskModel",
    "band_of",
    "create_risk_model",
    "erfc",
    "line_of",
    "normal_cdf",
    "series_of",
]

ROUNDING_VARIANCE_S2 = 300
"""Variance of the uniform ±30 s rounding of published minute times, s²."""
LIVE_RESIDUAL_SIGMA_S = 30
"""Residual σ of a realtime delay (live mode), s."""
PLATFORM_CHANGE_LIKELY = 0.15
"""``platform-change-likely`` from this share of arrivals on another platform."""
REALTIME_STALE_S = 60
"""Realtime older than this is not trusted as "known" and is flagged ``realtime-stale`` (M9)."""
KNOWN_GEOMETRY_OUTCOMES = 1
"""Heuristic geometry needs at least this many logged outcomes for the pair (summed over the time
buckets, weighted by age) before its risk is a number (rule R3)."""


def band_of(p_make: float) -> Literal["high", "medium", "low"]:
    return "high" if p_make >= 0.9 else "medium" if p_make >= 0.7 else "low"


class RiskModel:
    def __init__(
        self,
        snapshot: TimetableSnapshot,
        delay_model: DelayModel | None = None,
        calibration: CalibrationState | None = None,
        line_delays: LineDelayIndex | None = None,
    ) -> None:
        self.snapshot = snapshot
        self.delays = None if delay_model is None else DelayIndex(delay_model)
        self.lines = line_delays
        self.rules = ChangeRuleIndex(snapshot)
        self.calibration = calibration

    def _context_drivers(
        self, inp: RiskInput, key: DelayKey, inbound_mode: str | None
    ) -> list[RiskDriver]:
        """Drivers that describe the situation, whatever the probability. The platform-change
        share comes from NS train statistics, so only a train (or an unknown trip) has one."""
        drivers: list[RiskDriver] = []
        p_change = (
            None
            if self.delays is None or inbound_mode not in (None, "rail")
            else self.delays.platform_change(key)
        )
        if p_change is not None and p_change >= PLATFORM_CHANGE_LIKELY:
            percent = js_round(p_change * 100)
            drivers.append(
                _driver(
                    "platform-change-likely",
                    {"percent": percent},
                    f"{num_str(percent)}% of arrivals here use another platform than planned",
                )
            )
        if inp.live is None or inp.platform_confirmed is False:
            drivers.append(
                _driver(
                    "platform-not-confirmed", {}, "platforms not yet confirmed by realtime data"
                )
            )
        if inp.live is not None and inp.live.age_s > REALTIME_STALE_S:
            age = js_round(inp.live.age_s)
            drivers.append(
                _driver("realtime-stale", {"ageS": age}, f"realtime data is {num_str(age)} s old")
            )
        if inp.from_platform_idx is not None and inp.to_platform_idx is not None:
            rule = self.rules.lookup(
                inp.from_platform_idx,
                inp.to_platform_idx,
                inp.inbound_trip_idx,
                inp.onward_trip_idx,
            )
            if rule.kind == "forbidden":
                drivers.append(
                    _driver(
                        "official-change-not-allowed",
                        {},
                        "NS rules do not allow this change (change rule type 3)",
                    )
                )
            elif rule.kind == "seconds" and rule.rule is not None and rule.rule.transfer_type == 1:
                drivers.append(
                    _driver(
                        "onward-may-wait",
                        {},
                        "official timed connection: the onward train may wait",
                    )
                )
        return drivers

    def _logged_outcomes(self, inp: RiskInput) -> float:
        if self.calibration is None or inp.from_platform_idx is None or inp.to_platform_idx is None:
            return 0
        return pair_outcomes(
            self.snapshot, self.calibration, inp.from_platform_idx, inp.to_platform_idx
        )

    def assess(self, inp: RiskInput) -> Risk:
        snapshot = self.snapshot
        trip = (
            snapshot.trips[inp.inbound_trip_idx]
            if 0 <= inp.inbound_trip_idx < len(snapshot.trips)
            else None
        )
        inbound_mode = None if trip is None else str(snapshot.routes[trip.route_idx].mode)
        onward = (
            snapshot.trips[inp.onward_trip_idx]
            if 0 <= inp.onward_trip_idx < len(snapshot.trips)
            else None
        )
        onward_mode = None if onward is None else str(snapshot.routes[onward.route_idx].mode)
        complex_ = (
            snapshot.complexes[inp.complex_idx]
            if 0 <= inp.complex_idx < len(snapshot.complexes)
            else None
        )
        iff = None if complex_ is None else complex_.iff_code
        key = DelayKey(
            series=series_of(None if trip is None else trip.train_number),
            station=None if iff is None else iff.lower(),
            bucket=time_bucket(inp.at),
        )
        context = self._context_drivers(inp, key, inbound_mode)

        unknown: list[RiskDriver] = []
        if SafetyFlag.LEVEL_CROSSING in inp.needed.safety_flags:
            unknown.append(
                _driver(
                    "level-crossing",
                    {},
                    "this walk crosses train tracks at a level crossing: the barriers may close "
                    "for the train you're running to, so the chance is not estimated",
                )
            )
        line: LineEntry | None = None
        if inbound_mode in LINE_MODES and self.lines is not None:
            line = self.lines.select(
                inbound_mode,
                line_of(None if trip is None else trip.realtime_trip_id),
                self._stop_id(inp.from_platform_idx),
                key.bucket,
            )
            if line is None:
                unknown.append(_no_history_for(inbound_mode))
        elif self.delays is None:
            unknown.append(
                _driver("no-delay-history", {}, "no delay model loaded", variant="no-model")
            )
        elif inbound_mode is not None and inbound_mode != "rail":
            unknown.append(_no_history_for(inbound_mode))
        if onward_mode == "bus" and not inp.onward_timepoint:
            unknown.append(
                _driver(
                    "bus-time-approximate",
                    {},
                    "the bus's time at this stop is an estimate: it may leave early, so the "
                    "chance is not estimated",
                )
            )
        logged = self._logged_outcomes(inp)
        if inp.needed.geometry == "heuristic" and logged < KNOWN_GEOMETRY_OUTCOMES:
            unknown.append(
                _driver(
                    "heuristic-geometry",
                    {},
                    "estimated station geometry and no logged outcomes for this platform pair",
                    variant="no-outcomes",
                )
                if logged == 0
                else _driver(
                    "heuristic-geometry",
                    {},
                    "estimated station geometry and fewer than one logged outcome for this "
                    "platform pair once older ones count less",
                    variant="few-outcomes",
                )
            )
        if inp.needed.path.lifts > 0:
            unknown.append(
                _driver(
                    "lift-required", {}, "the only path needs a lift; lift waits are not modelled"
                )
            )
        for source in inp.unvalidated_positions:
            where = "from NS" if source == "ns" else "from the stop boards"
            unknown.append(
                _driver(
                    "position-unvalidated",
                    {"source": source},
                    f"the train's position {where} is not yet validated against where trains "
                    "stop, so the chance is not estimated",
                )
            )
        entry = None if self.delays is None or line is not None else self.delays.select(key)
        if not unknown and line is None and entry is None:
            unknown.append(
                _driver(
                    "no-delay-history",
                    {},
                    "no usable delay history for this train and station",
                    variant="no-entry",
                )
            )
        if unknown or (line is None and entry is None):
            return Risk(p_make=None, band="unknown", drivers=(*unknown, *context))

        sigma_shown = js_round(inp.needed.sigma_s)
        model_driver = _driver(
            "model-uncertainty",
            {"sigmaS": sigma_shown, "geometry": inp.needed.geometry},
            f"transfer time ± {num_str(sigma_shown)} s ({inp.needed.geometry} geometry)",
        )
        if inp.live is not None and inp.live.age_s <= REALTIME_STALE_S:
            sigma = math.sqrt(inp.needed.sigma_s**2 + LIVE_RESIDUAL_SIGMA_S**2)
            p_make = normal_cdf(inp.slack_s / sigma)
            late = js_round(inp.live.inbound_delay_s)
            delay_drivers: tuple[RiskDriver, ...] = (
                (
                    _driver(
                        "inbound-delay",
                        {"delayS": late},
                        f"inbound running {num_str(late)} s late (realtime)",
                        variant="realtime",
                    ),
                )
                if inp.live.inbound_delay_s > 0
                else ()
            )
            return Risk(
                p_make=p_make,
                band=band_of(p_make),
                drivers=(*delay_drivers, model_driver, *context),
            )
        variance_e = inp.needed.sigma_s**2 + ROUNDING_VARIANCE_S2
        if line is not None and self.lines is not None:
            p_make = self.lines.p_make(line, inp.slack_s, math.sqrt(variance_e))
            delay_variance = self.lines.delay_variance(line)
            delay_driver = _driver(
                "inbound-delay",
                {"level": line.level, "samples": line.n, "bucket": line.bucket},
                f"inbound arrival delay (line history: {line.level.replace('_', ' ')}, "
                f"n = {num_str(line.n)})",
                variant="line-history",
            )
        else:
            assert self.delays is not None and entry is not None
            p_make = self.delays.p_make(entry, inp.slack_s, math.sqrt(variance_e))
            delay_variance = self.delays.delay_variance(entry)
            delay_driver = _driver(
                "inbound-delay",
                {
                    "level": str(entry.level),
                    "samples": entry.n,
                    "bucket": None if entry.bucket is None else str(entry.bucket),
                },
                f"inbound arrival delay (history: {str(entry.level).replace('_', ' ')}, "
                f"n = {num_str(entry.n)})",
                variant="history",
            )
        primary = (
            (delay_driver, model_driver)
            if delay_variance >= variance_e
            else (model_driver, delay_driver)
        )
        return Risk(p_make=p_make, band=band_of(p_make), drivers=(*primary, *context))

    def _stop_id(self, platform_idx: int | None) -> str | None:
        """The GTFS stop id of a platform of the snapshot, None for none."""
        platforms = self.snapshot.platforms
        if platform_idx is None or not 0 <= platform_idx < len(platforms):
            return None
        return platforms[platform_idx].id


def _no_history_for(mode: str) -> RiskDriver:
    """``no-delay-history`` for an inbound trip without a delay history of its own: a metro,
    tram or bus line without a usable entry in the line delay model (or without that model),
    variant ``metro``, ``tram`` or ``bus``; any other mode but rail ``other-mode``, naming it."""
    detail = f"no delay history for {mode} yet"
    if mode == "metro":
        return _driver("no-delay-history", {}, detail, variant="metro")
    if mode == "tram":
        return _driver("no-delay-history", {}, detail, variant="tram")
    if mode == "bus":
        return _driver("no-delay-history", {}, detail, variant="bus")
    return _driver("no-delay-history", {"mode": mode}, detail, variant="other-mode")


def _driver(
    kind: str, params: TextParams, detail: str, *, variant: str | None = None
) -> RiskDriver:
    """A driver whose code is its kind, or ``kind.variant`` when the kind has several texts."""
    return RiskDriver(kind, detail, kind if variant is None else f"{kind}.{variant}", params)


def create_risk_model(
    snapshot: TimetableSnapshot,
    delay_model: DelayModel | None = None,
    calibration: CalibrationState | None = None,
    line_delays: LineDelayIndex | None = None,
) -> RiskModel:
    return RiskModel(snapshot, delay_model, calibration, line_delays)
