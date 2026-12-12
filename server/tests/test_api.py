"""HTTP API: device-token auth and throttling, same-origin policy, security headers, file
endpoints with ETags, and /api/live against a mocked NS API."""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from ns_samples import JOURNEY_BODY, STATIONS_BODY
from sprinter_api.app import CSP, create_app
from sprinter_api.auth import DeviceAuth
from sprinter_api.live import journey_to_state, station_map
from sprinter_contracts.realtime import (
    FeedSource,
    LiveResponse,
    RealtimeOverlay,
    StopUpdate,
    TripUpdate,
)
from sprinter_data.settings import Settings

REPO = Path(__file__).resolve().parents[2]
SAMPLE = REPO / "data/fixtures/snapshots/contract-sample"
TOKEN = "device-token-for-tests"  # noqa: S105 - test fixture, not a secret
TOKEN_SHA = hashlib.sha256(TOKEN.encode()).hexdigest()
AUTH = {"Authorization": f"Bearer {TOKEN}"}
ORIGIN = "https://sprinter.example.org"


def settings(tmp_path: Path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "ns_api_key": SecretStr("ns-key-for-tests"),
        "sprinter_device_token_sha256": SecretStr(TOKEN_SHA),
        "sprinter_public_origin": ORIGIN,
        "sprinter_data_dir": tmp_path,
        "ovapi_user_agent_contact": "ops@example.org",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


class FakeNs:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.journey_status = 200
        self.fail: type[Exception] | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request.url.path)
        if self.fail is not None:
            raise self.fail("boom")
        if request.url.path.endswith("/stations"):
            return httpx.Response(200, json=STATIONS_BODY)
        if self.journey_status != 200:
            return httpx.Response(self.journey_status, json={"code": "x"})
        return httpx.Response(200, json=JOURNEY_BODY)


@pytest.fixture
def ns() -> FakeNs:
    return FakeNs()


@pytest.fixture
def client(tmp_path: Path, ns: FakeNs) -> Iterator[TestClient]:
    app = create_app(settings(tmp_path), ns_transport=httpx.MockTransport(ns))
    with TestClient(app, base_url="https://sprinter.example.org") as c:
        yield c


# ---- auth ---------------------------------------------------------------------------------------


def test_health_needs_no_token_and_has_security_headers(client: TestClient) -> None:
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.headers["Content-Security-Policy"] == CSP
    assert "frame-ancestors 'none'" in CSP
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["Referrer-Policy"] == "no-referrer"
    assert "geolocation=()" in r.headers["Permissions-Policy"]  # the app never asks for location
    assert "access-control-allow-origin" not in r.headers


def test_api_requires_token_and_throttles_failures(client: TestClient) -> None:
    r = client.get("/api/delay-model")
    assert r.status_code == 401
    assert r.headers["WWW-Authenticate"] == "Bearer"
    assert r.headers["Cache-Control"] == "no-store"
    for _ in range(3):
        assert client.get("/api/delay-model", headers={"Authorization": "Bearer no"}).status_code
    r = client.get("/api/delay-model", headers={"Authorization": "Basic abc"})
    assert r.status_code == 429
    assert int(r.headers["Retry-After"]) > 0
    # Locked out: even the right token is refused until the lockout ends.
    assert client.get("/api/delay-model", headers=AUTH).status_code == 429


def test_api_fails_closed_without_token_hash(tmp_path: Path) -> None:
    app = create_app(settings(tmp_path, sprinter_device_token_sha256=None))
    with TestClient(app) as c:
        assert c.get("/api/delay-model", headers=AUTH).status_code == 503


def test_device_auth_unit() -> None:
    now = [0.0]
    auth = DeviceAuth(TOKEN_SHA.upper(), max_failures=2, lockout_s=10, clock=lambda: now[0])
    assert auth.check("a", f"Bearer {TOKEN}").status == 200
    assert auth.check("a", "Bearer " + "x" * 600).status == 401
    assert auth.check("a", None).status == 429
    now[0] = 11
    assert auth.check("a", f"bearer {TOKEN}").status == 200
    assert DeviceAuth("not-hex").configured is False
    assert DeviceAuth(None).check("a", None).status == 503


def test_cross_origin_requests_are_refused(client: TestClient) -> None:
    r = client.get("/api/delay-model", headers={**AUTH, "Origin": "https://evil.example"})
    assert r.status_code == 403
    r = client.get("/api/delay-model", headers={**AUTH, "Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403
    r = client.get("/api/delay-model", headers={**AUTH, "Origin": ORIGIN})
    assert r.status_code == 503  # allowed through; no model in the empty data dir


def test_same_host_origin_when_public_origin_unset(tmp_path: Path) -> None:
    app = create_app(settings(tmp_path, sprinter_public_origin=None))
    with TestClient(app, base_url="https://host.example") as c:
        ok = c.get("/api/delay-model", headers={**AUTH, "Origin": "https://host.example"})
        assert ok.status_code == 503
        bad = c.get("/api/delay-model", headers={**AUTH, "Origin": "https://other.example"})
        assert bad.status_code == 403


# ---- file endpoints -----------------------------------------------------------------------------


def test_overlay_and_delay_model_with_etags(client: TestClient, tmp_path: Path) -> None:
    assert client.get("/api/overlay", headers=AUTH).status_code == 503
    overlay = tmp_path / "runtime" / "overlay.json"
    overlay.parent.mkdir(parents=True)
    overlay.write_text('{"trips": []}', encoding="utf-8")
    r = client.get("/api/overlay", headers=AUTH)
    assert r.status_code == 200
    assert r.json() == {"trips": []}
    etag = r.headers["ETag"]
    assert etag == f'"{hashlib.sha256(overlay.read_bytes()).hexdigest()}"'
    assert r.headers["Cache-Control"] == "no-store"  # realtime: memory only on the phone
    again = client.get("/api/overlay", headers={**AUTH, "If-None-Match": etag})
    assert again.status_code == 304
    assert client.get("/api/overlay", headers={**AUTH, "If-None-Match": '"x"'}).status_code == 200

    model = tmp_path / "models" / "delay-model.json"
    model.parent.mkdir(parents=True)
    model.write_text("{}", encoding="utf-8")
    assert client.get("/api/delay-model", headers=AUTH).status_code == 200


def _overlay_json(trips: int, as_of: int = 1_797_000_000) -> str:
    overlay = RealtimeOverlay(
        as_of=as_of,
        snapshot_id="tt2027_20261214",
        sources=[FeedSource(name="KV7", feed_timestamp=as_of - 5, fetched_at=as_of - 2)],
        trips=[
            TripUpdate(
                trip_id=f"T_IC{3500 + i}@20261214",
                stops=[StopUpdate(seq=2, arrival_delay_s=120), StopUpdate(seq=3, skipped=True)],
            )
            for i in range(trips)
        ],
    )
    return json.dumps(overlay.model_dump(mode="json"), separators=(",", ":"), sort_keys=True)


def test_overlay_for_searches_gzip_conditional_and_never_stored(
    client: TestClient, tmp_path: Path
) -> None:
    """What the app relies on before every search: the whole overlay, compressed, revalidated
    with If-None-Match (304 without a body) and never written to an HTTP cache."""
    path = tmp_path / "runtime" / "overlay.json"
    path.parent.mkdir(parents=True)
    path.write_text(_overlay_json(300), encoding="utf-8")
    gzip = {**AUTH, "Accept-Encoding": "gzip"}

    r = client.get("/api/overlay", headers=gzip)
    assert r.status_code == 200
    assert r.headers["Content-Encoding"] == "gzip"
    assert r.num_bytes_downloaded < path.stat().st_size // 5  # bytes on the wire
    assert r.headers["Cache-Control"] == "no-store"
    assert RealtimeOverlay.model_validate(r.json()).model_dump_json() == (
        RealtimeOverlay.model_validate_json(path.read_bytes()).model_dump_json()
    )
    etag = r.headers["ETag"]
    assert etag == f'"{hashlib.sha256(path.read_bytes()).hexdigest()}"'  # compression-independent

    same = client.get("/api/overlay", headers={**gzip, "If-None-Match": etag})
    assert same.status_code == 304
    assert same.content == b""
    assert same.headers["ETag"] == etag
    assert same.headers["Cache-Control"] == "no-store"

    # The worker publishes a newer overlay: a new ETag, the full body again.
    path.write_text(_overlay_json(301, as_of=1_797_000_060), encoding="utf-8")
    newer = client.get("/api/overlay", headers={**gzip, "If-None-Match": etag})
    assert newer.status_code == 200
    assert newer.headers["ETag"] != etag
    assert newer.json()["as_of"] == 1_797_000_060

    # No query string is needed or used: the request says nothing about a journey.
    assert client.get("/api/overlay", headers=gzip).json() == newer.json()


def test_snapshot_manifest_and_files(client: TestClient, tmp_path: Path) -> None:
    assert client.get("/api/snapshot/manifest", headers=AUTH).status_code == 503
    snapshots = tmp_path / "runtime" / "snapshots"
    shutil.copytree(SAMPLE, snapshots / "contract-sample-v1")
    (snapshots / "current.json").write_text(
        json.dumps({"snapshot_id": "contract-sample-v1", "dir": "contract-sample-v1"}),
        encoding="utf-8",
    )
    r = client.get("/api/snapshot/manifest", headers=AUTH)
    assert r.status_code == 200
    manifest = r.json()
    entry = manifest["files"][0]
    url = f"/api/snapshot/{manifest['snapshot_id']}/{entry['file']}"
    f = client.get(url, headers=AUTH)
    assert f.status_code == 200
    assert f.headers["ETag"] == f'"{entry["sha256"]}"'
    assert "immutable" in f.headers["Cache-Control"]
    assert hashlib.sha256(f.content).hexdigest() == entry["sha256"]
    assert client.get(url, headers={**AUTH, "If-None-Match": f.headers["ETag"]}).status_code == 304
    assert (
        client.get("/api/snapshot/contract-sample-v1/expected.json", headers=AUTH).status_code
        == 404
    )
    assert client.get("/api/snapshot/nope/trips.arrow", headers=AUTH).status_code == 404
    assert client.get("/api/snapshot/.hidden/trips.arrow", headers=AUTH).status_code == 404

    (snapshots / "current.json").write_text('{"dir": "../etc"}', encoding="utf-8")
    assert client.get("/api/snapshot/manifest", headers=AUTH).status_code == 503


def _artefact(complex_id: str) -> str:
    return json.dumps(
        {
            "format_version": 1,
            "complex_id": complex_id,
            "name": "Utrecht Centraal",
            "coverage": "heuristic",
            "builder_version": "test",
            "on_platform_default_m": 20,
            "platforms": [],
            "pairs": [],
        }
    )


def test_station_artefacts(client: TestClient, tmp_path: Path) -> None:
    stations = tmp_path / "stations"
    stations.mkdir()
    # Files use the stations builder's naming: ':' in the complex id becomes '_'.
    (stations / "stoparea_ut.json").write_text(_artefact("stoparea:ut"), encoding="utf-8")
    r = client.get("/api/stations/stoparea:ut", headers=AUTH)
    assert r.status_code == 200
    assert r.json()["complex_id"] == "stoparea:ut"
    assert client.get("/api/stations/stoparea:rtd", headers=AUTH).status_code == 404
    assert client.get("/api/stations/a..b", headers=AUTH).status_code == 404
    assert client.get("/api/stations/%2e%2e%2fsecret", headers=AUTH).status_code == 404


def test_static_pwa_is_served_with_csp(tmp_path: Path) -> None:
    static = tmp_path / "dist"
    static.mkdir()
    (static / "index.html").write_text("<!doctype html><title>Sprinter</title>", encoding="utf-8")
    app = create_app(settings(tmp_path, sprinter_static_dir=static))
    with TestClient(app) as c:
        r = c.get("/")
        assert r.status_code == 200
        assert "Sprinter" in r.text
        assert r.headers["Content-Security-Policy"] == CSP
        assert c.get("/api/overlay").status_code == 401  # API still wins over the static mount


# ---- /api/live ----------------------------------------------------------------------------------


def test_live_returns_contract_and_caches(client: TestClient, ns: FakeNs) -> None:
    body = {"service_date": "20261214", "train_numbers": ["2820"]}
    r = client.post("/api/live", json=body, headers=AUTH)
    assert r.status_code == 200
    live = LiveResponse.model_validate(r.json())
    train = live.trains[0]
    assert train.source == "ns"
    assert [s.station_code for s in train.stops] == ["ut", "asd"]
    assert train.stops[0].actual_platform == "7"
    assert train.stops[1].cancelled is True
    assert r.headers["Cache-Control"] == "no-store"
    client.post("/api/live", json=body, headers=AUTH)
    assert ns.calls.count("/reisinformatie-api/api/v2/journey") == 1
    assert ns.calls.count("/reisinformatie-api/api/v2/stations") == 1


def test_live_errors(client: TestClient, ns: FakeNs, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    bad = client.post(
        "/api/live", json={"service_date": "x", "train_numbers": ["SECRET123"]}, headers=AUTH
    )
    assert bad.status_code == 422
    assert "SECRET123" not in bad.text
    big = client.post(
        "/api/live",
        content=b"{" + b" " * 5000 + b"}",
        headers={**AUTH, "Content-Type": "application/json"},
    )
    assert big.status_code == 413
    ns.journey_status = 404
    body = {"service_date": "20261214", "train_numbers": ["1"]}
    assert client.post("/api/live", json=body, headers=AUTH).status_code == 404
    ns.journey_status = 500
    body = {"service_date": "20261214", "train_numbers": ["2"]}
    assert client.post("/api/live", json=body, headers=AUTH).status_code == 502
    ns.fail = httpx.ConnectError
    body = {"service_date": "20261214", "train_numbers": ["3"]}
    assert client.post("/api/live", json=body, headers=AUTH).status_code == 504
    # Technical logs only: route templates, never bodies, query strings or tokens.
    client.get("/api/stations/stoparea:ut?q=private", headers=AUTH)
    text = caplog.text
    assert "/api/stations/{complex_id}" in text
    assert "POST /api/live 422" in text
    for secret in ("SECRET123", "private", TOKEN, "stoparea:ut"):
        assert secret not in text


def test_live_without_ns_key(tmp_path: Path) -> None:
    app = create_app(settings(tmp_path, ns_api_key=None))
    with TestClient(app) as c:
        body = {"service_date": "20261214", "train_numbers": ["2820"]}
        assert c.post("/api/live", json=body, headers=AUTH).status_code == 503


def test_journey_normalisation_edge_cases() -> None:
    assert station_map({"payload": [{"UICCode": "1"}]}) == {}
    state = journey_to_state(
        {"payload": {"stops": [{"stop": None, "departures": [{"plannedTrack": "1"}]}, "x"]}},
        train_number="1",
        service_date="20261214",
        fetched_at=0,
        uic={},
    )
    assert state.stops[0].station_code == "uic:unknown"
    bad_time = journey_to_state(
        {"payload": {"stops": [{"stop": {"uicCode": "9"}, "arrivals": [{"plannedTime": "bad"}]}]}},
        train_number="1",
        service_date="20261214",
        fetched_at=0,
        uic={},
    )
    assert bad_time.stops[0].planned_arrival is None
    assert journey_to_state(None, train_number="1", service_date="20261214", fetched_at=0, uic={})


def test_station_bundle_lists_validated_artefacts_with_etag(
    client: TestClient, tmp_path: Path
) -> None:
    stations = tmp_path / "stations"
    stations.mkdir()
    assert client.get("/api/stations", headers=AUTH).json() == []
    (stations / "stoparea_ut.json").write_text(_artefact("stoparea:ut"), encoding="utf-8")
    (stations / "stoparea_rtd.json").write_text(_artefact("stoparea:rtd"), encoding="utf-8")
    r = client.get("/api/stations", headers=AUTH)
    assert r.status_code == 200
    assert [a["complex_id"] for a in r.json()] == ["stoparea:rtd", "stoparea:ut"]
    etag = r.headers["etag"]
    again = client.get("/api/stations", headers={**AUTH, "If-None-Match": etag})
    assert again.status_code == 304
    (stations / "stoparea_ut.json").write_text(_artefact("stoparea:ut2"), encoding="utf-8")
    changed = client.get("/api/stations", headers={**AUTH, "If-None-Match": etag})
    assert changed.status_code == 200 and changed.headers["etag"] != etag
    assert client.get("/api/stations").status_code == 401  # token required like every /api route
