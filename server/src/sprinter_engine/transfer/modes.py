"""Mode look-ups shared by the transfer models: a trip's mode, door-close lead, ticket gates,
NS defaults."""

from __future__ import annotations

import weakref

from sprinter_contracts.modes import ModeConfig

from ..types import Assumption, Complex, Mode, TextParam, TimetableSnapshot
from .constants import GATE_S, GATED_MODES

_TRIP_MODES: weakref.WeakKeyDictionary[TimetableSnapshot, tuple[Mode, ...]] = (
    weakref.WeakKeyDictionary()
)


def trip_modes_of(snapshot: TimetableSnapshot) -> tuple[Mode, ...]:
    """Every trip's mode, computed once per snapshot."""
    modes = _TRIP_MODES.get(snapshot)
    if modes is None:
        route_mode = [str(r.mode) for r in snapshot.routes]
        modes = tuple(route_mode[r] for r in snapshot.trips.route_idx.tolist())
        _TRIP_MODES[snapshot] = modes
    return modes


def trip_mode(snapshot: TimetableSnapshot, trip_idx: int, platform_idx: int) -> Mode:
    """The mode of a trip; for "no trip" (index -1) the mode of the platform instead."""
    modes = trip_modes_of(snapshot)
    if 0 <= trip_idx < len(modes):
        return modes[trip_idx]
    return str(snapshot.platforms[platform_idx].mode)


def door_lead_s(modes: ModeConfig, mode: Mode) -> float:
    """Seconds before the published departure after which boarding is no longer allowed, for the
    onward trip's mode (NS: 20 s, the whistle). A mode missing from the config gets the largest
    configured lead: never plan boarding after the whistle (CLAUDE.md rule 7)."""
    for m in modes.modes:
        if m.mode == mode:
            return m.door_close_lead_s
    return max(m.door_close_lead_s for m in modes.modes)


def gates_s(in_mode: Mode, out_mode: Mode) -> float:
    """Checking out and in at a change between two different modes of ``GATED_MODES``
    (rail ↔ metro: decision M7; tram ↔ rail or metro: decision M16; bus ↔ rail, metro or tram:
    decision M19); none within one mode. The modes are the vehicles' (a bus at a stop the
    snapshot calls a tram stop is a bus). The search reads the same answers from
    ``NeededTables.gates``, built with this function."""
    if in_mode != out_mode and in_mode in GATED_MODES and out_mode in GATED_MODES:
        return GATE_S
    return 0


def uses_station_time(complex_: Complex, in_mode: Mode, out_mode: Mode) -> bool:
    """Step 2 of the conservative model: a rail → rail change at a station with an NS standard
    change time takes that time."""
    return in_mode == out_mode == "rail" and complex_.standard_change_s is not None


def default_change_s(modes: ModeConfig, complex_: Complex, in_mode: Mode, out_mode: Mode) -> float:
    """Steps 2–3 of the conservative model without the floor of decision M18: the NS station
    time, the mode's default or the time between modes."""
    if in_mode == out_mode:
        if in_mode == "rail" and complex_.standard_change_s is not None:
            return complex_.standard_change_s
        for settings in modes.modes:
            if settings.mode == in_mode:
                return settings.conservative_change_s
    return modes.cross_mode_change_s


def describe_default_change(
    modes: ModeConfig, complex_: Complex, in_mode: Mode, out_mode: Mode
) -> Assumption:
    """Where ``default_change_s`` took its time from (the estimate's assumption)."""
    from ..jsmath import num_str

    seconds = default_change_s(modes, complex_, in_mode, out_mode)
    params: dict[str, TextParam] = {"seconds": seconds}
    if in_mode != out_mode or not any(m.mode == in_mode for m in modes.modes):
        code = "official.default-between-modes"
        params |= {"fromMode": in_mode, "toMode": out_mode}
        source = f"change between {in_mode} and {out_mode}"
    elif in_mode == "rail" and complex_.standard_change_s is not None:
        code = "official.station-time"
        params |= {"complexId": complex_.id, "stationName": complex_.name}
        source = f"NS standard change time at {complex_.name}"
    else:
        code = "official.default-for-mode"
        params |= {"mode": in_mode}
        source = f"default for {in_mode} without an official station time"
    return Assumption(
        code, params, f"official NS-style change time: {num_str(seconds)} s ({source})"
    )
