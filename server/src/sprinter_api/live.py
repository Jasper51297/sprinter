"""Live state of single trains from the NS journey endpoint, cached for 15 seconds (NS's
refusals too).

Each call to NS (a journey, or the station list) first asks ``budget`` with the account the
call is made for: the account's share and the server-wide budget of NS calls per minute
(``limits.py``); when either is spent, ``LiveBudgetSpent`` says how many seconds until the next
call is allowed. Answers from the cache cost nothing.

NS journey stops carry only a UIC code, so station codes come from ``/api/v2/stations``
(fetched once and cached for a day). A stop whose UIC code is unknown gets ``uic:<code>``, and
``uic:unknown`` when it has none. Passing points and stops with neither an arrival nor a
departure are left out. The journey is requested for 12:00 local time on the service date.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from datetime import datetime
from datetime import time as dtime
from typing import Any
from zoneinfo import ZoneInfo

from sprinter_contracts.realtime import LiveStop, LiveTrainState
from sprinter_data.ns.client import NsApiError, NsClient, ns_epoch

AMS = ZoneInfo("Europe/Amsterdam")
LIVE_TTL_S = 15.0
ERROR_TTL_S = 15.0
STATIONS_TTL_S = 24 * 3600.0


def _epoch(value: Any) -> int | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return ns_epoch(value)
    except ValueError:
        return None


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _first(calls: Any) -> dict[str, Any]:
    if isinstance(calls, list) and calls and isinstance(calls[0], dict):
        return calls[0]
    return {}


def station_map(stations_body: Any) -> dict[str, str]:
    """UIC code -> lowercase station code, from an ``/api/v2/stations`` answer."""
    payload = stations_body.get("payload", []) if isinstance(stations_body, dict) else []
    out: dict[str, str] = {}
    for s in payload:
        if isinstance(s, dict) and s.get("UICCode") and s.get("code"):
            out[str(s["UICCode"])] = str(s["code"]).lower()
    return out


def journey_to_state(
    body: Any, *, train_number: str, service_date: str, fetched_at: int, uic: dict[str, str]
) -> LiveTrainState:
    payload = body.get("payload", {}) if isinstance(body, dict) else {}
    stops: list[LiveStop] = []
    for stop in payload.get("stops", []) if isinstance(payload, dict) else []:
        if not isinstance(stop, dict) or stop.get("status") == "PASSING":
            continue
        arrival, departure = _first(stop.get("arrivals")), _first(stop.get("departures"))
        if not arrival and not departure:
            continue
        info = stop.get("stop")
        code = str(info.get("uicCode") or "") if isinstance(info, dict) else ""
        stops.append(
            LiveStop(
                station_code=uic.get(code) or f"uic:{code or 'unknown'}",
                planned_arrival=_epoch(arrival.get("plannedTime")),
                actual_arrival=_epoch(arrival.get("actualTime")),
                planned_departure=_epoch(departure.get("plannedTime")),
                actual_departure=_epoch(departure.get("actualTime")),
                planned_platform=_str(departure.get("plannedTrack"))
                or _str(arrival.get("plannedTrack")),
                actual_platform=_str(departure.get("actualTrack"))
                or _str(arrival.get("actualTrack")),
                cancelled=bool(departure.get("cancelled") or arrival.get("cancelled")),
            )
        )
    return LiveTrainState(
        train_number=train_number,
        service_date=service_date,
        fetched_at=fetched_at,
        source="ns",
        stops=stops,
    )


class LiveBudgetSpent(Exception):
    """The budget of NS calls (the account's share, or the server's) is spent for now."""

    def __init__(self, retry_after_s: int) -> None:
        super().__init__("NS call budget spent")
        self.retry_after_s = retry_after_s


class LiveService:
    """One NS call per train at a time (a lock per train, so other trains are not held up),
    answers cached for ``ttl_s``, and NS's refusals (``NsApiError``) cached for
    ``error_ttl_s`` so a train NS does not know is not asked for again at once."""

    def __init__(
        self,
        ns: NsClient,
        *,
        ttl_s: float = LIVE_TTL_S,
        error_ttl_s: float = ERROR_TTL_S,
        monotonic: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        budget: Callable[[str], int | None] = lambda account: None,
    ) -> None:
        self._ns = ns
        self._budget = budget
        self._ttl_s = ttl_s
        self._error_ttl_s = error_ttl_s
        self._monotonic = monotonic
        self._wall_clock = wall_clock
        self._cache: dict[tuple[str, str], tuple[float, LiveTrainState]] = {}
        self._errors: dict[tuple[str, str], tuple[float, NsApiError]] = {}
        self._uic: tuple[float, dict[str, str]] | None = None
        self._stations_lock = asyncio.Lock()
        self._locks: dict[tuple[str, str], asyncio.Lock] = {}

    def _spend(self, account: str) -> None:
        retry_after = self._budget(account)
        if retry_after is not None:
            raise LiveBudgetSpent(retry_after)

    async def _stations(self, account: str) -> dict[str, str]:
        async with self._stations_lock:
            now = self._monotonic()
            if self._uic is None or now - self._uic[0] > STATIONS_TTL_S:
                self._spend(account)
                response = await self._ns.get("/api/v2/stations", {})
                self._uic = (now, station_map(response.json))
            return self._uic[1]

    def _fresh(self, key: tuple[str, str], now: float) -> LiveTrainState | None:
        hit = self._cache.get(key)
        if hit is not None and now - hit[0] < self._ttl_s:
            return hit[1]
        refused = self._errors.get(key)
        if refused is not None and now - refused[0] < self._error_ttl_s:
            raise refused[1]
        return None

    async def train(
        self, service_date: str, train_number: str, account: str = ""
    ) -> LiveTrainState:
        """The train's live state, for ``account`` (whose share of the NS budget a call to NS
        uses)."""
        key = (service_date, train_number)
        state = self._fresh(key, self._monotonic())
        if state is not None:
            return state
        lock = self._locks.setdefault(key, asyncio.Lock())
        try:
            async with lock:  # one NS call per train even under concurrent requests
                now = self._monotonic()
                state = self._fresh(key, now)
                if state is not None:
                    return state
                uic = await self._stations(account)
                day = datetime.strptime(service_date, "%Y%m%d").replace(tzinfo=AMS).date()
                when = datetime.combine(day, dtime(12, 0), tzinfo=AMS)
                self._spend(account)
                try:
                    response = await self._ns.journey(train_number, date_time=when)
                except NsApiError as exc:
                    self._errors = {
                        k: v for k, v in self._errors.items() if now - v[0] < self._error_ttl_s
                    }
                    self._errors[key] = (now, exc)
                    raise
                state = journey_to_state(
                    response.json,
                    train_number=train_number,
                    service_date=service_date,
                    fetched_at=int(self._wall_clock()),
                    uic=uic,
                )
                self._cache = {k: v for k, v in self._cache.items() if now - v[0] < self._ttl_s}
                self._cache[key] = (now, state)
                return state
        finally:
            if not lock.locked() and self._locks.get(key) is lock:
                del self._locks[key]
