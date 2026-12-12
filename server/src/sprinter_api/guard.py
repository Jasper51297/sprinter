"""The outermost layer of the API (an ASGI middleware): origin, device token, body size, headers,
errors and the access log, in that order, before any route code runs.

For every ``/api/`` request, before a single body byte is read:

1. **Origin.** A cross-site request (``Sec-Fetch-Site: cross-site``, or an ``Origin`` other
   than ``SPRINTER_PUBLIC_ORIGIN``, or with that setting empty, other than the request's own
   ``Host``) gets 403.
2. **Device token.** ``DeviceAuth`` checks ``Authorization: Bearer …`` and the failed-login
   lockout: 401 (with ``WWW-Authenticate``), 429 (locked out, with ``Retry-After``) or 503 (no
   token hash configured). The routes run only after this check.
3. **Declared size.** A ``Content-Length`` above the route's limit (``limits.body_limit``) gets
   413.

Then the request goes on, and the bytes the app reads are counted whatever the headers say
(chunked bodies included): the read that passes the limit raises ``BodyTooLarge``, a 413.

Every answer gets the security headers, and ``/api/`` answers ``Cache-Control: no-store`` unless
the route set its own. An exception no route handled becomes a 500 ``ApiError``; the log line
names its class and the route template only (no traceback: exception messages, pydantic
ones included, can hold request content). The access log records method, route template, status
and duration, never paths with values, query strings or bodies.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping, Sequence

from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.routing import BaseRoute, Match
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .auth import DeviceAuth
from .errors import error_response
from .limits import body_limit

log = logging.getLogger("sprinter.api")
access_log = logging.getLogger("sprinter.access")

AUTH_DETAIL = {401: "unauthorised", 429: "too many failed attempts", 503: "not configured"}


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


def client_of(scope: Scope) -> str:
    client = scope.get("client")
    return str(client[0]) if client else "unknown"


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


class Guard:
    def __init__(
        self,
        app: ASGIApp,
        *,
        auth: DeviceAuth,
        public_origin: str | None,
        routes: Sequence[BaseRoute],
        headers: Mapping[str, str],
    ) -> None:
        self.app = app
        self._auth = auth
        self._public_origin = public_origin
        self._routes = routes
        self._headers = dict(headers)

    def _refusal(self, scope: Scope, headers: Headers) -> tuple[int, str, dict[str, str]] | None:
        """Status, detail and headers when an /api request must not reach the app."""
        if not origin_allowed(headers, self._public_origin):
            return 403, "cross-origin request refused", {}
        decision = self._auth.check(client_of(scope), headers.get("authorization"))
        if decision.status != 200:
            extra: dict[str, str] = {}
            if decision.status == 401:
                extra["WWW-Authenticate"] = "Bearer"
            if decision.retry_after_s is not None:
                extra["Retry-After"] = str(decision.retry_after_s)
            return decision.status, AUTH_DETAIL[decision.status], extra
        declared = headers.get("content-length")
        if declared is not None and (
            not declared.isdigit() or int(declared) > body_limit(scope["method"], scope["path"])
        ):
            return 413, "body too large", {}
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
            refusal = self._refusal(scope, Headers(scope=scope)) if api else None
            if refusal is not None:
                code, detail, extra = refusal
                response = error_response(
                    code,
                    detail,
                    code="body-too-large" if code == 413 else None,
                    headers=extra or None,
                )
                await response(scope, receive, send_with_headers)
                return
            if api:
                scope["sprinter.device"] = True  # read by the routes' require_device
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
