"""The outermost layer of the API (an ASGI middleware): origin, content type, session, body size,
headers, errors and the access log, in that order, before any route code runs.

For every ``/api/`` request, before a single body byte is read:

1. **Origin.** A cross-site request (``Sec-Fetch-Site: cross-site``, or an ``Origin`` other
   than ``SPRINTER_PUBLIC_ORIGIN``, or with that setting empty, other than the request's own
   ``Host``) gets 403 (``cross-origin``).
2. **Content type.** A ``POST``, ``PUT``, ``PATCH`` or ``DELETE`` must declare
   ``Content-Type: application/json``, else 415 (``unsupported-media-type``). A cross-site HTML
   form cannot send that type, and the other methods need a CORS preflight the API never grants.
3. **Claim routes** (``POST /api/auth/claim/options`` and ``…/finish``): 409
   (``claim-unavailable``) once an admin account exists, without looking at the token; else the
   device token (``DeviceAuth``): 401 ``claim-refused`` (with ``WWW-Authenticate``), 429
   (locked out, with ``Retry-After``) or 503 (no token hash configured).
4. **Session.** The ``__Host-sprinter`` cookie, when present and well formed, is looked up
   (``AccountStore.resolve_session``, in the threadpool). Routes outside ``PUBLIC_ROUTES`` and
   the claim need a session: 401 (``signed-out``) without one, and an ended session's cookie is
   cleared in that answer. A recovery-only session may use ``RECOVERY_ROUTES`` only: 403
   (``recovery-only``) elsewhere. A request to such a route that names an account in
   ``X-Sprinter-Account`` other than the session's gets 409 (``account-changed``), so a tab that
   missed a sign-in as someone else in another tab files nothing under the wrong account; the
   public routes never answer 409 for it (the auth state says whose session it is), and neither
   does sign-out, so a stale tab can always sign out. The session
   is put in the request scope for the routes. When the database cannot be read, 503.
5. **Declared size.** A ``Content-Length`` above the route's limit (``limits.body_limit``) gets
   413.

Then the request goes on, and the bytes the app reads are counted whatever the headers say
(chunked bodies included): the read that passes the limit raises ``BodyTooLarge``, a 413.

Every answer gets the security headers, and ``/api/`` answers ``Cache-Control: no-store`` unless
the route set its own. An exception no route handled becomes a 500 ``ApiError``; the log line
names its class and the route template only (no traceback: exception messages, pydantic
ones included, can hold request content). The access log records method, route template, status
and duration, never paths with values, query strings, bodies, cookies or usernames.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.requests import cookie_parser
from starlette.routing import BaseRoute, Match
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from sprinter_contracts.search import ErrorCode

from .accounts.store import AccountStore, Session
from .auth import DeviceAuth
from .errors import error_response
from .limits import body_limit
from .outcomes import StoreError

log = logging.getLogger("sprinter.api")
access_log = logging.getLogger("sprinter.access")

COOKIE = "__Host-sprinter"
ACCOUNT_HEADER = "x-sprinter-account"
SIGN_OUT = ("POST", "/api/auth/signout")
"""The account id the app believes it is signed in as (optional)."""
SESSION_SCOPE = "sprinter.session"
UNSAFE = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{43}$")

PUBLIC_ROUTES = frozenset(
    {
        ("GET", "/api/auth/state"),
        ("POST", "/api/auth/signup/options"),
        ("POST", "/api/auth/signup/finish"),
        ("POST", "/api/auth/signin/options"),
        ("POST", "/api/auth/signin/finish"),
        ("POST", "/api/auth/recover"),
        ("POST", "/api/auth/recover/link"),
    }
)
"""Routes that answer without a session (they may still read one)."""
CLAIM_ROUTES = frozenset({("POST", "/api/auth/claim/options"), ("POST", "/api/auth/claim/finish")})
"""Routes that need the device token while no admin exists."""
RECOVERY_ROUTES = frozenset(
    {
        ("GET", "/api/auth/state"),
        ("POST", "/api/auth/signout"),
        ("POST", "/api/account/passkeys/options"),
        ("POST", "/api/account/passkeys/finish"),
    }
)
"""What a recovery-only session may do."""
AUTH_DETAIL = {401: "unauthorised", 429: "too many failed attempts", 503: "not configured"}
AUTH_CODE: dict[int, ErrorCode] = {
    401: "claim-refused",
    429: "too-many-attempts",
    503: "not-configured",
}


class BodyTooLarge(HTTPException):
    """The request body passed its route's limit while it was being read."""

    def __init__(self) -> None:
        super().__init__(413, "body too large")


def origin_allowed(headers: Headers, public_origin: str | None) -> bool:
    if headers.get("sec-fetch-site") == "cross-site":
        return False
    origin = headers.get("origin")
    if origin is None:
        return True
    if public_origin:
        return origin.rstrip("/") == public_origin.rstrip("/")
    return origin.split("://", 1)[-1] == headers.get("host", "")


def declares_json(headers: Headers) -> bool:
    media = headers.get("content-type", "").split(";", 1)[0].strip().lower()
    return media == "application/json"


def client_of(scope: Scope) -> str:
    """The key per-address limits count by: the client's address (as uvicorn derives it from
    ``X-Forwarded-For`` behind the trusted proxy), or for IPv6 its /64 network, which one
    subscriber usually holds whole."""
    client = scope.get("client")
    if not client:
        return "unknown"
    address = str(client[0])
    if ":" in address:
        try:
            return str(ipaddress.IPv6Network(f"{address}/64", strict=False))
        except ValueError:
            return address
    return address


_untrusted_warned = False


def warn_untrusted_forwarding(scope: Scope, headers: Headers) -> None:
    """Log once when ``X-Forwarded-For`` arrives but the client address was not taken from it:
    uvicorn did not trust the peer (``FORWARDED_ALLOW_IPS``), so every client behind that proxy
    shares one address and every per-address limit becomes global."""
    global _untrusted_warned
    forwarded = headers.get("x-forwarded-for")
    if _untrusted_warned or not forwarded:
        return
    client = scope.get("client")
    peer = str(client[0]) if client else ""
    if peer not in {part.strip() for part in forwarded.split(",")}:
        _untrusted_warned = True
        log.warning(
            "X-Forwarded-For from a peer uvicorn does not trust: set SPRINTER_PROXY_IPS "
            "(FORWARDED_ALLOW_IPS) to the proxy's address or subnet"
        )


def session_token(headers: Headers) -> str | None:
    """The session cookie's token when it has the token's shape."""
    raw = headers.get("cookie")
    if not raw:
        return None
    token = cookie_parser(raw).get(COOKIE)
    return token if token is not None and _TOKEN.match(token) else None


def clear_cookie_header() -> str:
    return f"{COOKIE}=; Path=/; Max-Age=0; Secure; HttpOnly; SameSite=Strict"


def route_template(routes: Sequence[BaseRoute], scope: Scope) -> str:
    """The template of the route that handled this request, or of the one in ``routes`` that
    would have handled it (for requests refused before routing)."""
    route = scope.get("route")
    path = getattr(route, "path", None)
    if isinstance(path, str) and path:
        return path
    for candidate in routes:
        match, _ = candidate.matches(scope)
        if match is Match.FULL:
            found = getattr(candidate, "path", None)
            if isinstance(found, str) and found:
                return found
    return "/api/*" if scope["path"].startswith("/api/") else "/*"


@dataclass(frozen=True, slots=True)
class Refusal:
    status: int
    detail: str
    code: ErrorCode | None
    headers: dict[str, str]


class Guard:
    def __init__(
        self,
        app: ASGIApp,
        *,
        auth: DeviceAuth,
        accounts: AccountStore,
        public_origin: str | None,
        routes: Sequence[BaseRoute],
        headers: Mapping[str, str],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.app = app
        self._auth = auth
        self._accounts = accounts
        self._public_origin = public_origin
        self._routes = routes
        self._headers = dict(headers)
        self._clock = clock

    async def _refusal(self, scope: Scope, headers: Headers) -> Refusal | None:
        """Why an /api request must not reach the app (None: it may); sets the session."""
        method = scope["method"]
        warn_untrusted_forwarding(scope, headers)
        if not origin_allowed(headers, self._public_origin):
            return Refusal(403, "cross-origin request refused", "cross-origin", {})
        if method in UNSAFE and not declares_json(headers):
            return Refusal(
                415,
                "state-changing requests must be application/json",
                "unsupported-media-type",
                {},
            )
        key = (method, scope["path"])
        try:
            if key in CLAIM_ROUTES:
                if await run_in_threadpool(self._accounts.has_admin):
                    return Refusal(409, "an admin account exists", "claim-unavailable", {})
                decision = self._auth.check(client_of(scope), headers.get("authorization"))
                if decision.status != 200:
                    extra: dict[str, str] = {}
                    if decision.status == 401:
                        extra["WWW-Authenticate"] = "Bearer"
                    if decision.retry_after_s is not None:
                        extra["Retry-After"] = str(decision.retry_after_s)
                    code = AUTH_CODE[decision.status]
                    return Refusal(decision.status, AUTH_DETAIL[decision.status], code, extra)
            token = session_token(headers)
            session: Session | None = None
            if token is not None:
                session = await run_in_threadpool(
                    self._accounts.resolve_session, token, int(self._clock())
                )
        except StoreError as exc:
            log.error("account database unavailable: %s", exc)
            return Refusal(503, "the account database is unavailable", "failed", {})
        scope[SESSION_SCOPE] = session
        if key not in PUBLIC_ROUTES and key not in CLAIM_ROUTES:
            # Session routes only: the public ones (the auth state above all) tell the app whose
            # session it is, so they never refuse for this header.
            claimed = headers.get(ACCOUNT_HEADER)
            if (
                session is not None
                and claimed is not None
                and claimed != session.account.id
                and key != SIGN_OUT  # a stale tab can always sign out
            ):
                return Refusal(
                    409, "this tab is signed in as another account", "account-changed", {}
                )
            if session is None:
                extra = {"Set-Cookie": clear_cookie_header()} if token is not None else {}
                return Refusal(401, "signed out", "signed-out", extra)
            if session.recovery_only and key not in RECOVERY_ROUTES:
                return Refusal(
                    403, "a recovery session can only add a passkey", "recovery-only", {}
                )
        declared = headers.get("content-length")
        if declared is not None and (
            not declared.isdigit() or int(declared) > body_limit(method, scope["path"])
        ):
            return Refusal(413, "body too large", "body-too-large", {})
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        start = time.perf_counter()
        api = scope["path"].startswith("/api/")
        status = 500
        started = False

        async def send_with_headers(message: Message) -> None:
            nonlocal status, started
            if message["type"] == "http.response.start":
                started = True
                status = message["status"]
                out = MutableHeaders(scope=message)
                for name, value in self._headers.items():
                    out.setdefault(name, value)
                if api:
                    out.setdefault("Cache-Control", "no-store")
            await send(message)

        limit = body_limit(scope["method"], scope["path"])
        received = 0

        async def counted_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise BodyTooLarge
            return message

        try:
            refusal = await self._refusal(scope, Headers(scope=scope)) if api else None
            if refusal is not None:
                response = error_response(
                    refusal.status,
                    refusal.detail,
                    code=refusal.code,
                    headers=refusal.headers or None,
                )
                await response(scope, receive, send_with_headers)
                return
            await self.app(scope, counted_receive, send_with_headers)
        except Exception as exc:
            # Class and route template only: the message may hold request content.
            log.error(
                "%s %s failed (%s)",
                scope["method"],
                route_template(self._routes, scope),
                type(exc).__name__,
            )
            if not started:
                response = error_response(500, "internal error", code="failed")
                await response(scope, receive, send_with_headers)
        finally:
            access_log.info(
                "%s %s %d %.0fms",
                scope["method"],
                route_template(self._routes, scope),
                status,
                (time.perf_counter() - start) * 1000,
            )
