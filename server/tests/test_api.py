"""HTTP API: sessions, the device token (claim routes only) and its throttling, same-origin
policy, the JSON content type, security headers, the static app, and /api/live against a mocked
NS API with its per-account limit and server-wide NS budget."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from api_helpers import AUTH, DEVICE, make_account, use_session
from ns_samples import JOURNEY_BODY, STATIONS_BODY
from sprinter_api.app import CSP, create_app
from sprinter_api.auth import DeviceAuth
from sprinter_api.limits import Limits, LimitSettings
from sprinter_api.live import journey_to_state, station_map
from sprinter_contracts.realtime import LiveResponse
from sprinter_data.settings import Settings

TOKEN = "device-token-for-tests"  # noqa: S105 - test fixture, not a secret
TOKEN_SHA = hashlib.sha256(TOKEN.encode()).hexdigest()
ORIGIN = "https://sprinter.example.org"
CLAIM = {"username": "first", "acceptPrivacy": True}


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
        _, token = make_account(c, "tester")
        use_session(c, token)
        yield c


# ---- auth ---------------------------------------------------------------------------------------


def test_health_needs_no_token_and_has_security_headers(client: TestClient) -> None:
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.headers["Content-Security-Policy"] == CSP
    assert "frame-ancestors 'none'" in CSP
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["Referrer-Policy"] == "no-referrer"
    # Decision D26: only the app's own pages may ask for the position, which stays on the phone.
    assert r.headers["Permissions-Policy"] == (
        "geolocation=(self), camera=(), microphone=(), payment=(), usb=()"
    )
    assert "access-control-allow-origin" not in r.headers


def test_api_requires_a_session(client: TestClient) -> None:
    assert client.get("/api/status").status_code == 200
    use_session(client, None)
    r = client.get("/api/status")
    assert (r.status_code, r.json()["code"]) == (401, "signed-out")
    assert r.headers["Cache-Control"] == "no-store"
    assert "set-cookie" not in r.headers
    # The device token is no session: it opens nothing but the claim.
    assert client.get("/api/status", headers=DEVICE).status_code == 401
    # A cookie that names no session is refused and cleared.
    use_session(client, "x" * 43)
    r = client.get("/api/status")
    assert r.status_code == 401
    assert r.headers["set-cookie"].startswith("__Host-sprinter=;")
    assert "Max-Age=0" in r.headers["set-cookie"]


def test_the_device_token_is_throttled_and_retired(tmp_path: Path) -> None:
    app = create_app(settings(tmp_path))
    with TestClient(app, base_url=ORIGIN) as c:
        r = c.post("/api/auth/claim/options", json=CLAIM, headers=AUTH)
        assert (r.status_code, r.headers["WWW-Authenticate"]) == (401, "Bearer")
        assert r.json()["code"] == "claim-refused"  # not "signed-out": no session is involved
        wrong = {**AUTH, "Authorization": "Bearer no"}
        for _ in range(3):
            assert c.post("/api/auth/claim/options", json=CLAIM, headers=wrong).status_code == 401
        r = c.post(
            "/api/auth/claim/options", json=CLAIM, headers={**AUTH, "Authorization": "Basic x"}
        )
        assert (r.status_code, r.json()["code"]) == (429, "too-many-attempts")
        assert int(r.headers["Retry-After"]) > 0
        # Locked out: even the right token is refused until the lockout ends.
        assert c.post("/api/auth/claim/options", json=CLAIM, headers=DEVICE).status_code == 429
    with TestClient(create_app(settings(tmp_path)), base_url=ORIGIN) as c:
        assert c.post("/api/auth/claim/options", json=CLAIM, headers=DEVICE).status_code == 200
        make_account(c, "admin-exists")  # the first account is the admin
        # Once an admin exists the token is refused, whatever it is.
        r = c.post("/api/auth/claim/options", json=CLAIM, headers=DEVICE)
        assert (r.status_code, r.json()["code"]) == (409, "claim-unavailable")
        assert c.get("/api/auth/state").json()["claimable"] is False


def test_the_claim_fails_closed_without_token_hash(tmp_path: Path) -> None:
    app = create_app(settings(tmp_path, sprinter_device_token_sha256=None))
    with TestClient(app, base_url=ORIGIN) as c:
        r = c.post("/api/auth/claim/options", json=CLAIM, headers=DEVICE)
        assert (r.status_code, r.json()["code"]) == (503, "not-configured")
        assert c.get("/api/auth/state").json() == {
            "account": None,
            "recoveryOnly": False,
            "stepUpUntil": None,
            "signUp": "unavailable",
            "claimable": False,
            "inactiveDays": 548,
            "auditDays": 365,
            "sessionIdleDays": 30,
            "sessionMaxDays": 180,
            "operator": {"name": None, "contact": None, "backupRetention": None, "proxyLogs": None},
        }


def test_state_changing_requests_must_be_json(client: TestClient) -> None:
    for method, path in (
        ("POST", "/api/live"),
        ("PUT", "/api/calibration/settings"),
        ("PATCH", "/api/outcomes/abc"),
        ("DELETE", "/api/outcomes/abc"),
        ("POST", "/api/auth/signin/options"),
    ):
        for content_type in (
            None,
            "text/plain",
            "application/x-www-form-urlencoded",
            "multipart/form-data; boundary=x",
            "application/jsonx",
        ):
            headers = {} if content_type is None else {"Content-Type": content_type}
            r = client.request(method, path, content=b"{}", headers=headers)
            assert (r.status_code, r.json()["code"]) == (415, "unsupported-media-type"), (
                method,
                path,
                content_type,
            )
    ok = client.post(
        "/api/auth/signin/options", headers={"Content-Type": "application/json; charset=utf-8"}
    )
    assert ok.status_code == 200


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
    for path in ("/api/status", "/api/auth/state"):
        r = client.get(path, headers={**AUTH, "Origin": "https://evil.example"})
        assert (r.status_code, r.json()["code"]) == (403, "cross-origin")
        r = client.get(path, headers={**AUTH, "Sec-Fetch-Site": "cross-site"})
        assert r.status_code == 403
        r = client.get(path, headers={**AUTH, "Origin": ORIGIN})
        assert r.status_code == 200  # allowed through
    # Every state-changing route is checked the same way, the public ones included.
    for path in ("/api/auth/signout", "/api/auth/signin/options", "/api/outcomes"):
        r = client.post(path, json={}, headers={"Origin": "https://evil.example"})
        assert r.status_code == 403, path


def test_same_host_origin_when_public_origin_unset(tmp_path: Path) -> None:
    app = create_app(settings(tmp_path, sprinter_public_origin=None))
    with TestClient(app, base_url="https://host.example") as c:
        _, token = make_account(c, "tester")
        use_session(c, token)
        ok = c.get("/api/status", headers={**AUTH, "Origin": "https://host.example"})
        assert ok.status_code == 200
        bad = c.get("/api/status", headers={**AUTH, "Origin": "https://other.example"})
        assert bad.status_code == 403
        # Passkeys need a known origin: without one only localhost gets them.
        r = c.post("/api/auth/signin/options", headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (503, "not-configured")
    with TestClient(app, base_url="http://localhost:8000") as c:
        r = c.post("/api/auth/signin/options", headers=AUTH)
        assert r.status_code == 200
        assert r.json()["publicKey"]["rpId"] == "localhost"


# ---- the static app ---------------------------------------------------------------------------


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
        assert c.get("/api/status").status_code == 401  # API still wins over the static mount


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
    client.delete("/api/outcomes/outcome-id-private?q=private", headers=AUTH)
    text = caplog.text
    assert "DELETE /api/outcomes/{outcome_id} 404" in text
    assert "POST /api/live 422" in text
    for secret in ("SECRET123", "private", TOKEN):
        assert secret not in text


def test_live_without_ns_key(tmp_path: Path) -> None:
    app = create_app(settings(tmp_path, ns_api_key=None))
    with TestClient(app, base_url=ORIGIN) as c:
        _, token = make_account(c, "tester")
        use_session(c, token)
        body = {"service_date": "20261214", "train_numbers": ["2820"]}
        assert c.post("/api/live", json=body, headers=AUTH).status_code == 503


def test_live_is_limited_per_account_and_by_a_server_wide_ns_budget(
    tmp_path: Path, ns: FakeNs
) -> None:
    limits = Limits.build(LimitSettings(live_per_account_minute=3, live_ns_calls_per_minute=4))
    app = create_app(settings(tmp_path), ns_transport=httpx.MockTransport(ns), limits=limits)
    with TestClient(app, base_url=ORIGIN) as c:
        _, a = make_account(c, "alice")
        _, b = make_account(c, "bob")
        use_session(c, a)
        body = {"service_date": "20261214", "train_numbers": ["2820"]}
        for _ in range(3):  # cached after the first: one journey call to NS
            assert c.post("/api/live", json=body, headers=AUTH).status_code == 200
        r = c.post("/api/live", json=body, headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (429, "rate-limited")
        assert int(r.headers["Retry-After"]) > 0
        # Another account has its own limit, but shares the NS budget: stations + 2820 were 2
        # calls, two new trains are 2 more, and the next new train finds the budget spent.
        use_session(c, b)
        two = {"service_date": "20261214", "train_numbers": ["1", "2"]}
        assert c.post("/api/live", json=two, headers=AUTH).status_code == 200
        r = c.post("/api/live", json={**two, "train_numbers": ["3"]}, headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (429, "rate-limited")
        assert ns.calls.count("/reisinformatie-api/api/v2/journey") == 3
        # Cached answers cost nothing.
        assert c.post("/api/live", json=body, headers=AUTH).status_code == 200


def test_one_account_cannot_spend_the_whole_ns_budget(tmp_path: Path, ns: FakeNs) -> None:
    limits = Limits.build(
        LimitSettings(
            live_per_account_minute=100,
            live_ns_calls_per_minute=60,
            live_ns_calls_per_account_minute=3,
        )
    )
    app = create_app(settings(tmp_path), ns_transport=httpx.MockTransport(ns), limits=limits)
    with TestClient(app, base_url=ORIGIN) as c:
        _, a = make_account(c, "alice")
        _, b = make_account(c, "bob")
        use_session(c, a)
        two = {"service_date": "20261214", "train_numbers": ["1", "2"]}
        assert c.post("/api/live", json=two, headers=AUTH).status_code == 200  # stations + 2
        r = c.post("/api/live", json={**two, "train_numbers": ["3"]}, headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (429, "rate-limited")  # alice's share
        assert c.post("/api/live", json=two, headers=AUTH).status_code == 200  # cached: free
        use_session(c, b)
        r = c.post("/api/live", json={**two, "train_numbers": ["3"]}, headers=AUTH)
        assert r.status_code == 200  # the server's budget is far from spent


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


def test_live_calls_ns_once_per_train_and_caches_its_refusals(tmp_path: Path, ns: FakeNs) -> None:
    import asyncio

    from sprinter_api.live import LiveService
    from sprinter_data.ns.client import NsApiError, NsClient

    gate = asyncio.Event()
    calls: list[str] = []

    class SlowNs:
        def __init__(self) -> None:
            self.client = NsClient(SecretStr("k"), transport=httpx.MockTransport(ns))

        async def get(self, path: str, params: dict[str, str]) -> object:
            return await self.client.get(path, params)

        async def journey(self, number: str, **kw: object) -> object:
            calls.append(number)
            if number == "1":
                await gate.wait()  # NS is slow for train 1
            if number == "404":
                raise NsApiError("/journey", 404, "x")
            return await self.client.journey(number, **kw)  # type: ignore[arg-type]

    async def run() -> None:
        service = LiveService(SlowNs())  # type: ignore[arg-type]
        slow = asyncio.create_task(service.train("20261214", "1"))
        await asyncio.sleep(0.05)
        # Another train is not held up by the slow one.
        other = await asyncio.wait_for(service.train("20261214", "2820"), 5)
        assert other.train_number == "2820"
        gate.set()
        await slow
        for _ in range(3):  # NS's refusal is remembered for a while
            try:
                await service.train("20261214", "404")
            except NsApiError:
                pass
        assert calls.count("404") == 1

    asyncio.run(run())
