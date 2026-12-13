"""Sprinter HTTP API (FastAPI). Internet-facing behind Nginx Proxy Manager; see docs/security.md.

Routes (all under ``/api`` need the device token):

- ``POST /api/search``: ``SearchRequest`` -> ``SearchView``, planned by the server's engine.
- ``POST /api/reestimate``: ``ReestimateRequest`` -> ``TransferEstimate`` or ``null``.
- ``GET  /api/status``: ``StatusView`` (data ages, service dates, realtime, engine state).
- ``GET  /api/station-options``: ``StationOption[]`` for the station picker.
- ``GET/POST /api/outcomes``, ``PATCH/DELETE /api/outcomes/{id}``, ``GET /api/outcomes/export``,
  ``POST /api/outcomes/import``: the outcome log (``StoredOutcome``, ``OutcomeExport``). Every
  change makes the engine host learn from the log again (``calibration.py``).
- ``GET /api/calibration``: ``CalibrationView``, what the server learned from your outcomes.
- ``GET/PUT /api/calibration/settings``: ``CalibrationSettings``, learning on or off and "learn
  only from outcomes logged after".
- ``POST /api/live``: ``LiveRequest`` -> ``LiveResponse`` from the NS journey endpoint (15 s cache).
- ``GET  /healthz``: liveness for the container healthcheck (no auth, no data).

Any other ``/api`` path answers 404 (after the token check). With ``SPRINTER_STATIC_DIR`` set, the
built PWA is served at ``/``.

Journey details travel in POST bodies, never in URLs. ``engine_host.py`` describes how the
engine is loaded, warmed up and shared; ``limits.py`` the body sizes and the rate limit of
search and re-estimate; ``outcomes.py`` the outcome database.

``guard.py`` runs before every route: same-origin check (403), device token and failed-login
lockout (401/429), body size (413), security headers, ``Cache-Control: no-store`` on ``/api``
answers, a contentless 500 for unhandled errors, and the access log (method, route *template*,
status, duration; never bodies, query strings or tokens). Error answers are ``ApiError`` JSON;
a 422 names the failing fields by schema names only.

Run: ``uvicorn --factory sprinter_api.app:create_app``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from importlib.metadata import PackageNotFoundError, version
from typing import Annotated, Any, TypeVar

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi import Path as PathParam
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import TypeAdapter, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.gzip import GZipMiddleware

from sprinter_contracts.calibration import CalibrationSettings
from sprinter_contracts.outcome import (
    OUTCOME_ID,
    OutcomeExport,
    SpareUpdate,
    StoredOutcome,
)
from sprinter_contracts.realtime import LiveRequest, LiveResponse
from sprinter_contracts.search import ReestimateRequest, SearchRequest
from sprinter_data.logsetup import configure_logging
from sprinter_data.ns.client import NsApiError, NsClient
from sprinter_data.settings import Settings, load_settings

from .auth import DeviceAuth
from .calibration import read_settings, write_settings
from .engine_host import EngineHost, dumps
from .errors import ApiProblem, error_response, field_path, problem_response, schema_names
from .guard import BodyTooLarge, Guard, client_of
from .limits import RateLimiter
from .live import LiveService
from .outcomes import LogFull, OutcomeStore, StoreError

log = logging.getLogger("sprinter.api")

T = TypeVar("T")
_STORED_LIST: TypeAdapter[list[StoredOutcome]] = TypeAdapter(list[StoredOutcome])
OutcomeId = Annotated[str, PathParam(pattern=OUTCOME_ID)]
REQUEST_MODELS = (
    SearchRequest,
    ReestimateRequest,
    StoredOutcome,
    SpareUpdate,
    OutcomeExport,
    LiveRequest,
    CalibrationSettings,
)
PATH_PARAMS = ("outcome_id",)


def _server_version() -> str:
    try:
        return version("sprinter-server")
    except PackageNotFoundError:  # pragma: no cover - running from a source tree
        return "unknown"


CSP = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' data:",
        "font-src 'self'",
        "connect-src 'self'",
        "manifest-src 'self'",
        "worker-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ]
)
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "geolocation=(), camera=(), microphone=(), payment=(), usb=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
}


async def _watch(host: EngineHost) -> None:
    """Look for a new snapshot or delay model every ``check_every_s`` seconds."""
    while True:
        await asyncio.sleep(host.options.check_every_s)
        try:
            await asyncio.to_thread(host.check)
        except Exception as exc:  # keep watching
            log.warning("engine data check failed (%s)", type(exc).__name__)


def create_app(
    settings: Settings | None = None,
    *,
    ns_transport: httpx.AsyncBaseTransport | None = None,
    engine_host: EngineHost | None = None,
    rate_limiter: RateLimiter | None = None,
    clock: Callable[[], float] = time.time,
) -> FastAPI:
    """``engine_host``, ``rate_limiter`` and ``clock`` replace the defaults in tests."""
    settings = settings or load_settings()
    configure_logging()
    token_hash = settings.sprinter_device_token_sha256
    auth = DeviceAuth(token_hash.get_secret_value() if token_hash else None)
    state: dict[str, Any] = {}
    host = engine_host or EngineHost(settings.paths, clock=clock)
    limiter = rate_limiter or RateLimiter()
    outcomes = OutcomeStore(settings.paths.database)
    host.use_outcomes(outcomes)
    server_version = f"sprinter-server {_server_version()}"

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        ns: NsClient | None = None
        if settings.ns_api_key is not None and settings.ns_api_key.get_secret_value().strip():
            ns = NsClient(settings.ns_api_key, transport=ns_transport)
            state["live"] = LiveService(ns)
        if not auth.configured:
            log.error("SPRINTER_DEVICE_TOKEN_SHA256 missing or invalid: /api refuses everything")
        await asyncio.to_thread(host.check, force=True)
        watcher = asyncio.create_task(_watch(host))
        try:
            yield
        finally:
            watcher.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await watcher
            outcomes.close()
            if ns is not None:
                await ns.aclose()

    app = FastAPI(
        title="Sprinter",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    app.add_middleware(GZipMiddleware, minimum_size=1024)
    known_fields = schema_names(REQUEST_MODELS, PATH_PARAMS)

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Field locations by schema names only: never the submitted values or keys.
        where = sorted({field_path(e.get("loc", ()), known_fields) for e in exc.errors()})
        return error_response(422, "invalid request", code="invalid-request", fields=where)

    @app.exception_handler(BodyTooLarge)
    async def too_large(_: Request, exc: BodyTooLarge) -> JSONResponse:
        return error_response(413, "body too large", code="body-too-large")

    @app.exception_handler(ApiProblem)
    async def problem(_: Request, exc: ApiProblem) -> JSONResponse:
        return problem_response(exc)

    def require_device(request: Request) -> None:
        """The guard checked the token before the body was read; this only refuses a request
        that did not pass through it."""
        if request.scope.get("sprinter.device") is not True:
            raise HTTPException(401, "unauthorised", headers={"WWW-Authenticate": "Bearer"})

    def rate_limited(request: Request) -> None:
        retry_after = limiter.hit(client_of(request.scope))
        if retry_after is not None:
            raise ApiProblem(
                429, "rate-limited", "too many searches; wait a moment", retry_after_s=retry_after
            )

    def guarded(fn: Callable[..., T], what: str) -> Callable[..., T]:
        """Engine calls log the exception type only: messages may name stations or trips."""

        def call(*args: Any) -> T:
            try:
                return fn(*args)
            except ApiProblem:
                raise
            except Exception as exc:
                log.error("%s failed (%s)", what, type(exc).__name__)
                raise ApiProblem(500, "failed", f"the {what} failed") from None

        return call

    def store_call(fn: Callable[..., T], *args: Any) -> T:
        try:
            return fn(*args)
        except LogFull:
            raise ApiProblem(409, "outcome-log-full", "the outcome log is full") from None
        except StoreError as exc:
            log.error("outcome log unavailable: %s", exc)
            raise ApiProblem(503, "failed", "the outcome log is unavailable") from None
        except Exception as exc:
            log.error("outcome log failed (%s)", type(exc).__name__)
            raise ApiProblem(500, "failed", "the outcome log failed") from None

    def json_bytes(body: bytes, status: int = 200) -> Response:
        return Response(content=body, status_code=status, media_type="application/json")

    api = APIRouter(prefix="/api", dependencies=[Depends(require_device)])

    # ---- routing (the engine runs here; journeys only in POST bodies) ----------------------

    @api.post("/search", dependencies=[Depends(rate_limited)])
    async def search(body: SearchRequest) -> Response:
        loaded = await host.ready()
        return json_bytes(await host.run(guarded(host.search, "search"), loaded, body))

    @api.post("/reestimate", dependencies=[Depends(rate_limited)])
    async def reestimate(body: ReestimateRequest) -> Response:
        loaded = await host.ready()
        return json_bytes(await host.run(guarded(host.reestimate, "re-estimate"), loaded, body))

    @api.get("/status")
    def status() -> JSONResponse:
        return JSONResponse(host.status())

    @api.get("/station-options")
    def station_options() -> Response:
        loaded = host.loaded()
        if loaded is None:
            raise host.unavailable()
        return json_bytes(loaded.station_options)

    # ---- the outcome log (decision D16) ----------------------------------------------------

    @api.get("/outcomes")
    def list_outcomes() -> Response:
        """Newest first."""
        return json_bytes(_STORED_LIST.dump_json(store_call(outcomes.list_outcomes)))

    @api.post("/outcomes", status_code=201)
    def add_outcome(body: StoredOutcome) -> Response:
        """Stores the outcome under its record's id (replacing one with the same id)."""
        store_call(outcomes.put, body)
        host.outcomes_changed()
        return json_bytes(body.model_dump_json().encode(), status=201)

    @api.get("/outcomes/export")
    def export_outcomes() -> Response:
        export = OutcomeExport(
            exported_at=int(clock()),
            app_version=server_version,
            records=store_call(outcomes.records),
        )
        return json_bytes(export.model_dump_json().encode())

    def import_file(raw: bytes) -> bytes:
        try:
            export = OutcomeExport.model_validate_json(raw)
        except ValidationError as exc:
            errors = exc.errors(include_url=False, include_context=False, include_input=False)
            raise RequestValidationError(
                [{**e, "loc": ("body", *e["loc"])} for e in errors]
            ) from None
        result = store_call(outcomes.import_records, export.records)
        if result.added > 0:
            host.outcomes_changed()
        return result.model_dump_json().encode()

    @api.post("/outcomes/import")
    async def import_outcomes(request: Request) -> Response:
        """An ``OutcomeExport``. Adds the records whose id is new; importing the same file twice
        adds nothing. The body is parsed straight into the contract (no intermediate JSON
        objects), within the guard's 26 MiB limit."""
        raw = await request.body()
        return json_bytes(await run_in_threadpool(import_file, raw))

    @api.patch("/outcomes/{outcome_id}")
    def set_spare(outcome_id: OutcomeId, body: SpareUpdate) -> Response:
        updated = store_call(outcomes.set_spare, outcome_id, body.spare_s)
        if updated is None:
            raise ApiProblem(404, "not-found", "no outcome with this id")
        host.outcomes_changed()
        return json_bytes(updated.model_dump_json().encode())

    @api.delete("/outcomes/{outcome_id}", status_code=204)
    def delete_outcome(outcome_id: OutcomeId) -> Response:
        if not store_call(outcomes.delete, outcome_id):
            raise ApiProblem(404, "not-found", "no outcome with this id")
        host.outcomes_changed()
        return Response(status_code=204)

    # ---- what was learned from the outcome log (decisions M13-M15) -------------------------

    @api.get("/calibration")
    def calibration() -> Response:
        loaded = host.loaded()
        if loaded is None:
            raise host.unavailable()
        view = store_call(host.calibration_view, loaded)
        if view is None:
            raise ApiProblem(503, "failed", "the outcome log is unavailable")
        try:
            body = dumps(view)
        except ValueError:  # a number that is not finite: never a 500
            log.error("calibration view has a number that is not finite")
            raise ApiProblem(503, "failed", "what was learned cannot be shown") from None
        return json_bytes(body)

    @api.get("/calibration/settings")
    def calibration_settings() -> Response:
        return json_bytes(store_call(read_settings, outcomes).model_dump_json().encode())

    @api.put("/calibration/settings")
    def set_calibration_settings(body: CalibrationSettings) -> Response:
        """Stores the setting; the engine learns again in the background."""
        store_call(write_settings, outcomes, body)
        host.outcomes_changed()
        return json_bytes(body.model_dump_json().encode())

    # ---- live train state (NS) ------------------------------------------------------------

    @api.post("/live", response_model=LiveResponse)
    async def live(body: LiveRequest) -> LiveResponse:
        service: LiveService | None = state.get("live")
        if service is None:
            raise HTTPException(503, "NS API not configured")
        try:
            trains = [await service.train(body.service_date, n) for n in body.train_numbers]
        except NsApiError as exc:
            status = 404 if exc.status in (400, 404) else 502
            raise HTTPException(status, "NS could not answer for this train") from None
        except httpx.HTTPError:
            raise HTTPException(504, "NS did not answer") from None
        return LiveResponse(trains=trains)

    app.include_router(api)
    # Added last, so it is the outermost user middleware: it sees every request first.
    app.add_middleware(
        Guard,
        auth=auth,
        public_origin=settings.sprinter_public_origin,
        routes=api.routes,
        headers=SECURITY_HEADERS,
    )

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    static = settings.sprinter_static_dir
    if static is not None and (static / "index.html").is_file():
        app.mount("/", StaticFiles(directory=static, html=True), name="pwa")
    return app
