"""Client for the NS Reisinformatie API (server-side only; the key never leaves the server).

Endpoints used (see docs/data-sources.md section 4):

- ``GET /api/v2/departures?station=UT``: departure board of one station.
- ``GET /api/v2/journey?train=1234``: all stops of one train, with planned/actual times and tracks.
- ``GET /api/v3/trips?fromStation=UT&toStation=ASD&dateTime=...``: NS's own journey planner.
- ``GET /api/v2/stations``: every station with its code and UIC code (through ``get``).
- ``GET /virtual-train-api/api/v1/trein/{number}/{STATION}?features=zitplaats,platformitems``:
  a train's composition at one station (NS Virtual Train, on the same gateway and key;
  ``virtual_train.py`` reads the answer).

Etiquette: callers pass ``min_interval_s`` to pace requests; on HTTP 429 the client waits for
``Retry-After`` (or an exponential backoff) and retries a bounded number of times. Logging is
technical only: the path and the status, never query parameters (they describe a journey) and
never the key. A path that names a train is logged, and named in ``NsApiError``, as its template
(``/virtual-train-api/api/v1/trein/{number}/{station}``).
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, Final

import httpx
from pydantic import SecretStr

NS_BASE_URL: Final = "https://gateway.apiportal.ns.nl/reisinformatie-api"
VIRTUAL_TRAIN_URL: Final = "https://gateway.apiportal.ns.nl/virtual-train-api/api/v1/trein"
VIRTUAL_TRAIN_ROUTE: Final = "/virtual-train-api/api/v1/trein/{number}/{station}"
VIRTUAL_TRAIN_FEATURES: Final = "zitplaats,platformitems"
TRAIN_NUMBER: Final = re.compile(r"[0-9]{1,6}")
"""A train number (``fullmatch``)."""
STATION_CODE: Final = re.compile(r"[A-Za-z0-9]{1,8}")
"""An NS station code (``fullmatch``)."""
VIRTUAL_TRAIN_MAX_BYTES: Final = 256 * 1024
"""A Virtual Train answer larger than this is refused (one train is a few KiB)."""
KEY_HEADER: Final = "Ocp-Apim-Subscription-Key"
# Modalities to switch off for a train-only plan (the parameter is accepted by trips v3).
NON_TRAIN_MODALITIES: Final = "BUS,TRAM,METRO,FERRY"

log = logging.getLogger("sprinter.ns")


class NsApiError(RuntimeError):
    """A non-success answer from the NS API. Carries the status and NS's error code if any."""

    def __init__(self, path: str, status: int, code: str | None = None) -> None:
        detail = f" ({code})" if code else ""
        super().__init__(f"NS API {path}: HTTP {status}{detail}")
        self.path = path
        self.status = status
        self.code = code


@dataclass(frozen=True)
class NsResponse:
    """A successful response: decoded JSON plus the headers (for rate-limit introspection)."""

    status: int
    headers: httpx.Headers
    json: Any


def retry_after_seconds(value: str | None, now: datetime | None = None) -> float | None:
    """Parse a ``Retry-After`` header (delta-seconds or HTTP date)."""
    if value is None or not value.strip():
        return None
    text = value.strip()
    if text.isdigit():
        return float(text)
    try:
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    current = now or datetime.now(UTC)
    return max(0.0, (when - current).total_seconds())


def _error_code(response: httpx.Response) -> str | None:
    """NS error bodies carry a machine-readable code; return only that, never free text."""
    try:
        body = response.json()
    except ValueError:
        return None
    if isinstance(body, dict):
        for key in ("code", "errorCode"):
            if isinstance(body.get(key), (str, int)):
                return str(body[key])[:64]
        errors = body.get("errors")
        if isinstance(errors, list) and errors and isinstance(errors[0], dict):
            code = errors[0].get("code")
            if isinstance(code, (str, int)):
                return str(code)[:64]
    return None


class NsClient:
    """Async NS Reisinformatie client. Use as ``async with NsClient(key) as ns: ...``."""

    def __init__(
        self,
        api_key: SecretStr,
        *,
        base_url: str = NS_BASE_URL,
        timeout_s: float = 15.0,
        min_interval_s: float = 0.0,
        max_retries: int = 3,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url,
            headers={
                KEY_HEADER: api_key.get_secret_value(),
                "Accept": "application/json",
                "User-Agent": "sprinter/0.1 (self-hosted journey planner)",
            },
            timeout=timeout_s,
            transport=transport,
        )
        self._min_interval_s = min_interval_s
        self._max_retries = max_retries
        self._sleep = sleep
        self._monotonic = monotonic
        self._last_request: float | None = None
        self._lock = asyncio.Lock()

    async def __aenter__(self) -> NsClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _pace(self) -> None:
        if self._last_request is not None and self._min_interval_s > 0:
            wait = self._last_request + self._min_interval_s - self._monotonic()
            if wait > 0:
                await self._sleep(wait)
        self._last_request = self._monotonic()

    async def get(
        self,
        path: str,
        params: Mapping[str, str],
        *,
        label: str | None = None,
        max_retries: int | None = None,
        max_bytes: int | None = None,
    ) -> NsResponse:
        """GET ``path`` with pacing and bounded 429 retries (``max_retries``, default the
        client's). Raises ``NsApiError`` otherwise: also for an answer that is not JSON, nests
        too deeply, or (with ``max_bytes``) is larger than that (code ``too-large``; the answer
        is read in pieces and never held whole). ``label`` (default ``path``) is what logs and
        errors name."""
        name = path if label is None else label
        retries = self._max_retries if max_retries is None else max_retries
        async with self._lock:
            attempt = 0
            while True:
                await self._pace()
                response = await self._fetch(path, params, name, max_bytes)
                log.info("NS %s -> %d", name, response.status_code)
                if response.status_code == 429 and attempt < retries:
                    delay = retry_after_seconds(response.headers.get("Retry-After"))
                    if delay is None:
                        delay = 2.0 * 2**attempt
                    delay = min(delay, 120.0)
                    log.warning("NS %s rate-limited; retrying in %.0f s", name, delay)
                    attempt += 1
                    await self._sleep(delay)
                    continue
                if response.status_code != 200:
                    raise NsApiError(name, response.status_code, _error_code(response))
                try:
                    body = response.json()
                except (ValueError, RecursionError) as exc:
                    raise NsApiError(name, response.status_code, "invalid-json") from exc
                return NsResponse(response.status_code, response.headers, body)

    async def _fetch(
        self, path: str, params: Mapping[str, str], name: str, max_bytes: int | None
    ) -> httpx.Response:
        if max_bytes is None:
            return await self._client.get(path, params=dict(params))
        async with self._client.stream("GET", path, params=dict(params)) as response:
            chunks: list[bytes] = []
            size = 0
            async for chunk in response.aiter_bytes():
                size += len(chunk)
                if size > max_bytes:
                    raise NsApiError(name, response.status_code, "too-large")
                chunks.append(chunk)
        return httpx.Response(
            response.status_code,
            headers=response.headers,
            content=b"".join(chunks),
            request=response.request,
        )

    async def departures(self, station: str, *, max_journeys: int = 40) -> NsResponse:
        return await self.get(
            "/api/v2/departures", {"station": station, "maxJourneys": str(max_journeys)}
        )

    async def journey(self, train_number: str, *, date_time: datetime | None = None) -> NsResponse:
        params = {"train": train_number}
        if date_time is not None:
            params["dateTime"] = format_ns_datetime(date_time)
        return await self.get("/api/v2/journey", params)

    async def virtual_train(self, number: str, station: str) -> NsResponse:
        """NS Virtual Train: train ``number``'s composition at ``station`` (an NS station code,
        sent in upper case), with seat counts and platform items. ``ValueError`` for a number or
        code that is not plain ASCII digits or letters. One 429 retry at most: an answer is
        useful only while the traveller waits. Answers above ``VIRTUAL_TRAIN_MAX_BYTES`` are
        refused."""
        if not TRAIN_NUMBER.fullmatch(number) or not STATION_CODE.fullmatch(station):
            raise ValueError("a train number is 1-6 digits and a station code 1-8 letters/digits")
        return await self.get(
            f"{VIRTUAL_TRAIN_URL}/{number}/{station.upper()}",
            {"features": VIRTUAL_TRAIN_FEATURES},
            label=VIRTUAL_TRAIN_ROUTE,
            max_retries=1,
            max_bytes=VIRTUAL_TRAIN_MAX_BYTES,
        )

    async def trips(
        self,
        from_station: str,
        to_station: str,
        date_time: datetime,
        *,
        train_only: bool = True,
    ) -> NsResponse:
        params = {
            "fromStation": from_station,
            "toStation": to_station,
            "dateTime": format_ns_datetime(date_time),
            "searchForArrival": "false",
        }
        if train_only:
            params["disabledTransportModalities"] = NON_TRAIN_MODALITIES
        return await self.get("/api/v3/trips", params)


def format_ns_datetime(value: datetime) -> str:
    """NS wants ISO 8601 with an explicit offset. Naive datetimes are a bug, so refuse them."""
    if value.tzinfo is None:
        raise ValueError("NS date-times must be timezone-aware")
    return value.isoformat(timespec="seconds")


def parse_ns_datetime(value: str) -> datetime:
    """Parse NS timestamps like ``2026-12-14T08:03:00+0100`` (offset with or without colon)."""
    text = value.strip()
    if len(text) >= 5 and text[-5] in "+-" and text[-4:].isdigit():
        text = f"{text[:-2]}:{text[-2:]}"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise ValueError(f"NS timestamp without offset: {value!r}")
    return parsed


def ns_epoch(value: str) -> int:
    return int(parse_ns_datetime(value).timestamp())
