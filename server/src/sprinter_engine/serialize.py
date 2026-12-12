"""Canonical JSON of engine values (camelCase keys), and engine inputs read back from JSON.

``to_json`` turns engine dataclasses into JSON-ready structures: snake_case field names become
camelCase (``from_`` becomes ``from``), tuples become lists, integral floats become ints and
non-finite numbers become null. Boundary contracts (``PathFeatures``) keep their snake_case
keys. The ``*_from_json`` functions read profiles, calibration, transfer contexts, queries and
expected transfers from the same camelCase shape. The parity harness uses both directions.
"""

from __future__ import annotations

import dataclasses
import math
from typing import Any

import numpy as np
from pydantic import BaseModel

from .types import (
    CalibrationState,
    EscalatorUse,
    ExpectedTransfer,
    MobilityProfile,
    PairCalibrationEntry,
    PersonalCalibration,
    Query,
    TransferContext,
    TransferDiagnosis,
)


def camel(name: str) -> str:
    """'available_s' → 'availableS'; 'from_' → 'from'."""
    head, *rest = name.rstrip("_").split("_")
    return head + "".join(part[:1].upper() + part[1:] for part in rest)


def to_json(value: Any) -> Any:
    """A JSON-ready structure (dicts, lists, str, int/float, bool, None)."""
    if value is None or isinstance(value, bool | str):
        return value
    if isinstance(value, int | np.integer):
        return int(value)
    if isinstance(value, float | np.floating):
        f = float(value)
        if not math.isfinite(f):
            return None  # JSON has no Infinity or NaN
        return int(f) if f.is_integer() and abs(f) < 2**53 else f
    if isinstance(value, TransferDiagnosis):
        return _diagnosis(value)
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json", exclude_unset=True)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {camel(f.name): to_json(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, dict):
        return {str(k): to_json(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [to_json(v) for v in value]
    raise TypeError(f"cannot serialise {type(value).__name__}")


def _diagnosis(d: TransferDiagnosis) -> dict[str, Any]:
    out: dict[str, Any] = {"kind": d.kind}
    if d.kind in ("found", "dominated-by", "saves-no-time"):
        out["itinerary"] = to_json(d.itinerary)
    elif d.kind == "below-confidence-floor":
        out["itinerary"] = to_json(d.itinerary)
        out["pMake"] = to_json(d.p_make)
        out["floor"] = to_json(d.floor)
    elif d.kind == "trip-not-in-snapshot":
        out["tripId"] = d.trip_id
    elif d.kind in ("outside-window", "no-path"):
        out["detail"] = d.detail
    elif d.kind == "max-transfers":
        out["needed"] = d.needed_transfers
    elif d.kind == "infeasible":
        out["availableS"] = to_json(d.available_s)
        out["needed"] = to_json(d.needed)
    return out


# ---------------------------------------------------------------------------------------------
# From camelCase JSON (parity corpus inputs)
# ---------------------------------------------------------------------------------------------


def profile_from_json(d: dict[str, Any]) -> MobilityProfile:
    esc = d["escalator"]
    return MobilityProfile(
        id=d["id"],
        label=d["label"],
        flat_pace_mps=d["flatPaceMps"],
        stair_up_mps=d["stairUpMps"],
        stair_down_mps=d["stairDownMps"],
        escalator=EscalatorUse(mode=esc["mode"], added_speed_mps=esc["addedSpeedMps"]),
        alight_s=d["alightS"],
        personal_reserve_s=d["personalReserveS"],
        respect_door_close_lead=bool(d.get("respectDoorCloseLead", False)),
        lift_policy=d.get("liftPolicy", "only-if-no-alternative"),
        confidence_floor=d.get("confidenceFloor"),
    )


def calibration_from_json(d: dict[str, Any] | None) -> CalibrationState | None:
    if d is None:
        return None
    return CalibrationState(
        personal={
            k: PersonalCalibration(alpha=v["alpha"], n=v["n"]) for k, v in d["personal"].items()
        },
        pairs={
            k: PairCalibrationEntry(beta_s=v["betaS"], sigma_s=v["sigmaS"], n=v["n"])
            for k, v in d["pairs"].items()
        },
    )


def context_from_json(d: dict[str, Any]) -> TransferContext:
    return TransferContext(
        complex_idx=d["complexIdx"],
        from_platform_idx=d["fromPlatformIdx"],
        to_platform_idx=d["toPlatformIdx"],
        profile=profile_from_json(d["profile"]),
        at=d["at"],
        inbound_trip_idx=d["inboundTripIdx"],
        onward_trip_idx=d["onwardTripIdx"],
    )


def query_from_json(d: dict[str, Any]) -> Query:
    return Query(
        from_=d["from"],
        to=d["to"],
        depart_after=d["departAfter"],
        window_s=d["windowS"],
        profile=profile_from_json(d["profile"]),
        max_transfers=d["maxTransfers"],
    )


def expected_from_json(d: dict[str, Any]) -> ExpectedTransfer:
    return ExpectedTransfer(
        complex_id=d["complexId"],
        arrive_trip_id=d["arriveTripId"],
        depart_trip_id=d["departTripId"],
    )
