"""NS Virtual Train answers (``/virtual-train-api/api/v1/trein/{number}/{station}``) read
defensively: a train's composition at one station and, where NS publishes it, where the train
stands next to the platform's stairs, escalators and lifts (decision D30).

Fields read (docs/data-sources.md, section 4): ``lengteInMeters``, ``lengteInPixels``, ``lengte``
(coaches), ``rijrichting`` (``RECHTS``/``LINKS``/null), ``spoor``, ``materieeldelen[]``
(``materieelnummer``, ``breedte`` in pixels, ``bakken``: one entry per coach) and
``perronVoorzieningen[]`` (``type``, ``paddingLeft`` and ``width`` in pixels, in the train's
drawing: the train spans 0 to ``lengteInPixels``). Image fields are never read (NS forbids its
logo in the app).

The answer is refused (``None``) unless it is a JSON object with 1–``MAX_UNITS`` units, 1–
``MAX_COACHES`` coaches in all (``lengte``, when given, equal to the count of ``bakken``) and a
length of ``MIN_LENGTH_M``–``MAX_LENGTH_M``. Platform items are dropped (the position is then
unknown) when there are more than ``MAX_ITEMS``, when the drawing has no valid pixel length,
or when NS gives no drawing direction; single items that are not stairs, escalators or lifts,
or lie far outside the drawing, are skipped. Unit lengths come from the units' drawn widths
when every unit has one, else from an equal share per coach. Units stay in NS's list order
(taken to be the drawing's order, left to right; not verified).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Final

from sprinter_engine.types import Composition, PlatformItem, Rijrichting, TrainUnit

MAX_UNITS: Final = 20
MAX_COACHES: Final = 30
MAX_ITEMS: Final = 100
MIN_LENGTH_M: Final = 10.0
MAX_LENGTH_M: Final = 500.0
ITEM_KINDS: Final = {"TRAP": "stairs", "ROLTRAP": "escalator", "LIFT": "lift"}
_UNIT_ID = re.compile(r"^[A-Za-z0-9-]{1,16}$")
_TRACK = re.compile(r"^[A-Za-z0-9-]{1,16}$")


@dataclass(frozen=True, slots=True)
class VirtualTrain:
    """What Sprinter keeps of one answer: the composition, NS's platform items (empty when it
    publishes no usable position) and the track the answer is for."""

    composition: Composition
    items: tuple[PlatformItem, ...]
    track: str | None
    """NS's ``spoor`` ('7', '5b'), lower case; None when missing or not a plain code."""


def _number(value: Any) -> float | None:
    """A finite JSON number (never a boolean or text)."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    f = float(value)
    return f if math.isfinite(f) else None


def _unit_id(value: Any) -> str | None:
    if isinstance(value, bool) or not isinstance(value, int | str):
        return None
    text = str(value)
    return text if _UNIT_ID.match(text) else None


def _units(raw: Any, length_m: float) -> tuple[TrainUnit, ...] | None:
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_UNITS:
        return None
    counts: list[int] = []
    widths: list[float | None] = []
    ids: list[str | None] = []
    for unit in raw:
        if not isinstance(unit, dict):
            return None
        coaches = unit.get("bakken")
        if not isinstance(coaches, list) or not 1 <= len(coaches) <= MAX_COACHES:
            return None
        counts.append(len(coaches))
        width = _number(unit.get("breedte"))
        widths.append(width if width is not None and width > 0 else None)
        ids.append(_unit_id(unit.get("materieelnummer")))
    total = sum(counts)
    if total > MAX_COACHES:
        return None
    drawn = [w for w in widths if w is not None]
    if len(drawn) == len(widths):
        scale = length_m / sum(drawn)
        lengths = [w * scale for w in drawn]
    else:
        lengths = [length_m * c / total for c in counts]
    return tuple(TrainUnit(c, m, i) for c, m, i in zip(counts, lengths, ids, strict=True))


def _items(body: dict[str, Any], length_m: float) -> tuple[PlatformItem, ...]:
    raw = body.get("perronVoorzieningen")
    pixels = _number(body.get("lengteInPixels"))
    if (
        not isinstance(raw, list)
        or len(raw) > MAX_ITEMS
        or pixels is None
        or pixels <= 0
        or body.get("rijrichting") not in ("RECHTS", "LINKS")
    ):
        return ()
    per_px = length_m / pixels
    out: list[PlatformItem] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        kind = ITEM_KINDS.get(item.get("type"))  # type: ignore[arg-type]
        left = _number(item.get("paddingLeft"))
        width = _number(item.get("width"))
        if kind is None or left is None or width is None or width < 0:
            continue
        x = (left + width / 2) * per_px
        if -length_m <= x <= 2 * length_m:
            out.append(PlatformItem(kind, x))  # type: ignore[arg-type]
    return tuple(out)


def parse_virtual_train(body: Any) -> VirtualTrain | None:
    """The composition and platform items of one answer, or None when it is not usable."""
    if not isinstance(body, dict):
        return None
    length_m = _number(body.get("lengteInMeters"))
    if length_m is None or not MIN_LENGTH_M <= length_m <= MAX_LENGTH_M:
        return None
    units = _units(body.get("materieeldelen"), length_m)
    if units is None:
        return None
    coaches = body.get("lengte")
    if coaches is not None and (
        isinstance(coaches, bool)
        or not isinstance(coaches, int)
        or coaches != sum(u.coaches for u in units)
    ):
        return None
    direction = body.get("rijrichting")
    rijrichting: Rijrichting | None = direction if direction in ("RECHTS", "LINKS") else None
    track = body.get("spoor")
    return VirtualTrain(
        composition=Composition(units=units, length_m=length_m, rijrichting=rijrichting),
        items=_items(body, length_m),
        track=track.lower() if isinstance(track, str) and _TRACK.match(track) else None,
    )
