"""Sprinter HTTP API (FastAPI). Internet-facing behind Nginx Proxy Manager; see docs/security.md.

Accounts (decisions D17–D20, D25): sign-up, sign-in with passkeys, recovery, the claim of the
first admin account, step-up, the account's own passkeys, sessions, recovery codes, settings,
export and deletion, its profiles and favourites, and the admin routes are described in
``accounts/routes.py`` and ``accounts/admin.py``. Every other ``/api`` route needs a full
session (not recovery-only) and works on the signed-in account's data only:

- ``POST /api/search``: ``SearchRequest`` -> ``SearchView``, planned with the account's stored
  profile ``profileId`` and its calibration: leaving after ``departAfter`` or arriving by
  ``arriveBy`` (decision D24).
- ``POST /api/reestimate``: ``ReestimateRequest`` -> ``TransferEstimate`` or ``null`` (with
  train numbers, using the compositions already held for coach advice).
- ``POST /api/coach``: ``CoachRequest`` -> ``CoachView``: which coach to ride in at each change
  of an itinerary, and the itinerary estimated again from the trains' positions (decision D30;
  ``coach.py``). Needs the NS key (503 ``not-configured`` without it); its calls to NS have their
  own budget (429 ``rate-limited`` when it is spent).
- ``GET  /api/status``: ``StatusView`` (data ages, service dates, realtime, engine state, the
  account's calibration).
- ``GET  /api/station-options``: ``StationOption[]`` for the station picker, with each station's
  position, other names (``config/station-aliases.yaml``) and whether the app must never offer
  it as the nearest station (decision D26: the app works the nearest one out on the phone).
- ``GET/POST /api/outcomes``, ``PATCH/DELETE /api/outcomes/{id}``, ``GET /api/outcomes/export``,
  ``POST /api/outcomes/import``: the account's outcome log (``StoredOutcome``,
  ``OutcomeExport``). An id the account does not have answers 404. ``GET /api/outcomes`` answers
  one page, newest first: ``?offset=`` (default 0) and ``?limit=`` (1–500, default 500). The
  export is streamed (``exports.py``) and the import parsed record by record (``importer.py``);
  one of each runs at a time on the server (503 ``busy``). Above the database's size cap,
  outcome writes answer 507 ``storage-full``. Every change makes the engine host learn from the
  account's log again (``calibration.py``).
- ``GET /api/calibration``: ``CalibrationView``, what the server learned from the account's
  outcomes.
- ``GET/PUT /api/calibration/settings``: ``CalibrationSettings``, learning on or off and "learn
  only from outcomes logged after".
- ``POST /api/live``: ``LiveRequest`` -> ``LiveResponse`` from the NS journey endpoint (15 s cache).
- ``GET  /healthz``: liveness for the container healthcheck (no auth, no data).

Any other ``/api`` path answers 404 (401 without a session). With ``SPRINTER_STATIC_DIR`` set,
the built PWA is served at ``/``.

Journey details travel in POST bodies, never in URLs. ``engine_host.py`` describes how the
engine is loaded, warmed up and shared; ``limits.py`` the body sizes and rate limits;
``outcomes.py`` and ``accounts/store.py`` the database. A background task deletes inactive
accounts and ended sessions (``accounts/cleanup.py``).

``guard.py`` runs before every route: same-origin check (403), JSON content type on
state-changing requests (415), the device token on the claim routes, the session cookie
(401/403), body size (413), security headers, ``Cache-Control: no-store`` on ``/api`` answers,
a contentless 500 for unhandled errors, and the access log (method, route *template*, status,
duration; never bodies, query strings, cookies or tokens). Error answers are ``ApiError`` JSON;
a 422 names the failing fields by schema names only.

Run: ``uvicorn --factory sprinter_api.app:create_app``.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import json
import logging
import math
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from importlib.metadata import PackageNotFoundError, version
from typing import Annotated, Any, TypeVar

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi import Path as PathParam
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, TypeAdapter, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.gzip import GZipMiddleware

from sprinter_contracts import account as account_contracts
from sprinter_contracts.account import SignUpSettings
from sprinter_contracts.calibration import CalibrationSettings
from sprinter_contracts.coach import CoachRequest
from sprinter_contracts.outcome import (
    MAX_RECORDS,
    OUTCOME_ID,
    OutcomeExport,
    SpareUpdate,
    StoredOutcome,
)
from sprinter_contracts.realtime import LiveRequest, LiveResponse
from sprinter_contracts.search import ReestimateRequest, SearchRequest
from sprinter_data.logsetup import configure_logging
from sprinter_data.ns.client import NsApiError, NsClient
from sprinter_data.ns.virtual_train import VirtualTrain
from sprinter_data.settings import Settings, load_settings

from .accounts.admin import admin_router
from .accounts.cleanup import CLEANUP_EVERY_S, run_cleanup
from .accounts.passkeys import Ceremonies, SignedCeremonies
from .accounts.routes import account_router, auth_router, favourites_router, profiles_router
from .accounts.store import AccountStore, Session
from .auth import DeviceAuth
from .calibration import read_settings, write_settings
from .coach import NS_TIMEOUT_S, CoachBudgetSpent, CoachPlan, CoachService, TrainKey
from .deps import Services, client, full_session, store_call
from .engine_host import CalibrationPending, EngineHost, HostOptions, ViewUnavailable
from .errors import ApiProblem, error_response, field_path, problem_response, schema_names
from .exports import record_json, split, stream
from .guard import BodyTooLarge, Guard
from .importer import import_file
from .limits import Limits, LimitSettings
from .live import LiveBudgetSpent, LiveService
from .outcomes import LogFull, OutcomeStore

log = logging.getLogger("sprinter.api")

T = TypeVar("T")
_STORED_LIST: TypeAdapter[list[StoredOutcome]] = TypeAdapter(list[StoredOutcome])
OutcomeId = Annotated[str, PathParam(pattern=OUTCOME_ID)]
LIST_PAGE = 500
"""The most outcomes ``GET /api/outcomes`` answers at once."""
Account = Annotated[Session, Depends(full_session)]
REQUEST_MODELS = (
    SearchRequest,
    ReestimateRequest,
    CoachRequest,
    StoredOutcome,
    SpareUpdate,
    OutcomeExport,
    LiveRequest,
    CalibrationSettings,
    account_contracts.SignUpStart,
    account_contracts.ClaimStart,
    account_contracts.PasskeyFinish,
    account_contracts.ClaimFinish,
    account_contracts.RecoverWithCode,
    account_contracts.RecoverWithLink,
    account_contracts.PasskeyRename,
    account_contracts.DeleteAccount,
    account_contracts.ProfilesUpdate,
    account_contracts.ActiveProfile,
    account_contracts.FavouritesUpdate,
    account_contracts.AccountSettings,
    account_contracts.RoleUpdate,
    account_contracts.DisabledUpdate,
    account_contracts.InviteCreate,
    account_contracts.SignUpSettings,
)
PATH_PARAMS = ("outcome_id", "passkey_id", "session_id", "account_id", "link_id")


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
    # Decision D26: the app's own pages may ask for the position (it never leaves the phone).
    "Permissions-Policy": "geolocation=(self), camera=(), microphone=(), payment=(), usb=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
}


def _held(service: CoachService, account: str, key: TrainKey) -> VirtualTrain | None:
    """A composition ``account`` itself asked for, still held (never a call to NS)."""
    return service.cached(key, account)


MAX_JSON_INT = 2**53
"""The largest integer a strictly read body may hold (JavaScript's exact integers)."""


def _finite(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("not a finite number")
    return value


def _bounded(text: str) -> int:
    value = int(text)
    if abs(value) > MAX_JSON_INT:
        raise ValueError("integer out of range")
    return value


def _no_constant(name: str) -> Any:
    raise ValueError("NaN and Infinity are not JSON")


def strict_body[M: BaseModel](model: type[M], raw: bytes) -> M:
    """``raw`` read as ``model`` in strict mode (nested models too): no numbers as text, no 0/1
    as booleans. Before that, the JSON itself must hold only finite numbers (no ``NaN``,
    ``Infinity`` or a float that overflows, like ``1e400``) and integers within ±2⁵³. A refusal
    is a 422 naming the fields, like FastAPI's own checks."""
    try:
        json.loads(raw, parse_constant=_no_constant, parse_float=_finite, parse_int=_bounded)
    except (ValueError, RecursionError):
        raise RequestValidationError(
            [{"loc": ("body",), "msg": "not JSON with finite numbers", "type": "json_invalid"}]
        ) from None
    try:
        return model.model_validate_json(raw, strict=True)
    except ValidationError as exc:
        errors = [{**e, "loc": ("body", *e.get("loc", ()))} for e in exc.errors()]
        raise RequestValidationError(errors) from None


def accepts_gzip(accept_encoding: str) -> bool:
    """Whether an ``Accept-Encoding`` value accepts gzip (``gzip`` or ``*``, not with q=0)."""
    for part in accept_encoding.split(","):
        name, _, params = part.strip().partition(";")
        if name.strip().lower() not in ("gzip", "*"):
            continue
        q = params.strip().lower().removeprefix("q=").strip() if params else "1"
        try:
            if float(q) > 0:
                return True
        except ValueError:
            continue
    return False


def sign_up_defaults(settings: Settings) -> SignUpSettings:
    return SignUpSettings(
        mode=settings.sprinter_sign_up_mode,
        per_address_per_hour=settings.sprinter_sign_ups_per_address_hour,
        per_day=settings.sprinter_sign_ups_per_day,
        max_accounts=settings.sprinter_max_accounts,
    )


def limit_settings(settings: Settings) -> LimitSettings:
    return LimitSettings(
        search_per_account_minute=settings.sprinter_searches_per_account_minute,
        search_per_address_minute=settings.sprinter_searches_per_address_minute,
        live_per_account_minute=settings.sprinter_live_per_account_minute,
        live_ns_calls_per_minute=settings.sprinter_live_ns_calls_per_minute,
        live_ns_calls_per_account_minute=settings.sprinter_live_ns_calls_per_account_minute,
        coach_ns_calls_per_minute=settings.sprinter_coach_ns_calls_per_minute,
        coach_ns_calls_per_account_minute=settings.sprinter_coach_ns_calls_per_account_minute,
        import_per_account_hour=settings.sprinter_imports_per_account_hour,
        writes_per_account_minute=settings.sprinter_writes_per_account_minute,
        reads_per_account_minute=settings.sprinter_reads_per_account_minute,
        exports_per_account_hour=settings.sprinter_exports_per_account_hour,
    )


async def _watch(host: EngineHost) -> None:
    """Look for a new snapshot or delay model every ``check_every_s`` seconds."""
    while True:
        await asyncio.sleep(host.options.check_every_s)
        try:
            await asyncio.to_thread(host.check)
        except Exception as exc:  # keep watching
            log.warning("engine data check failed (%s)", type(exc).__name__)


async def _watch_overlay(host: EngineHost) -> None:
    """Look for a new realtime overlay every ``overlay_check_every_s`` seconds (its timetable is
    built in the background)."""
    while True:
        await asyncio.sleep(host.options.overlay_check_every_s)
        try:
            host.check_overlay()
        except Exception as exc:  # keep watching
            log.warning("overlay check failed (%s)", type(exc).__name__)


async def _clean(svc: Services) -> None:
    """Delete inactive accounts and ended sessions at start and every ``CLEANUP_EVERY_S``."""
    while True:
        try:
            await asyncio.to_thread(
                run_cleanup,
                svc.accounts,
                svc.host,
                svc.now(),
                svc.settings.sprinter_inactive_days,
                svc.settings.sprinter_audit_days,
            )
        except Exception as exc:  # keep cleaning
            log.warning("account cleanup did not run (%s)", type(exc).__name__)
        await asyncio.sleep(CLEANUP_EVERY_S)


def create_app(
    settings: Settings | None = None,
    *,
    ns_transport: httpx.AsyncBaseTransport | None = None,
    engine_host: EngineHost | None = None,
    limits: Limits | None = None,
    clock: Callable[[], float] = time.time,
) -> FastAPI:
    """``engine_host``, ``limits`` and ``clock`` replace the defaults in tests."""
    settings = settings or load_settings()
    configure_logging()
    token_hash = settings.sprinter_device_token_sha256
    device = DeviceAuth(token_hash.get_secret_value() if token_hash else None)
    state: dict[str, Any] = {}
    host = engine_host or EngineHost(
        settings.paths,
        HostOptions(calibrated_engines=settings.sprinter_calibrated_engines),
        clock=clock,
    )
    outcomes = OutcomeStore(
        settings.paths.database, max_bytes=settings.sprinter_max_database_mb * 1024 * 1024
    )
    host.use_outcomes(outcomes)
    svc = Services(
        settings=settings,
        clock=clock,
        outcomes=outcomes,
        accounts=AccountStore(outcomes, sign_up_defaults(settings)),
        ceremonies=SignedCeremonies(),
        account_ceremonies=Ceremonies(),
        host=host,
        limits=limits or Limits.build(limit_settings(settings)),
        device=device,
        server_version=f"sprinter-server {_server_version()}",
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        ns: NsClient | None = None
        coach_ns: NsClient | None = None
        if settings.ns_api_key is not None and settings.ns_api_key.get_secret_value().strip():
            ns = NsClient(settings.ns_api_key, transport=ns_transport)
            state["live"] = LiveService(ns, budget=svc.limits.live_ns_budget.spend)
            # Its own client: coach calls never wait behind live calls (one call at a time each).
            coach_ns = NsClient(settings.ns_api_key, transport=ns_transport, timeout_s=NS_TIMEOUT_S)
            state["coach"] = CoachService(coach_ns, budget=svc.limits.coach_ns_budget.spend)
        await asyncio.to_thread(host.check, force=True)
        tasks = [
            asyncio.create_task(_watch(host)),
            asyncio.create_task(_watch_overlay(host)),
            asyncio.create_task(_clean(svc)),
        ]
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            await asyncio.to_thread(host.stop)  # the worker ends before the store closes
            outcomes.close()
            for client_ in (ns, coach_ns):
                if client_ is not None:
                    await client_.aclose()

    app = FastAPI(
        title="Sprinter",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.services = svc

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

    def limited(*checks: int | None) -> None:
        retry_after = max((c for c in checks if c is not None), default=None)
        if retry_after is not None:
            raise ApiProblem(
                429, "rate-limited", "too many requests; wait a moment", retry_after_s=retry_after
            )

    def write_limits(current: Account) -> None:
        limited(svc.limits.write_account.hit(current.account.id))

    def routing_limits(request: Request, current: Account) -> None:
        """The account's limit, then the address's (a request the first refuses is not
        counted by the second)."""
        limited(svc.limits.search_account.hit(current.account.id))
        limited(svc.limits.search_address.hit(client(request)))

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

    def outcome_call(fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        try:
            return store_call(fn, *args, **kwargs)
        except LogFull:
            raise ApiProblem(409, "outcome-log-full", "the outcome log is full") from None

    def json_bytes(body: bytes, status: int = 200) -> Response:
        return Response(content=body, status_code=status, media_type="application/json")

    api = APIRouter(prefix="/api")

    # ---- routing (the engine runs here; journeys only in POST bodies) ----------------------

    @api.post("/search", dependencies=[Depends(routing_limits)])
    async def search(body: SearchRequest, current: Account) -> Response:
        account_id = current.account.id
        profile = await run_in_threadpool(
            store_call, svc.accounts.profile, account_id, body.profile_id
        )
        loaded = await host.ready()
        # The account's fit comes from the background worker; a first one is waited for on the
        # event loop, outside the slots and the threadpool.
        await host.fit_for(account_id, loaded)

        def plan() -> bytes:
            return host.search(host.planner(account_id, loaded), body, profile)

        return json_bytes(await host.run(guarded(plan, "search"), account=account_id))

    @api.post("/reestimate", dependencies=[Depends(routing_limits)])
    async def reestimate(body: ReestimateRequest, current: Account) -> Response:
        account_id = current.account.id
        profile = await run_in_threadpool(
            store_call, svc.accounts.profile, account_id, body.profile_id
        )
        loaded = await host.ready()
        await host.fit_for(account_id, loaded)

        service: CoachService | None = state.get("coach")
        held = (
            None
            if service is None or body.train_numbers is None
            else functools.partial(_held, service, account_id)
        )

        def estimate() -> bytes:
            return host.reestimate(host.planner(account_id, loaded), body, profile, held)

        return json_bytes(await host.run(guarded(estimate, "re-estimate"), account=account_id))

    @api.post("/coach", dependencies=[Depends(routing_limits)])
    async def coach(request: Request, current: Account) -> Response:
        """Which coach to ride in (decision D30). The body is read in strict mode."""
        account_id = current.account.id
        service: CoachService | None = state.get("coach")
        if service is None:
            raise ApiProblem(503, "not-configured", "coach advice needs the server's NS key")
        body = strict_body(CoachRequest, await request.body())
        profile = await run_in_threadpool(
            store_call, svc.accounts.profile, account_id, body.profile_id
        )
        loaded = await host.ready()
        await host.fit_for(account_id, loaded)

        def plan_rides() -> CoachPlan:
            # The planner may build the account's engine: in the threadpool, in its turn.
            return host.coach_plan(host.planner(account_id, loaded), body)

        plan = await host.run(guarded(plan_rides, "coach advice"), account=account_id)
        try:
            trains = await service.trains(plan.keys, account_id)
        except CoachBudgetSpent as exc:
            raise ApiProblem(
                429,
                "rate-limited",
                "coach advice is busy; wait a moment",
                retry_after_s=exc.retry_after_s,
            ) from None
        answer = guarded(host.coach_answer, "coach advice")
        return json_bytes(await host.run(answer, plan, trains, profile, account=account_id))

    @api.get("/status")
    def status(current: Account) -> JSONResponse:
        limited(svc.limits.read_account.hit(current.account.id))
        return JSONResponse(host.status(current.account.id))

    @api.get("/station-options")
    def station_options(request: Request, current: Account) -> Response:
        """Gzipped once per timetable; sent as is to a client that accepts gzip."""
        limited(svc.limits.read_account.hit(current.account.id))
        loaded = host.loaded()
        if loaded is None:
            raise host.unavailable()
        vary = {"Vary": "Accept-Encoding"}
        if accepts_gzip(request.headers.get("accept-encoding", "")):
            return Response(
                loaded.station_options_gzip,
                media_type="application/json",
                headers={**vary, "Content-Encoding": "gzip"},
            )
        return Response(loaded.station_options, media_type="application/json", headers=vary)

    # ---- the account's outcome log (decisions D16, D19) -------------------------------------

    @api.get("/outcomes")
    def list_outcomes(
        current: Account,
        offset: Annotated[int, Query(ge=0, le=MAX_RECORDS)] = 0,
        limit: Annotated[int, Query(ge=1, le=LIST_PAGE)] = LIST_PAGE,
    ) -> Response:
        """One page, newest first."""
        limited(svc.limits.read_account.hit(current.account.id))
        items = outcome_call(outcomes.list_outcomes, current.account.id, offset=offset, limit=limit)
        return json_bytes(_STORED_LIST.dump_json(items))

    @api.post("/outcomes", status_code=201, dependencies=[Depends(write_limits)])
    def add_outcome(body: StoredOutcome, current: Account) -> Response:
        """Stores the outcome under its record's id (replacing one with the same id)."""
        outcome_call(outcomes.put, current.account.id, body)
        host.outcomes_changed(current.account.id)
        return json_bytes(body.model_dump_json().encode(), status=201)

    @api.get("/outcomes/export")
    def export_outcomes(current: Account) -> Response:
        """The account's whole log, streamed (one export at a time on the server)."""
        limited(svc.limits.export_account.hit(current.account.id))
        if not svc.export_slot.acquire(blocking=False):
            raise ApiProblem(503, "busy", "another export is running", retry_after_s=5)
        empty = OutcomeExport(exported_at=int(clock()), app_version=svc.server_version, records=[])
        head, tail = split(empty.model_dump_json(), '"records":[]')
        body = stream(outcomes, current.account.id, head, tail, record_json, svc.export_slot)
        return StreamingResponse(body, media_type="application/json")

    @api.post("/outcomes/import")
    async def import_outcomes(request: Request, current: Account) -> Response:
        """An ``OutcomeExport``. Adds the records whose id is new; importing the same file twice
        adds nothing. One import at a time on the server: the body is read only once the import
        has the server's import slot (503 ``busy`` otherwise), within the guard's 26 MiB limit,
        and parsed record by record (``importer.py``). At most ``imports_per_account_hour``."""
        account_id = current.account.id
        if not svc.import_slot.acquire(blocking=False):
            raise ApiProblem(503, "busy", "another import is running", retry_after_s=5)
        try:
            limited(svc.limits.import_account.hit(account_id))
            raw = await request.body()
            result = await run_in_threadpool(outcome_call, import_file, outcomes, account_id, raw)
        finally:
            svc.import_slot.release()
        if result.added > 0:
            host.outcomes_changed(account_id)
        return json_bytes(result.model_dump_json().encode())

    @api.patch("/outcomes/{outcome_id}", dependencies=[Depends(write_limits)])
    def set_spare(outcome_id: OutcomeId, body: SpareUpdate, current: Account) -> Response:
        updated = outcome_call(outcomes.set_spare, current.account.id, outcome_id, body.spare_s)
        if updated is None:
            raise ApiProblem(404, "not-found", "no outcome with this id")
        host.outcomes_changed(current.account.id)
        return json_bytes(updated.model_dump_json().encode())

    @api.delete("/outcomes/{outcome_id}", status_code=204, dependencies=[Depends(write_limits)])
    def delete_outcome(outcome_id: OutcomeId, current: Account) -> Response:
        if not outcome_call(outcomes.delete, current.account.id, outcome_id):
            raise ApiProblem(404, "not-found", "no outcome with this id")
        host.outcomes_changed(current.account.id)
        return Response(status_code=204)

    # ---- what was learned from the account's outcomes (decisions M13-M15) -----------------

    @api.get("/calibration")
    async def calibration(current: Account) -> Response:
        """The view stored with the account's latest fit; a first fit is waited for on the event
        loop (``EngineHost.fit_for``), and a view that is not there yet is a 503."""
        limited(svc.limits.read_account.hit(current.account.id))
        loaded = host.loaded()
        if loaded is None:
            raise host.unavailable()
        await host.fit_for(current.account.id, loaded)
        try:
            view = await run_in_threadpool(
                outcome_call, host.calibration_view, current.account.id, loaded
            )
        except CalibrationPending:
            raise ApiProblem(
                503, "calibration-pending", "what was learned is being worked out", retry_after_s=2
            ) from None
        except ViewUnavailable:
            raise ApiProblem(503, "failed", "what was learned cannot be shown") from None
        if view is None:
            raise ApiProblem(503, "failed", "the outcome log is unavailable")
        return json_bytes(view)

    @api.get("/calibration/settings")
    def calibration_settings(current: Account) -> Response:
        stored = outcome_call(read_settings, outcomes, current.account.id)
        return json_bytes(stored.model_dump_json().encode())

    @api.put("/calibration/settings", dependencies=[Depends(write_limits)])
    def set_calibration_settings(body: CalibrationSettings, current: Account) -> Response:
        """Stores the setting; the engine learns again in the background."""
        outcome_call(write_settings, outcomes, current.account.id, body)
        host.outcomes_changed(current.account.id)
        return json_bytes(body.model_dump_json().encode())

    # ---- live train state (NS) ------------------------------------------------------------

    @api.post("/live", response_model=LiveResponse)
    async def live(body: LiveRequest, current: Account) -> LiveResponse:
        limited(svc.limits.live_account.hit(current.account.id))
        service: LiveService | None = state.get("live")
        if service is None:
            raise HTTPException(503, "NS API not configured")
        try:
            trains = [
                await service.train(body.service_date, n, current.account.id)
                for n in body.train_numbers
            ]
        except LiveBudgetSpent as exc:
            raise ApiProblem(
                429,
                "rate-limited",
                "live data is busy; wait a moment",
                retry_after_s=exc.retry_after_s,
            ) from None
        except NsApiError as exc:
            status = 404 if exc.status in (400, 404) else 502
            raise HTTPException(status, "NS could not answer for this train") from None
        except httpx.HTTPError:
            raise HTTPException(504, "NS did not answer") from None
        return LiveResponse(trains=trains)

    routers = [
        auth_router(),
        account_router(),
        profiles_router(),
        favourites_router(),
        admin_router(),
        api,
    ]
    for router in routers:
        app.include_router(router)

    # Added last, so it is the outermost user middleware: it sees every request first.
    app.add_middleware(
        Guard,
        auth=device,
        accounts=svc.accounts,
        public_origin=settings.sprinter_public_origin,
        routes=[route for router in routers for route in router.routes],
        headers=SECURITY_HEADERS,
        clock=clock,
    )

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    static = settings.sprinter_static_dir
    if static is not None and (static / "index.html").is_file():
        app.mount("/", StaticFiles(directory=static, html=True), name="pwa")
    return app
