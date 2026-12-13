"""What the routes share: the services of one app, and the dependencies that read the session.

The guard (``guard.py``) has looked up the session before any route runs and put it in the
request scope; these dependencies only read it:

- ``session`` (any session, recovery-only included; the guard limits what those reach),
- ``full_session`` (not recovery-only),
- ``stepped_up`` (a passkey check within ``STEP_UP_S``, else 403 ``step-up-required``),
- ``admin`` (the admin role and a step-up; else 403 ``forbidden`` or ``step-up-required``).
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from fastapi import Request, Response
from fastapi.exceptions import RequestValidationError

from sprinter_data.settings import Settings

from .accounts.passkeys import Ceremonies, RelyingParty, SignedCeremonies, relying_party
from .accounts.store import SESSION_MAX_S, AccountStore, Session
from .accounts.tokens import HashBusy
from .auth import DeviceAuth
from .engine_host import CalibrationPending, EngineHost, ViewUnavailable
from .errors import ApiProblem
from .guard import COOKIE, SESSION_SCOPE, client_of
from .limits import Limits
from .outcomes import AccountGone, LogFull, OutcomeStore, StorageFull, StoreError

log = logging.getLogger("sprinter.api")


@dataclass(frozen=True, slots=True, eq=False)
class Services:
    settings: Settings
    clock: Callable[[], float]
    outcomes: OutcomeStore
    accounts: AccountStore
    ceremonies: SignedCeremonies
    """Ceremonies without a session (sign-up, sign-in, claim): signed challenges, nothing kept
    until one is spent."""
    account_ceremonies: Ceremonies
    """Signed-in ceremonies (a new passkey, step-up), keyed by account."""
    host: EngineHost
    limits: Limits
    device: DeviceAuth
    server_version: str
    import_slot: threading.Lock = field(default_factory=threading.Lock)
    """One outcome import at a time on the server."""
    export_slot: threading.Lock = field(default_factory=threading.Lock)
    """One export at a time on the server."""

    def now(self) -> int:
        return int(self.clock())

    def relying_party(self, request: Request) -> RelyingParty:
        rp = relying_party(
            self.settings.sprinter_public_origin, request.url.scheme, request.headers.get("host")
        )
        if rp is None:
            raise ApiProblem(503, "not-configured", "SPRINTER_PUBLIC_ORIGIN is not set")
        return rp


def services(request: Request) -> Services:
    found: Services = request.app.state.services
    return found


def session(request: Request) -> Session:
    found = request.scope.get(SESSION_SCOPE)
    if not isinstance(found, Session):
        raise ApiProblem(401, "signed-out", "signed out")
    return found


def full_session(request: Request) -> Session:
    found = session(request)
    if found.recovery_only:
        raise ApiProblem(403, "recovery-only", "a recovery session can only add a passkey")
    return found


def stepped_up(request: Request) -> Session:
    found = full_session(request)
    if not found.stepped_up(services(request).now()):
        raise ApiProblem(403, "step-up-required", "confirm with your passkey first")
    return found


def admin(request: Request) -> Session:
    found = full_session(request)
    if found.account.role != "admin":
        raise ApiProblem(403, "forbidden", "admins only")
    if not found.stepped_up(services(request).now()):
        raise ApiProblem(403, "step-up-required", "confirm with your passkey first")
    return found


def client(request: Request) -> str:
    return client_of(request.scope)


def set_session_cookie(response: Response, token: str, max_age: int = SESSION_MAX_S) -> None:
    response.set_cookie(
        COOKIE,
        token,
        max_age=max_age,
        path="/",
        secure=True,
        httponly=True,
        samesite="strict",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="strict")


def store_call[T](fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """A database call; its failures become contentless API errors."""
    try:
        return fn(*args, **kwargs)
    except (ApiProblem, LogFull, RequestValidationError, CalibrationPending, ViewUnavailable):
        raise
    except AccountGone:
        raise ApiProblem(401, "signed-out", "this account no longer exists") from None
    except HashBusy:
        raise ApiProblem(
            503, "busy", "the server is busy; try again shortly", retry_after_s=2
        ) from None
    except StorageFull:
        log.error("database size cap reached: outcome writes refused")
        raise ApiProblem(507, "storage-full", "the server's storage is full") from None
    except StoreError as exc:
        log.error("database unavailable: %s", exc)
        raise ApiProblem(503, "failed", "the database is unavailable") from None
    except Exception as exc:
        log.error("database call failed (%s)", type(exc).__name__)
        raise ApiProblem(500, "failed", "the database call failed") from None
