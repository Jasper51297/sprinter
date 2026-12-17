"""The learning loop on the server: the setting, the fit over an outcome log, and its view. Each
account has its own setting and its own fit (decision D19).

- **The setting** (``CalibrationSettings``) is stored in the database's ``settings`` table under
  the account and ``calibration``. Without a stored value, learning is on and uses every outcome.
  A stored value that no longer matches the contract counts as the default (and is logged).
- **The fit** (``learn``) runs ``sprinter_data.calibration.fit_calibration`` over every outcome
  of the account with the server's clock and a ``SnapshotInterpreter``, which names the platform
  a live platform code means in the timetable in service. It runs whether learning is on or off,
  so the view shows what would be used; the engine gets its ``CalibrationState`` only when
  learning is on, and only when the state passes the engine's own checks
  (``validate_calibration``) with every number finite and within the caps. A state that does not
  is refused: the engine plans without calibration, and the view says so.
- **The view** (``calibration_view``) names stations and platforms from the timetable in service
  and adds your history per station and platform pair (``pair_history``) to the fit.
- **Compact records** (``fit_records``). The fit reads only some fields of a record. The log is
  read page by page; each stored record is checked against the ``OutcomeRecord`` contract and
  kept as a ``FitRecord``: the same attribute names for the fields the fit reads, station and
  platform ids interned, the breakdown kept only when the record has no personal estimate (the
  only case the fit reads it). A 20,000-record log takes about a seventh of the memory its
  contract objects would.

``engine_host.py`` decides when the fit runs.
"""

from __future__ import annotations

import json
import logging
import math
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any, cast

import numpy as np
from pydantic import ValidationError

from sprinter_contracts.calibration import CalibrationSettings
from sprinter_contracts.common import Outcome, ProfileId
from sprinter_contracts.outcome import BreakdownTerm, OutcomeRecord
from sprinter_data.calibration import (
    ALPHA_MAX,
    ALPHA_MIN,
    BETA_MAX_S,
    BETA_MIN_S,
    CalibrationFit,
    PairHistory,
    fit_calibration,
    pair_history,
)
from sprinter_engine.transfer import validate_calibration
from sprinter_engine.types import (
    CalibrationState,
    PairCalibrationEntry,
    PersonalCalibration,
    TimetableSnapshot,
)

from .outcomes import OutcomeStore

log = logging.getLogger("sprinter.calibration")

SETTINGS_KEY = "calibration"
DEFAULT_SETTINGS = CalibrationSettings(enabled=True, learn_from=None)


def read_settings(
    store: OutcomeStore, account_id: str, *, background: bool = False
) -> CalibrationSettings:
    raw = store.get_setting(account_id, SETTINGS_KEY, background=background)
    if raw is None:
        return DEFAULT_SETTINGS
    try:
        return CalibrationSettings.model_validate_json(raw)
    except ValidationError:
        log.warning("stored calibration setting does not match the contract: using the default")
        return DEFAULT_SETTINGS


def write_settings(store: OutcomeStore, account_id: str, settings: CalibrationSettings) -> None:
    store.put_setting(account_id, SETTINGS_KEY, settings.model_dump_json(by_alias=True))


_NO_BREAKDOWN: Mapping[BreakdownTerm, float] = MappingProxyType({})


@dataclass(frozen=True, slots=True)
class FitTransfer:
    complex_id: str
    from_platform_id: str
    to_platform_id: str
    inbound_arrival: int | None


@dataclass(frozen=True, slots=True)
class FitPersonal:
    movement_s: float
    fixed_s: float


@dataclass(frozen=True, slots=True)
class FitPredicted:
    needed_s: float
    available_s: float
    breakdown: Mapping[BreakdownTerm, float]
    personal: FitPersonal | None


@dataclass(frozen=True, slots=True)
class FitLive:
    platform_code: str | None
    platform_changed: bool
    available_s: float | None
    movement_s: float | None
    age_s: int | None


@dataclass(frozen=True, slots=True)
class FitRecord:
    """The fields of an ``OutcomeRecord`` the fit and the history read, under the same names."""

    id: str
    at: int
    transfer: FitTransfer
    profile_id: ProfileId
    predicted: FitPredicted
    outcome: Outcome
    spare_s: int | None
    live: FitLive | None


def compact(record: OutcomeRecord) -> FitRecord:
    t, p, live = record.transfer, record.predicted, record.live
    return FitRecord(
        id=record.id,
        at=record.at,
        transfer=FitTransfer(
            sys.intern(t.complex_id),
            sys.intern(t.from_platform_id),
            sys.intern(t.to_platform_id),
            t.inbound_arrival,
        ),
        profile_id=record.profile_id,
        predicted=FitPredicted(
            needed_s=p.needed_s,
            available_s=p.available_s,
            breakdown=dict(p.breakdown) if p.personal is None else _NO_BREAKDOWN,
            personal=None
            if p.personal is None
            else FitPersonal(p.personal.movement_s, p.personal.fixed_s),
        ),
        outcome=record.outcome,
        spare_s=record.spare_s,
        live=None
        if live is None
        else FitLive(
            None if live.platform_code is None else sys.intern(live.platform_code),
            live.platform_changed,
            live.available_s,
            live.movement_s,
            live.age_s,
        ),
    )


def fit_records(
    store: OutcomeStore, account_id: str, *, background: bool = True
) -> list[OutcomeRecord]:
    """The account's records as ``FitRecord``s (typed as the records they stand for: the fit
    reads nothing else). A stored record that no longer matches the contract is left out."""
    out: list[FitRecord] = []
    skipped = 0
    for page in store.record_pages(account_id, background=background):
        for raw, _ in page:
            try:
                out.append(compact(OutcomeRecord.model_validate_json(raw)))
            except ValidationError:
                skipped += 1
    if skipped:
        log.warning("outcome database: %d row(s) that do not match the contract left out", skipped)
    return cast(list[OutcomeRecord], out)


class SnapshotInterpreter:
    """``TransferInterpreter`` over the timetable in service."""

    def __init__(
        self, snapshot: TimetableSnapshot, platform_by_code: Mapping[tuple[int, str, str], int]
    ) -> None:
        self._snapshot = snapshot
        self._by_code = platform_by_code
        self._complexes = {c.id: i for i, c in enumerate(snapshot.complexes)}

    def platform_id(self, complex_id: str, code: str) -> str | None:
        """The rail platform with ``code`` (live data from NS names rail platforms only)."""
        cx = self._complexes.get(complex_id)
        idx = None if cx is None else self._by_code.get((cx, "rail", code.lower()))
        return None if idx is None else self._snapshot.platforms[idx].id


@dataclass(frozen=True, slots=True, eq=False)
class Learned:
    """One fit over the outcome log, and what it is served with."""

    settings: CalibrationSettings
    fit: CalibrationFit
    history: tuple[PairHistory, ...]
    outcomes: int
    fitted_at: int
    refused: bool = False
    """True when the fitted state failed the checks (or the engine refused it)."""

    @property
    def state(self) -> CalibrationState | None:
        """What the engine plans with: None when learning is off, nothing was learned, or the
        state was refused."""
        if self.refused or not self.settings.enabled:
            return None
        return self.fit.state


def acceptable(state: CalibrationState) -> bool:
    """Every number finite and within the caps, and the engine's own checks pass."""
    factors = [p.alpha for p in state.personal.values()]
    corrections = [e.beta_s for e in state.pairs.values()]
    counts = [p.n for p in state.personal.values()] + [e.n for e in state.pairs.values()]
    if not all(math.isfinite(x) for x in (*factors, *corrections, *counts)):
        return False
    if not all(ALPHA_MIN <= a <= ALPHA_MAX for a in factors):
        return False
    if not all(BETA_MIN_S <= b <= BETA_MAX_S for b in corrections):
        return False
    try:
        validate_calibration(state)
    except ValueError:
        return False
    return True


def learn(
    records: Sequence[OutcomeRecord],
    settings: CalibrationSettings,
    now: int,
    interpreter: SnapshotInterpreter,
) -> Learned:
    fit = fit_calibration(records, now, interpreter, learn_from=settings.learn_from)
    learned = Learned(
        settings=settings,
        fit=fit,
        history=tuple(pair_history(records, fit.observations)),
        outcomes=len(records),
        fitted_at=now,
        refused=fit.rejected,
    )
    if fit.state is not None and not acceptable(fit.state):
        log.warning("calibration refused: the fitted state is not finite or not within its caps")
        return replace(learned, refused=True)
    return learned


def same_state(a: CalibrationState | None, b: CalibrationState | None) -> bool:
    if a is None or b is None:
        return a is b
    return a.personal == b.personal and a.pairs == b.pairs


def state_json(state: CalibrationState) -> dict[str, Any]:
    """The state as JSON (``state_from_json`` reads it back)."""
    return {
        "version": state.version,
        "personal": {k: {"alpha": v.alpha, "n": v.n} for k, v in state.personal.items()},
        "pairs": {
            k: {"beta_s": v.beta_s, "sigma_s": v.sigma_s, "n": v.n} for k, v in state.pairs.items()
        },
    }


def state_from_json(value: Any) -> CalibrationState | None:
    """A state written by ``state_json``; None when it is not one, or not ``acceptable``."""
    try:
        if not isinstance(value, dict) or value.get("version") != 1:
            return None
        personal, pairs = value["personal"], value["pairs"]
        if not isinstance(personal, dict) or not isinstance(pairs, dict):
            return None
        state = CalibrationState(
            personal={
                str(k): PersonalCalibration(float(v["alpha"]), float(v["n"]))
                for k, v in personal.items()
            },
            pairs={
                str(k): PairCalibrationEntry(float(v["beta_s"]), float(v["sigma_s"]), float(v["n"]))
                for k, v in pairs.items()
            },
        )
    except (KeyError, TypeError, ValueError):
        return None
    return state if acceptable(state) else None


def _median(values: Sequence[float]) -> float | None:
    return float(np.median(values)) if values else None


VIEW_UNAVAILABLE = ""
"""``view_json`` of a fit whose view has a number that is not finite."""


def view_json(learned: Learned, snapshot: TimetableSnapshot) -> str:
    """The fit's ``CalibrationView`` as compact JSON without ``settings`` and ``updating`` (they
    are added when it is served: ``engine_host.EngineHost.calibration_view``);
    ``VIEW_UNAVAILABLE`` when a number in it is not finite."""
    view = calibration_view(learned, snapshot, learned.settings, False)
    del view["settings"], view["updating"]
    try:
        return json.dumps(view, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    except ValueError:
        log.error("calibration view has a number that is not finite")
        return VIEW_UNAVAILABLE


def calibration_view(
    learned: Learned, snapshot: TimetableSnapshot, settings: CalibrationSettings, updating: bool
) -> dict[str, Any]:
    """A ``CalibrationView`` (camelCase JSON). ``settings`` is the stored setting now, which a
    pending fit has not caught up with yet when ``updating``. A refused fit shows the model as it
    is (factors 1, no corrections); the history is shown either way."""
    fit = learned.fit
    shown = not learned.refused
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
    for estimate in fit.pairs.values() if shown else ():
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
            "factor": factor if shown else 1.0,
            "outcomes": outcomes,
            "effectiveOutcomes": effective,
        }

    return {
        "settings": settings.model_dump(mode="json", by_alias=True),
        "inUse": learned.state is not None,
        "refused": learned.refused,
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
