"""The transfer models as arrays, so the numba search can ask "how long does this change take?".

``needed_seconds`` (compiled) answers exactly what ``ConservativeModel.needed_seconds`` and
``PersonalModel.needed_seconds`` answer, with the same floating-point operations in the same
order (tests and the parity harness check it). NaN stands for "not allowed / no path" (null).

Per engine: the official rules (by inbound trip, and generic ones), the modes. Per profile
(cached by value): the movement time of every platform pair within a complex. Per calibration:
α, and β per time bucket for the pairs whose walk depends on the time of day.
"""

from __future__ import annotations

import math
from typing import NamedTuple

import numpy as np
from numba import njit

from ..time_ams import DAY_S
from ..transfer.calibration import pair_key_prefix
from ..transfer.conservative import ConservativeModel
from ..transfer.modes import door_lead_s
from ..transfer.personal import PersonalModel
from ..types import F64, I32, I64, U8, MobilityProfile, TimetableSnapshot

KIND_CONSERVATIVE = 0
KIND_COMBINED = 1
KIND_PERSONAL = 2

_BUCKETS = ("weekday-peak", "weekday-offpeak", "weekend")


class NeedArrays(NamedTuple):
    kind: int
    # Pairs within a complex: id = pair_base[complex] + local[from] * size[complex] + local[to].
    platform_complex: I32
    local_idx: I32
    complex_size: I32
    pair_base: I64
    movement: F64
    """on-platform + horizontal + vertical seconds of the fastest path, per pair (profile)."""
    # Modes (global ids): of trips and platforms, rail/metro, door lead, NS-style defaults.
    trip_mode: I32
    platform_mode: I32
    is_rail: U8
    is_metro: U8
    door_lead: F64
    conservative_change: F64
    """NaN when the mode is not configured."""
    cross_mode_change: float
    standard_change: F64
    """Per complex; NaN when unknown."""
    # Official rules: those naming the inbound trip grouped by trip (snapshot order within a
    # trip) at rule_start[trip] .. rule_start[trip + 1], then those for any inbound trip (none
    # in the NS data) at any_lo .. len.
    rule_start: I32
    any_lo: int
    rule_from: I32
    rule_to: I32
    rule_to_trip: I32
    rule_type: I32
    rule_min: F64
    rule_level: I32
    # Profile.
    alight: float
    reserve: float
    respect: bool
    # Calibration.
    has_calibration: bool
    alpha: float
    timed: U8
    beta: F64
    """Per pair and bucket (peak, off-peak, weekend); 0 without an entry."""


class NeededTables:
    """Builds ``NeedArrays`` for one engine (snapshot + transfer models), cached by profile."""

    def __init__(
        self,
        snapshot: TimetableSnapshot,
        personal: PersonalModel,
        conservative: ConservativeModel,
    ) -> None:
        self.snapshot = snapshot
        self.personal = personal
        self.conservative = conservative
        platforms = snapshot.platforms
        self.platform_complex = np.fromiter(
            (p.complex_idx for p in platforms), dtype=np.int32, count=len(platforms)
        )
        sizes = np.bincount(self.platform_complex, minlength=len(snapshot.complexes))
        self.complex_size = sizes.astype(np.int32)
        self.local_idx = np.zeros(len(platforms), dtype=np.int32)
        seen = [0] * len(snapshot.complexes)
        for i, c in enumerate(self.platform_complex):
            self.local_idx[i] = seen[c]
            seen[c] += 1
        self.pair_base = np.zeros(len(snapshot.complexes), dtype=np.int64)
        if len(sizes):
            np.cumsum((sizes.astype(np.int64) ** 2)[:-1], out=self.pair_base[1:])
        self.pair_count = int((sizes.astype(np.int64) ** 2).sum())
        # Global mode ids for trips, platforms and configured modes.
        modes: dict[str, int] = {}

        def mode_id(m: str) -> int:
            return modes.setdefault(m, len(modes))

        self.trip_mode = np.array(
            [mode_id(str(snapshot.routes[t.route_idx].mode)) for t in snapshot.trips],
            dtype=np.int32,
        )
        self.platform_mode = np.array([mode_id(str(p.mode)) for p in platforms], dtype=np.int32)
        for m in snapshot.modes.modes:
            mode_id(str(m.mode))
        n_modes = len(modes)
        self.is_rail = np.zeros(n_modes, dtype=np.uint8)
        self.is_metro = np.zeros(n_modes, dtype=np.uint8)
        self.door_lead = np.zeros(n_modes, dtype=np.float64)
        self.conservative_change = np.full(n_modes, math.nan)
        for name, i in modes.items():
            self.is_rail[i] = name == "rail"
            self.is_metro[i] = name == "metro"
            self.door_lead[i] = door_lead_s(snapshot.modes, name)
            for settings in snapshot.modes.modes:
                if settings.mode == name:
                    self.conservative_change[i] = settings.conservative_change_s
                    break
        self.standard_change = np.array(
            [
                math.nan if c.standard_change_s is None else c.standard_change_s
                for c in snapshot.complexes
            ],
            dtype=np.float64,
        )
        self._rules()
        self._movement: dict[MobilityProfile, F64] = {}
        self._calibration: dict[str, tuple[float, U8, F64]] = {}

    def _rules(self) -> None:
        rules = self.snapshot.change_rules
        n_trips = len(self.snapshot.trips)
        named = sorted(
            (r for r in rules if r.from_trip_idx is not None),
            key=lambda r: r.from_trip_idx,  # type: ignore[arg-type, return-value]
        )
        counts = np.bincount(
            np.array([r.from_trip_idx for r in named], dtype=np.int64), minlength=n_trips
        )
        self.rule_start = np.zeros(n_trips + 1, dtype=np.int32)
        np.cumsum(counts[:n_trips], out=self.rule_start[1:])
        ordered = named + [r for r in rules if r.from_trip_idx is None]
        self.any_lo = len(named)
        self.rule_from = np.array([r.from_platform_idx for r in ordered], dtype=np.int32)
        self.rule_to = np.array([r.to_platform_idx for r in ordered], dtype=np.int32)
        self.rule_to_trip = np.array(
            [-1 if r.to_trip_idx is None else r.to_trip_idx for r in ordered], dtype=np.int32
        )
        self.rule_type = np.array([r.transfer_type for r in ordered], dtype=np.int32)
        self.rule_min = np.array(
            [math.nan if r.min_transfer_time_s is None else r.min_transfer_time_s for r in ordered],
            dtype=np.float64,
        )
        self.rule_level = np.array(
            [int(r.from_trip_idx is not None) + int(r.to_trip_idx is not None) for r in ordered],
            dtype=np.int32,
        )

    def movement(self, profile: MobilityProfile) -> F64:
        """Movement seconds of every pair within a complex for this profile (cached by value)."""
        cached = self._movement.get(profile)
        if cached is None:
            cached = np.zeros(self.pair_count, dtype=np.float64)
            catalog = self.personal.catalog
            by_complex: dict[int, list[int]] = {}
            for i, ci in enumerate(self.platform_complex):
                by_complex.setdefault(int(ci), []).append(i)
            for c, members in by_complex.items():
                base = int(self.pair_base[c])
                size = len(members)
                for a_local, a in enumerate(members):
                    for b_local, b in enumerate(members):
                        selected = catalog.select(a, b, profile)
                        assert selected is not None  # same complex: geometry always exists
                        cached[base + a_local * size + b_local] = (
                            selected.on_platform_s + selected.horizontal_s + selected.vertical_s
                        )
            self._movement[profile] = cached
        return cached

    def _calibrated(self, profile_id: str) -> tuple[float, U8, F64]:
        cached = self._calibration.get(profile_id)
        if cached is None:
            cal = self.personal.calibration
            assert cal is not None
            personal = cal.personal.get(profile_id)
            alpha = 1.0 if personal is None else float(personal.alpha)
            timed = np.zeros(self.pair_count, dtype=np.uint8)
            beta = np.zeros(self.pair_count * 3, dtype=np.float64)
            platform_count = len(self.snapshot.platforms)
            for key in self.personal.timed:
                a, b = divmod(key, platform_count)
                if self.platform_complex[a] != self.platform_complex[b]:
                    continue  # never asked: changes happen within a complex
                pair = self.pair_id(a, b)
                timed[pair] = 1
                prefix = pair_key_prefix(self.snapshot, a, b)
                for k, bucket in enumerate(_BUCKETS):
                    entry = cal.pairs.get(prefix + bucket)
                    beta[pair * 3 + k] = 0 if entry is None else entry.beta_s
            cached = (alpha, timed, beta)
            self._calibration[profile_id] = cached
        return cached

    def pair_id(self, a: int, b: int) -> int:
        c = int(self.platform_complex[a])
        size = int(self.complex_size[c])
        return int(self.pair_base[c]) + int(self.local_idx[a]) * size + int(self.local_idx[b])

    def arrays(self, kind: int, profile: MobilityProfile) -> NeedArrays:
        has_cal = self.personal.calibration is not None
        if has_cal:
            alpha, timed, beta = self._calibrated(profile.id)
        else:
            alpha, timed, beta = 1.0, np.zeros(1, dtype=np.uint8), np.zeros(1, dtype=np.float64)
        return NeedArrays(
            kind=kind,
            platform_complex=self.platform_complex,
            local_idx=self.local_idx,
            complex_size=self.complex_size,
            pair_base=self.pair_base,
            movement=self.movement(profile) if kind != KIND_CONSERVATIVE else np.zeros(1),
            trip_mode=self.trip_mode,
            platform_mode=self.platform_mode,
            is_rail=self.is_rail,
            is_metro=self.is_metro,
            door_lead=self.door_lead,
            conservative_change=self.conservative_change,
            cross_mode_change=float(self.snapshot.modes.cross_mode_change_s),
            standard_change=self.standard_change,
            rule_start=self.rule_start,
            any_lo=self.any_lo,
            rule_from=self.rule_from,
            rule_to=self.rule_to,
            rule_to_trip=self.rule_to_trip,
            rule_type=self.rule_type,
            rule_min=self.rule_min,
            rule_level=self.rule_level,
            alight=float(profile.alight_s),
            reserve=float(profile.personal_reserve_s),
            respect=bool(profile.respect_door_close_lead),
            has_calibration=has_cal,
            alpha=alpha,
            timed=timed,
            beta=beta,
        )


# ---------------------------------------------------------------------------------------------
# Europe/Amsterdam for the compiled search (time_ams.py, on floats; scalar-only helpers)
# ---------------------------------------------------------------------------------------------

# -- Europe/Amsterdam (time_ams.py, for floats) ------------------------------------------------


@njit(cache=True)
def _days_from_civil(year: float, month: float, day: float) -> float:  # pragma: no cover
    y = year - 1 if month <= 2 else year
    era = math.floor(y / 400)
    yoe = y - era * 400
    doy = math.floor((153 * (month + (-3 if month > 2 else 9)) + 2) / 5) + day - 1
    doe = yoe * 365 + math.floor(yoe / 4) - math.floor(yoe / 100) + doy
    return era * 146097 + doe - 719468


@njit(cache=True)
def _year_of_days(days: float) -> float:  # pragma: no cover - compiled
    z = days + 719468
    era = math.floor(z / 146097)
    doe = z - era * 146097
    yoe = math.floor(
        (doe - math.floor(doe / 1460) + math.floor(doe / 36524) - math.floor(doe / 146096)) / 365
    )
    doy = doe - (365 * yoe + math.floor(yoe / 4) - math.floor(yoe / 100))
    mp = math.floor((5 * doy + 2) / 153)
    month = mp + 3 if mp < 10 else mp - 9
    return yoe + era * 400 + (1 if month <= 2 else 0)


@njit(cache=True)
def _last_sunday(year: float, month: float) -> float:  # pragma: no cover - compiled
    last_day = (
        _days_from_civil(year + 1 if month == 12 else year, 1 if month == 12 else month + 1, 1) - 1
    )
    return last_day - (last_day + 4) % 7


@njit(cache=True)
def _offset(epoch: float) -> float:  # pragma: no cover - compiled
    year = _year_of_days(math.floor(epoch / DAY_S))
    start = _last_sunday(year, 3) * DAY_S + 3600
    end = _last_sunday(year, 10) * DAY_S + 3600
    return 7200.0 if start <= epoch < end else 3600.0


@njit(cache=True)
def _local(epoch: float) -> tuple[float, float]:  # pragma: no cover - compiled
    """(weekday, second of day) in Europe/Amsterdam."""
    local = epoch + _offset(epoch)
    days = math.floor(local / DAY_S)
    return (days + 4) % 7, local - days * DAY_S


@njit(cache=True)
def bucket_index(epoch: float) -> int:  # pragma: no cover - compiled
    """0 weekday-peak, 1 weekday-offpeak, 2 weekend (time_ams.time_bucket)."""
    weekday, s = _local(epoch)
    if weekday == 0 or weekday == 6:
        return 2
    if (23400 <= s < 32400) or (57600 <= s < 66600):
        return 0
    return 1


@njit(cache=True)
def next_mark(epoch: float) -> float:  # pragma: no cover - compiled
    weekday, s = _local(epoch)
    if weekday == 0 or weekday == 6:
        mark = float(DAY_S)
    elif s < 23400:
        mark = 23400.0
    elif s < 32400:
        mark = 32400.0
    elif s < 57600:
        mark = 57600.0
    elif s < 66600:
        mark = 66600.0
    else:
        mark = float(DAY_S)
    guess = epoch + (mark - s)
    return guess - (_offset(guess) - _offset(epoch))
