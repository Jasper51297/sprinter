"""The learning loop on the server: the setting, the fit over the outcome log, and its view.

- **The setting** (``CalibrationSettings``) is stored in the outcome database's ``settings``
  table under ``calibration``. Without a stored value, learning is on and uses every outcome. A
  stored value that no longer matches the contract counts as the default (and is logged).
- **The fit** (``learn``) runs ``sprinter_data.calibration.fit_calibration`` over every stored
  outcome with the server's clock and a ``SnapshotInterpreter``: the uncalibrated personal model
  of the timetable in service, with the default parameters of each profile. It runs whether
  learning is on or off, so the view shows what would be used; the engine gets its
  ``CalibrationState`` only when learning is on.
- **The view** (``calibration_view``) names stations and platforms from the timetable in service
  and adds your history per station and platform pair (``pair_history``) to the fit.

``engine_host.py`` decides when the fit runs.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from pydantic import ValidationError

from sprinter_contracts.calibration import CalibrationSettings
from sprinter_contracts.outcome import OutcomeRecord
from sprinter_data.calibration import (
    CalibrationFit,
    ModelParts,
    PairHistory,
    fit_calibration,
    pair_history,
)
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.transfer import TransferModels
from sprinter_engine.types import CalibrationState, TimetableSnapshot, TransferContext

from .outcomes import OutcomeStore

log = logging.getLogger("sprinter.calibration")

SETTINGS_KEY = "calibration"
DEFAULT_SETTINGS = CalibrationSettings(enabled=True, learn_from=None)


def read_settings(store: OutcomeStore) -> CalibrationSettings:
    raw = store.get_setting(SETTINGS_KEY)
    if raw is None:
        return DEFAULT_SETTINGS
    try:
        return CalibrationSettings.model_validate_json(raw)
    except ValidationError:
        log.warning("stored calibration setting does not match the contract: using the default")
        return DEFAULT_SETTINGS


def write_settings(store: OutcomeStore, settings: CalibrationSettings) -> None:
    store.put_setting(SETTINGS_KEY, settings.model_dump_json(by_alias=True))


class SnapshotInterpreter:
    """``TransferInterpreter`` over a timetable and its uncalibrated transfer models."""

    def __init__(
        self,
        snapshot: TimetableSnapshot,
        base: TransferModels,
        platform_by_code: Mapping[tuple[int, str], int],
    ) -> None:
        self._snapshot = snapshot
        self._personal = base.aggressive
        self._by_code = platform_by_code
        self._complexes = {c.id: i for i, c in enumerate(snapshot.complexes)}
        self._platforms = {p.id: i for i, p in enumerate(snapshot.platforms)}
        self._trips = {t.id: i for i, t in enumerate(snapshot.trips)}
        self._cache: dict[tuple[str, ...], ModelParts | None] = {}

    def parts(
        self,
        *,
        complex_id: str,
        from_platform_id: str,
        to_platform_id: str,
        profile_id: str,
        inbound_trip_id: str,
        onward_trip_id: str,
        at: int,
    ) -> ModelParts | None:
        key = (complex_id, from_platform_id, to_platform_id, profile_id, inbound_trip_id,
               onward_trip_id)  # fmt: skip
        if key in self._cache:
            return self._cache[key]
        cx = self._complexes.get(complex_id)
        frm = self._platforms.get(from_platform_id)
        to = self._platforms.get(to_platform_id)
        profile = DEFAULT_PROFILES.get(profile_id)
        parts = None
        if (
            cx is not None
            and frm is not None
            and to is not None
            and profile is not None
            and self._snapshot.platforms[frm].complex_idx == cx
        ):
            # A trip the timetable no longer has counts by its platform's mode (gates).
            estimate = self._personal.estimate(
                TransferContext(
                    complex_idx=cx,
                    from_platform_idx=frm,
                    to_platform_idx=to,
                    profile=profile,
                    at=at,
                    inbound_trip_idx=self._trips.get(inbound_trip_id, -1),
                    onward_trip_idx=self._trips.get(onward_trip_id, -1),
                )
            )
            if estimate is not None:
                b = estimate.breakdown
                parts = ModelParts(
                    movement_s=b.on_platform + b.horizontal + b.vertical,
                    fixed_s=b.alight + b.gates,
                )
        self._cache[key] = parts
        return parts

    def platform_id(self, complex_id: str, code: str) -> str | None:
        cx = self._complexes.get(complex_id)
        idx = None if cx is None else self._by_code.get((cx, code.lower()))
        return None if idx is None else self._snapshot.platforms[idx].id


@dataclass(frozen=True, slots=True, eq=False)
class Learned:
    """One fit over the outcome log, and what it is served with."""

    settings: CalibrationSettings
    fit: CalibrationFit
    history: tuple[PairHistory, ...]
    outcomes: int
    fitted_at: int

    @property
    def state(self) -> CalibrationState | None:
        """What the engine plans with: None when learning is off or nothing was learned."""
        return self.fit.state if self.settings.enabled else None


def learn(
    records: Sequence[OutcomeRecord],
    settings: CalibrationSettings,
    now: int,
    interpreter: SnapshotInterpreter,
) -> Learned:
    fit = fit_calibration(records, now, interpreter, learn_from=settings.learn_from)
    return Learned(
        settings=settings,
        fit=fit,
        history=tuple(pair_history(records, fit.observations)),
        outcomes=len(records),
        fitted_at=now,
    )


def same_state(a: CalibrationState | None, b: CalibrationState | None) -> bool:
    if a is None or b is None:
        return a is b
    return a.personal == b.personal and a.pairs == b.pairs


def _median(values: Sequence[float]) -> float | None:
    return float(np.median(values)) if values else None


def calibration_view(
    learned: Learned, snapshot: TimetableSnapshot, settings: CalibrationSettings, updating: bool
) -> dict[str, Any]:
    """A ``CalibrationView`` (camelCase JSON). ``settings`` is the stored setting now, which a
    pending fit has not caught up with yet when ``updating``."""
    fit = learned.fit
    complexes = {c.id: c for c in snapshot.complexes}
    platforms = {p.id: p for p in snapshot.platforms}

    def platform(pid: str) -> dict[str, Any]:
        p = platforms.get(pid)
        return {
            "id": pid,
            "code": None if p is None else p.code,
            "mode": None if p is None else p.mode,
        }

    corrections: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for estimate in fit.pairs.values():
        corrections.setdefault(
            (estimate.complex_id, estimate.from_platform_id, estimate.to_platform_id), []
        ).append(
            {
                "bucket": estimate.bucket,
                "correctionS": estimate.correction_s,
                "outcomes": estimate.outcomes,
                "effectiveOutcomes": estimate.effective,
            }
        )
    by_station: dict[str, list[PairHistory]] = {}
    for h in learned.history:
        by_station.setdefault(h.complex_id, []).append(h)
    stations: list[dict[str, Any]] = []
    for complex_id, pairs in by_station.items():
        pairs = sorted(pairs, key=lambda h: (-h.outcomes, h.from_platform_id, h.to_platform_id))
        known = complexes.get(complex_id)
        stations.append(
            {
                "complexId": complex_id,
                "name": None if known is None else known.name,
                "outcomes": sum(h.outcomes for h in pairs),
                "room": sum(h.room for h in pairs),
                "just": sum(h.just for h in pairs),
                "missed": sum(h.missed for h in pairs),
                "timed": sum(h.timed for h in pairs),
                "medianVsModelS": _median([d for h in pairs for d in h.differences]),
                "pairs": [
                    {
                        "fromPlatform": platform(h.from_platform_id),
                        "toPlatform": platform(h.to_platform_id),
                        "outcomes": h.outcomes,
                        "room": h.room,
                        "just": h.just,
                        "missed": h.missed,
                        "timed": h.timed,
                        "medianVsModelS": h.median_vs_model_s,
                        "lastAt": h.last_at,
                        "corrections": corrections.get(
                            (complex_id, h.from_platform_id, h.to_platform_id), []
                        ),
                    }
                    for h in pairs
                ],
            }
        )
    stations.sort(key=lambda s: (-int(s["outcomes"]), str(s["name"] or s["complexId"])))

    def speed(
        profile_id: str | None, factor: float, outcomes: int, effective: float
    ) -> dict[str, Any]:
        return {
            "profileId": profile_id,
            "factor": factor,
            "outcomes": outcomes,
            "effectiveOutcomes": effective,
        }

    return {
        "settings": settings.model_dump(mode="json", by_alias=True),
        "inUse": learned.state is not None,
        "updating": updating,
        "fittedAt": learned.fitted_at,
        "outcomes": learned.outcomes,
        "outcomesUsed": fit.used,
        "effectiveOutcomes": fit.effective,
        "leftOut": [
            {"reason": reason, "outcomes": n} for reason, n in sorted(fit.excluded.items())
        ],
        "overall": speed(None, fit.overall.factor, fit.overall.outcomes, fit.overall.effective),
        "profiles": [
            speed(pid, est.factor, est.outcomes, est.effective) for pid, est in fit.profiles.items()
        ],
        "stations": stations,
    }
