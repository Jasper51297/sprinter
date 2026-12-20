"""Transfer models: how long a change between two platforms of one complex takes.

    models = create_transfer_models(snapshot, station_artefacts, calibration)
    models.aggressive.estimate(ctx)    # pass 2: your personal, platform-pair-specific model
    models.conservative.estimate(ctx)  # pass 1 and fallbacks: NS-style official change times

``stations`` maps complex id → station artefact. A missing artefact or pair means heuristic
geometry, never an error. ``create_transfer_models`` raises ``TransferInputError`` for an invalid
mode configuration or calibration.

The path catalog and the official rules do not depend on calibration: models built with
``share=`` other models of the same snapshot and station artefacts use theirs (one catalog, with
its geometry and per-profile tables, for every calibration of a snapshot).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from sprinter_contracts.station import StationArtefact

from ..types import CalibrationState, TimetableSnapshot, TransferContext
from .calibration import pair_outcomes
from .conservative import ConservativeModel
from .constants import *  # noqa: F403
from .modes import door_lead_s, gates_s, trip_mode, trip_modes_of
from .paths import PathCatalog
from .personal import FastTransferModel, PersonalModel, TransferModel
from .rules import ChangeRuleIndex, RuleOutcome
from .validate import (
    TransferInputError,
    validate_calibration,
    validate_modes,
    validate_profile,
)

__all__ = [
    "ChangeRuleIndex",
    "ConservativeModel",
    "FastTransferModel",
    "PersonalModel",
    "RuleOutcome",
    "TransferInputError",
    "TransferModel",
    "TransferModels",
    "create_transfer_models",
    "door_lead_s",
    "gates_s",
    "needed_seconds_of",
    "official_change_bound_s",
    "pair_outcomes",
    "trip_mode",
    "validate_calibration",
    "validate_modes",
    "validate_profile",
]


@dataclass(frozen=True, slots=True, eq=False)
class TransferModels:
    conservative: TransferModel
    """Pass 1: NS-style official change times. Also used for fallbacks."""
    aggressive: TransferModel
    """Pass 2: your personal, platform-pair-specific model."""


def official_change_bound_s(snapshot: TimetableSnapshot, model: TransferModel) -> float:
    """The largest time the conservative model can require, without a rule, for a change a
    trip-specific rule makes for another trip of the same mode, or infinity when the snapshot has
    a rule forbidding changes without naming the inbound trip, or when ``model`` is not a
    ``ConservativeModel``: the ModeConfig times, the NS station times, the type 2 minimums, and
    the platform pair of each trip-specific rule that allows a change (types 0–2) as the default
    time with the floor of decision M18 (for the rule's inbound mode and its onward trip's mode,
    or every mode when it names none).
    The search uses the bound as its rule horizon (``SearchSpec.rule_horizon_s``;
    docs/engine.md, "When an earlier arrival is not simply better"). Neither the code nor that
    section says why a forbidding rule for any inbound trip makes the bound infinite."""
    if not isinstance(model, ConservativeModel):
        return math.inf
    if any(r.from_trip_idx is None and r.transfer_type == 3 for r in snapshot.change_rules):
        return math.inf
    bound: float = snapshot.modes.cross_mode_change_s
    for m in snapshot.modes.modes:
        bound = max(bound, m.conservative_change_s)
    for c in snapshot.complexes:
        bound = max(bound, c.standard_change_s if c.standard_change_s is not None else 0)
    for r in snapshot.change_rules:
        bound = max(bound, r.min_transfer_time_s if r.min_transfer_time_s is not None else 0)
    modes = trip_modes_of(snapshot)
    every_mode = tuple(sorted(set(modes)))
    seen: set[tuple[int, int, str, str]] = set()
    for r in snapshot.change_rules:
        if r.from_trip_idx is None or r.transfer_type == 3:
            continue  # privileges no trip (type 3 only ever hurts the trip it names)
        platforms = snapshot.platforms
        a, b = platforms[r.from_platform_idx], platforms[r.to_platform_idx]
        if a.complex_idx != b.complex_idx:
            continue
        in_mode = modes[r.from_trip_idx]
        for out_mode in (modes[r.to_trip_idx],) if r.to_trip_idx is not None else every_mode:
            key = (r.from_platform_idx, r.to_platform_idx, in_mode, out_mode)
            if key not in seen:
                seen.add(key)
                complex_ = snapshot.complexes[a.complex_idx]
                bound = max(
                    bound,
                    model.default_s(complex_, key[0], key[1], in_mode, out_mode),
                )
    return bound


def create_transfer_models(
    snapshot: TimetableSnapshot,
    stations: Mapping[str, StationArtefact] | None = None,
    calibration: CalibrationState | None = None,
    *,
    share: TransferModels | None = None,
) -> TransferModels:
    """The models of ``snapshot`` with ``calibration``. ``share``: models of
    ``create_transfer_models`` built from the same snapshot object and the same ``stations``
    object (or ``stations`` None), whose path catalog and official rules these models use
    (``ValueError`` otherwise)."""
    validate_modes(snapshot.modes)
    if calibration is not None:
        validate_calibration(calibration)
    if share is None:
        catalog = PathCatalog(snapshot, {} if stations is None else stations)
        rules = ChangeRuleIndex(snapshot)
    else:
        shared = share.conservative
        if (
            not isinstance(shared, ConservativeModel)
            or shared.catalog.snapshot is not snapshot
            or (stations is not None and stations is not shared.catalog.stations)
        ):
            raise ValueError("share: models of another snapshot or other station artefacts")
        catalog, rules = shared.catalog, shared.rules
    return TransferModels(
        conservative=ConservativeModel(snapshot, catalog, rules, calibration),
        aggressive=PersonalModel(snapshot, catalog, calibration),
    )


def needed_seconds_of(model: TransferModel) -> Callable[[TransferContext], float | None]:
    """The cheap "seconds needed" of any transfer model (falls back to ``estimate``)."""
    fast = getattr(model, "needed_seconds", None)
    if fast is not None:
        return fast  # type: ignore[no-any-return]

    def slow(ctx: TransferContext) -> float | None:
        e = model.estimate(ctx)
        return None if e is None else e.seconds

    return slow
