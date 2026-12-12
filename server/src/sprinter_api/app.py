"""Sprinter HTTP API (FastAPI). Internet-facing behind Nginx Proxy Manager; see docs/security.md.

Routes (all under ``/api`` need the device token):

- ``GET  /api/overlay``: latest realtime overlay (written by the worker; ETag, ``no-store``).
- ``POST /api/live``: ``LiveRequest`` -> ``LiveResponse`` from the NS journey endpoint (15 s cache).
  A POST so train numbers never appear in a URL or a proxy log.
- ``GET  /api/snapshot/manifest``: manifest of the current timetable snapshot.
- ``GET  /api/snapshot/{snapshot_id}/{file_name}``: one snapshot file listed in that snapshot's
  manifest (immutable, strong ETag).
- ``GET  /api/stations``: every station artefact as one validated JSON list (ETag).
- ``GET  /api/stations/{complex_id}``: one station artefact JSON.
- ``GET  /api/delay-model``: the rail delay model (CC BY 4.0, Rijden de Treinen).
- ``GET  /healthz``: liveness for the container healthcheck (no auth, no data).

Same-origin only: there is no CORS, and an ``/api/`` request with a cross-origin ``Origin`` or
``Sec-Fetch-Site: cross-site`` is refused (403). A POST needs a ``Content-Length`` of at most
``MAX_BODY_BYTES`` (else 413). Logs are technical: method, route *template*, status and
duration; never bodies, query strings or tokens.

Run: ``uvicorn --factory sprinter_api.app:create_app``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware

from sprinter_contracts.realtime import LiveRequest, LiveResponse
from sprinter_contracts.snapshot import SnapshotManifest
from sprinter_contracts.station import StationArtefact
from sprinter_data.logsetup import configure_logging
from sprinter_data.ns.client import NsApiError, NsClient
from sprinter_data.settings import DataPaths, Settings, load_settings

from .auth import DeviceAuth
from .live import LiveService

log = logging.getLogger("sprinter.api")
access_log = logging.getLogger("sprinter.access")

MAX_BODY_BYTES = 4096
_COMPLEX_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:._-]{0,79}$")
_SNAPSHOT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")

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


class _Digests:
    """SHA-256 ETags for files, recomputed only when size or mtime changes."""

    def __init__(self) -> None:
        self._cache: dict[Path, tuple[int, int, str]] = {}

    def etag(self, path: Path) -> str:
        st = path.stat()
        hit = self._cache.get(path)
        if hit is not None and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
            return hit[2]
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        self._cache[path] = (st.st_mtime_ns, st.st_size, digest)
        return digest


def station_file(stations_dir: Path, complex_id: str) -> Path:
    """Artefact file name: the complex id with ':' replaced by '_' (as the builder writes it)."""
    return stations_dir / f"{complex_id.replace(':', '_')}.json"


class _StationBundle:
    """All station artefacts as one validated JSON list, rebuilt only when a file changes."""

    def __init__(self, digests: _Digests) -> None:
        self._digests = digests
        self._key: tuple[tuple[str, str], ...] | None = None
        self._body = b"[]"
        self._etag = hashlib.sha256(b"[]").hexdigest()

    def get(self, stations_dir: Path) -> tuple[bytes, str]:
        files = sorted(stations_dir.glob("*.json")) if stations_dir.is_dir() else []
        key = tuple((f.name, self._digests.etag(f)) for f in files)
        if key != self._key:
            artefacts = [
                StationArtefact.model_validate_json(f.read_bytes()).model_dump(mode="json")
                for f in files
            ]
            self._body = json.dumps(artefacts, separators=(",", ":")).encode()
            self._etag = hashlib.sha256(self._body).hexdigest()
            self._key = key
        return self._body, self._etag


def _not_modified(request: Request, etag: str) -> bool:
    header = request.headers.get("if-none-match", "")
    return any(tag.strip() in (f'"{etag}"', "*") for tag in header.split(",") if tag.strip())


def _file(
    request: Request,
    path: Path,
    etag: str,
    *,
    media_type: str,
    cache_control: str = "no-cache",
) -> Response:
    headers = {"ETag": f'"{etag}"', "Cache-Control": cache_control}
    if _not_modified(request, etag):
        return Response(status_code=304, headers=headers)
    return FileResponse(path, media_type=media_type, headers=headers)


def _current_snapshot_dir(paths: DataPaths) -> Path | None:
    try:
        pointer = json.loads(paths.current_snapshot.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    name = pointer.get("dir") if isinstance(pointer, dict) else None
    if not isinstance(name, str) or not _SNAPSHOT_ID.match(name):
        return None
    folder = paths.snapshots / name
    return folder if (folder / "manifest.json").is_file() else None


def _client(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _origin_allowed(request: Request, public_origin: str | None) -> bool:
    if request.headers.get("sec-fetch-site") == "cross-site":
        return False
    origin = request.headers.get("origin")
    if origin is None:
        return True
    if public_origin:
        return origin.rstrip("/") == public_origin.rstrip("/")
    host = request.headers.get("host", "")
    return origin.split("://", 1)[-1] == host


def create_app(
    settings: Settings | None = None,
    *,
    ns_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    settings = settings or load_settings()
    configure_logging()
    paths = settings.paths
    token_hash = settings.sprinter_device_token_sha256
    auth = DeviceAuth(token_hash.get_secret_value() if token_hash else None)
    digests = _Digests()
    bundle = _StationBundle(digests)
    state: dict[str, Any] = {}

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        ns: NsClient | None = None
        if settings.ns_api_key is not None and settings.ns_api_key.get_secret_value().strip():
            ns = NsClient(settings.ns_api_key, transport=ns_transport)
            state["live"] = LiveService(ns)
        if not auth.configured:
            log.error("SPRINTER_DEVICE_TOKEN_SHA256 missing or invalid: /api refuses everything")
        try:
            yield
        finally:
            if ns is not None:
                await ns.aclose()

    app = FastAPI(
        title="Sprinter",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def guard(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        start = time.perf_counter()
        path = request.url.path
        response: Response
        if path.startswith("/api/") and not _origin_allowed(
            request, settings.sprinter_public_origin
        ):
            response = JSONResponse({"detail": "cross-origin request refused"}, status_code=403)
        elif request.method == "POST" and (
            "content-length" not in request.headers
            or not request.headers["content-length"].isdigit()
            or int(request.headers["content-length"]) > MAX_BODY_BYTES
        ):
            response = JSONResponse({"detail": "body missing or too large"}, status_code=413)
        else:
            response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        if path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        route = request.scope.get("route")
        template = getattr(route, "path", None) or ("/api/*" if path.startswith("/api/") else "/*")
        access_log.info(
            "%s %s %d %.0fms",
            request.method,
            template,
            response.status_code,
            (time.perf_counter() - start) * 1000,
        )
        return response

    app.add_middleware(GZipMiddleware, minimum_size=1024)

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Field locations only: never echo the submitted values back.
        where = sorted({".".join(str(p) for p in e.get("loc", ())) for e in exc.errors()})
        return JSONResponse({"detail": "invalid request", "fields": where}, status_code=422)

    def require_device(request: Request) -> None:
        decision = auth.check(_client(request), request.headers.get("authorization"))
        if decision.status == 200:
            return
        headers: dict[str, str] = {}
        if decision.status == 401:
            headers["WWW-Authenticate"] = "Bearer"
        if decision.retry_after_s is not None:
            headers["Retry-After"] = str(decision.retry_after_s)
        detail = {401: "unauthorised", 429: "too many failed attempts", 503: "not configured"}
        raise HTTPException(decision.status, detail[decision.status], headers=headers)

    api = APIRouter(prefix="/api", dependencies=[Depends(require_device)])

    @api.get("/overlay")
    def overlay(request: Request) -> Response:
        """The whole overlay (no parameters, so nothing about a journey). The app keeps it in
        memory only and revalidates it with If-None-Match: ``no-store`` keeps realtime data out
        of every HTTP cache, the ETag still makes the next request a cheap 304."""
        if not paths.overlay.is_file():
            raise HTTPException(503, "no realtime overlay yet")
        return _file(
            request,
            paths.overlay,
            digests.etag(paths.overlay),
            media_type="application/json",
            cache_control="no-store",
        )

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

    @api.get("/snapshot/manifest")
    def snapshot_manifest(request: Request) -> Response:
        folder = _current_snapshot_dir(paths)
        if folder is None:
            raise HTTPException(503, "no snapshot yet")
        manifest = folder / "manifest.json"
        return _file(request, manifest, digests.etag(manifest), media_type="application/json")

    @api.get("/snapshot/{snapshot_id}/{file_name}")
    def snapshot_file(request: Request, snapshot_id: str, file_name: str) -> Response:
        if not _SNAPSHOT_ID.match(snapshot_id):
            raise HTTPException(404, "unknown snapshot")
        folder = paths.snapshots / snapshot_id
        try:
            manifest = SnapshotManifest.model_validate_json(
                (folder / "manifest.json").read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            raise HTTPException(404, "unknown snapshot") from None
        entry = next((f for f in manifest.files if f.file == file_name), None)
        if entry is None or not (folder / entry.file).is_file():
            raise HTTPException(404, "unknown file")
        return _file(
            request,
            folder / entry.file,
            entry.sha256,
            media_type="application/vnd.apache.arrow.file",
            cache_control="private, max-age=31536000, immutable",
        )

    @api.get("/stations")
    def stations(request: Request) -> Response:
        """Every station artefact as one JSON list (what the app caches for offline use)."""
        body, etag = bundle.get(paths.stations)
        headers = {"ETag": f'"{etag}"', "Cache-Control": "no-cache"}
        if _not_modified(request, etag):
            return Response(status_code=304, headers=headers)
        return Response(content=body, media_type="application/json", headers=headers)

    @api.get("/stations/{complex_id}")
    def station(request: Request, complex_id: str) -> Response:
        if not _COMPLEX_ID.match(complex_id) or ".." in complex_id:
            raise HTTPException(404, "unknown station")
        path = station_file(paths.stations, complex_id)
        if path.parent.resolve() != paths.stations.resolve() or not path.is_file():
            raise HTTPException(404, "unknown station")
        return _file(request, path, digests.etag(path), media_type="application/json")

    @api.get("/delay-model")
    def delay_model(request: Request) -> Response:
        if not paths.delay_model.is_file():
            raise HTTPException(503, "no delay model yet")
        path = paths.delay_model
        return _file(request, path, digests.etag(path), media_type="application/json")

    app.include_router(api)

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    static = settings.sprinter_static_dir
    if static is not None and (static / "index.html").is_file():
        app.mount("/", StaticFiles(directory=static, html=True), name="pwa")
    return app
