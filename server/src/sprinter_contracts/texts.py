"""Codes of the engine's explanations (decision D27): risk drivers, the assumptions of a transfer
estimate, and the details of a transfer diagnosis.

Each explanation is a stable ``code`` with ``params``, next to the English sentence (a risk
driver's ``detail``, an assumption's ``text``, a diagnosis's ``detail``), which the app shows
when it has no translation of the code. The catalogues below list every code with the name and
type of each parameter; a parameter is always present, and ``None`` in a type means it may be
null. Numbers are the ones the English sentence shows (seconds and percentages rounded as
there); epochs are UTC seconds, shown as Europe/Amsterdam local time.

The search contracts accept exactly these codes and parameters: ``RiskDriver`` and
``Assumption`` are unions with one model per code, named after it
(``RiskDriverInboundDelayHistory`` with ``RiskDriverInboundDelayHistoryParams``; codes without
parameters share ``NoParams``).
``make codegen`` writes the code lists to the app (``texts.ts``) as well.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any, Final, Literal, Union

from pydantic import BaseModel, Field, RootModel, TypeAdapter, create_model

from .common import ApiContract, Contract, Epoch, Mode, TimeBucket
from .delay_model import DelayLevel
from .line_delay_model import LineDelayLevel
from .station import GeometrySource

_TRAIN: Final[dict[str, Any]] = {"trainNumber": str | None, "tripId": str}
_STATION: Final[dict[str, Any]] = {"complexId": str, "stationName": str}

_POSITION_SOURCE: Final[Any] = Literal["ns", "stop-board"]

RISK_DRIVER_CODES: Final[dict[str, dict[str, Any]]] = {
    "inbound-delay.history": {
        "level": DelayLevel,
        "samples": int,
        "bucket": TimeBucket | None,
    },
    "inbound-delay.line-history": {
        "level": LineDelayLevel,
        "samples": int,
        "bucket": TimeBucket | None,
    },
    "inbound-delay.realtime": {"delayS": int},
    "model-uncertainty": {"sigmaS": int, "geometry": GeometrySource},
    "heuristic-geometry.no-outcomes": {},
    "heuristic-geometry.few-outcomes": {},
    "no-delay-history.no-model": {},
    "no-delay-history.metro": {},
    "no-delay-history.tram": {},
    "no-delay-history.bus": {},
    "no-delay-history.other-mode": {"mode": Mode},
    "no-delay-history.no-entry": {},
    "platform-not-confirmed": {},
    "platform-change-likely": {"percent": int},
    "lift-required": {},
    "official-change-not-allowed": {},
    "onward-may-wait": {},
    "realtime-stale": {"ageS": int},
    "official-only.designated": {"personalS": int, "availableS": float},
    "official-only.designated-no-path": {},
    "official-only.change-time": {"officialS": int, "personalS": int, "availableS": float},
    "official-only.change-time-no-path": {"officialS": int},
    "boards-after-whistle": {"intoS": int, "leadS": float},
    "estimate-short": {"shortS": int},
    "position-unvalidated": {"source": _POSITION_SOURCE},
    "bus-time-approximate": {},
    "level-crossing": {},
}
"""Risk drivers (``Risk.drivers``). A code is the driver's ``kind``, or ``kind.variant`` when
the kind has several sentences."""

ASSUMPTION_CODES: Final[dict[str, dict[str, Any]]] = {
    "best-door": {},
    "coach": {
        "coach": int,
        "coaches": int,
        "unit": int | None,
        "units": int,
        "source": _POSITION_SOURCE,
    },
    "onward-door": {
        "source": _POSITION_SOURCE,
        "unit": int | None,
        "units": int,
        "coach": int | None,
    },
    "heuristic-geometry": {},
    "lift": {},
    "gates": {"seconds": float},
    "learned.speed": {"speedFactor": float, "speedOutcomes": float},
    "learned.speed-and-pair": {
        "speedFactor": float,
        "speedOutcomes": float,
        "pairCorrectionS": int,
        "pairOutcomes": float,
        "bucket": TimeBucket,
    },
    "calibration-wait": {"waitS": int, "until": Epoch},
    "official.designated": {},
    "official.timed": {},
    "official.minimum": {"seconds": float},
    "official.station-time": {"seconds": float, **_STATION},
    "official.default-for-mode": {"seconds": float, "mode": Mode},
    "official.default-between-modes": {"seconds": float, "fromMode": Mode, "toMode": Mode},
    "official.relaxed-floor": {"seconds": float, "defaultS": float},
}
"""Assumptions of a transfer estimate (``TransferEstimate.assumptions``)."""

DIAGNOSIS_CODES: Final[dict[str, dict[str, Any]]] = {
    "no-path.unknown-station": {"complexId": str},
    "no-path.cancelled": _TRAIN,
    "no-path.mode-not-chosen": {**_TRAIN, "mode": Mode},
    "no-path.does-not-call": {**_TRAIN, **_STATION},
    "no-path.no-alighting": {**_TRAIN, **_STATION},
    "no-path.no-boarding": {**_TRAIN, **_STATION},
    "no-path.no-walking-path": _STATION,
    "outside-window.inbound-unreachable": {
        **_TRAIN,
        **_STATION,
        "arrival": Epoch,
        "windowStart": Epoch,
        "windowEnd": Epoch,
    },
    "outside-window.destination-unreachable": {**_TRAIN, "transfers": int},
    "outside-window.not-returned": {"departure": Epoch},
}
"""Details of a transfer diagnosis (``make verify``'s explanation of a golden case: kinds
``no-path`` and ``outside-window``). No API answer carries them."""


class NoParams(Contract):
    """The parameters of a code that has none."""


def _pascal(code: str) -> str:
    return "".join(part[:1].upper() + part[1:] for part in code.replace(".", "-").split("-"))


def _params(name: str, params: dict[str, Any]) -> type[BaseModel]:
    if not params:
        return NoParams
    fields: Any = {key: (annotation, ...) for key, annotation in params.items()}
    return create_model(f"{name}Params", __base__=Contract, **fields)


def _union(models: list[type[BaseModel]]) -> Any:
    return Annotated[Union[tuple(models)], Field(discriminator="code")]  # noqa: UP007 - built at runtime


def _risk_driver(code: str, params: dict[str, Any]) -> type[BaseModel]:
    name = f"RiskDriver{_pascal(code)}"
    kind = code.split(".", 1)[0]
    fields: Any = {
        "kind": (Literal[kind], ...),
        "detail": (str, Field(description="The English sentence.")),
        "code": (Literal[code], ...),
        "params": (_params(name, params), ...),
    }
    return create_model(name, __base__=ApiContract, **fields)


def _assumption(code: str, params: dict[str, Any]) -> type[BaseModel]:
    name = f"Assumption{_pascal(code)}"
    fields: Any = {
        "code": (Literal[code], ...),
        "params": (_params(name, params), ...),
        "text": (str, Field(description="The English sentence.")),
    }
    return create_model(name, __base__=ApiContract, **fields)


def _diagnosis_params(code: str, params: dict[str, Any]) -> type[BaseModel]:
    return _params(f"Diagnosis{_pascal(code)}", params)


RISK_DRIVER_MODELS: Final = [_risk_driver(c, p) for c, p in RISK_DRIVER_CODES.items()]
ASSUMPTION_MODELS: Final = [_assumption(c, p) for c, p in ASSUMPTION_CODES.items()]
DIAGNOSIS_PARAMS: Final[dict[str, TypeAdapter[Any]]] = {
    code: TypeAdapter(_diagnosis_params(code, params)) for code, params in DIAGNOSIS_CODES.items()
}
"""A validator of each diagnosis code's parameters."""

if TYPE_CHECKING:
    _AnyRiskDriver = BaseModel
    _AnyAssumption = BaseModel
else:
    _AnyRiskDriver = _union(RISK_DRIVER_MODELS)
    _AnyAssumption = _union(ASSUMPTION_MODELS)


class RiskDriver(RootModel[_AnyRiskDriver]):
    """A risk driver: ``kind``, the English ``detail``, ``code`` and ``params`` (one model per
    code)."""


class Assumption(RootModel[_AnyAssumption]):
    """An assumption of a transfer estimate: ``code``, ``params`` and the English ``text`` (one
    model per code)."""
