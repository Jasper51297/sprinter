"""The guard and the error paths: the session (and the device token on the claim routes)
checked before any body byte is read, body limits by counted bytes (chunked too), contentless
500s, 422s without caller-chosen keys, the outcome caps (a full store exports, every export
imports), outcome ids, and DeviceAuth under threads."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.routing import APIRoute
from pydantic import ValidationError

from api_helpers import (
    AUTH,
    DEVICE,
    NOW,
    SAMPLE,
    SAMPLE_ID,
    account_id,
    install_snapshot,
    make_account,
    running_app,
    services,
    settings,
)
from sprinter_api.app import create_app
from sprinter_api.auth import DeviceAuth
from sprinter_api.errors import field_path
from sprinter_api.guard import CLAIM_ROUTES, COOKIE, PUBLIC_ROUTES, Guard
from sprinter_api.limits import (
    DEFAULT_BODY_BYTES,
    IMPORT_BODY_BYTES,
    OUTCOME_BODY_BYTES,
    ROUTING_BODY_BYTES,
    body_limit,
)
from sprinter_api.outcomes import MAX_STORED, OutcomeStore
from sprinter_contracts.outcome import (
    BREAKDOWN_TERMS,
    MAX_RECORDS,
    OutcomeExport,
    OutcomeRecord,
)
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.serialize import to_json

RUNNING = to_json(DEFAULT_PROFILES["running"])
SAMPLE_1400 = 1796994000  # 2026-12-11 14:00 Europe/Amsterdam
JSON = {"Content-Type": "application/json"}


def record(outcome_id: str, *, worst: bool = False) -> dict[str, Any]:
    """A realistic record, or (``worst``) one of the largest size the contract allows."""
    if worst:
        # The longest JSON numbers within the bounds: 17 significant digits and a 3-digit
        # exponent, negative where the field allows it.
        big = -1.2345678901234567e-300
        positive = 1.2345678901234567e-300
        return {
            "id": outcome_id.ljust(64, "x"),
            "at": 2**32 - 1,
            "transfer": {
                "complex_id": "a" * 64, "from_platform_id": "b" * 64, "to_platform_id": "c" * 64,
                "inbound_trip_id": "d" * 64, "onward_trip_id": "e" * 64,
                "service_date": "20261214", "inbound_arrival": 2**32 - 1,
            },
            "profile_id": "relaxed",
            "predicted": {
                "needed_s": positive, "available_s": big,
                "breakdown": dict.fromkeys(BREAKDOWN_TERMS, big),
                "personal": {"movement_s": positive, "fixed_s": positive},
            },
            "outcome": "missed",
            "spare_s": -600,
            "live": {
                "platform_code": "f" * 16, "platform_changed": False,
                "available_s": big, "needed_s": positive, "movement_s": positive,
                "age_s": 2**32 - 1,
            },
        }  # fmt: skip
    return {
        "id": outcome_id,
        "at": 1797235380,
        "transfer": {
            "complex_id": "stoparea:17894", "from_platform_id": "2860697",
            "to_platform_id": "2860716", "inbound_trip_id": "399185453@20261214",
            "onward_trip_id": "404002614@20261214", "service_date": "20261214",
        },
        "profile_id": "running",
        "predicted": {
            "needed_s": 59.178977272727266, "available_s": 120,
            "breakdown": {
                "alight": 8, "on_platform": 6.25, "horizontal": 24.156249999999996,
                "vertical": 17.772727272727273, "gates": 0, "door_lead": 0, "reserve": 3,
                "calibration": 0,
            },
        },
        "outcome": "just",
        "spare_s": 12,
    }  # fmt: skip


# ---- 1. authentication comes before the body ---------------------------------------------------


def asgi_call(app: Any, scope: dict[str, Any], chunks: list[bytes]) -> tuple[int, int]:
    """Call the ASGI app directly; returns (status, number of times it read the body)."""
    reads = 0
    pending = list(chunks)

    async def receive() -> dict[str, Any]:
        nonlocal reads
        reads += 1
        body = pending.pop(0) if pending else b""
        return {"type": "http.request", "body": body, "more_body": bool(pending)}

    status = 0

    async def send(message: dict[str, Any]) -> None:
        nonlocal status
        if message["type"] == "http.response.start":
            status = message["status"]

    asyncio.run(app(scope, receive, send))
    return status, reads


def http_scope(method: str, path: str, headers: dict[str, str]) -> dict[str, Any]:
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "https",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        "client": ("203.0.113.7", 50000),
        "server": ("sprinter.example.org", 443),
    }


def test_an_unauthenticated_body_is_never_read(tmp_path: Path) -> None:
    app = create_app(settings(tmp_path))
    body = [b"{" + b" " * (1 << 20)] * 4 + [b"}"]
    size = str(sum(map(len, body)))
    for path in ("/api/outcomes/import", "/api/search", "/api/outcomes", "/api/profiles"):
        scope = http_scope("POST", path, {**JSON, "Content-Length": size})
        assert asgi_call(app, scope, body) == (401, 0), path
        cookie = {**JSON, "Content-Length": size, "Cookie": f"{COOKIE}={'x' * 43}"}
        assert asgi_call(app, http_scope("POST", path, cookie), body) == (401, 0), path
    # The claim with a wrong token, locked out after five failures: 429, still without reading.
    wrong = {**JSON, "Content-Length": size, "Authorization": "Bearer wrong"}
    for _ in range(4):
        asgi_call(app, http_scope("POST", "/api/auth/claim/options", wrong), body)
    claim = http_scope("POST", "/api/auth/claim/finish", wrong)
    assert asgi_call(app, claim, body) == (429, 0)
    # A session with a declared size over the route's limit: 413, still without reading.
    _, token = make_account(app, "tester")
    other = {**JSON, "Content-Length": str(ROUTING_BODY_BYTES + 1), "Cookie": f"{COOKIE}={token}"}
    scope = {**http_scope("POST", "/api/search", other), "client": ("203.0.113.8", 1)}
    assert asgi_call(app, scope, body) == (413, 0)
    # The public routes have small limits of their own: 413 without reading.
    public = {**JSON, "Content-Length": size}
    for path in ("/api/auth/signup/finish", "/api/auth/recover", "/api/auth/signin/options"):
        assert asgi_call(app, http_scope("POST", path, public), body) == (413, 0), path


def test_malformed_bodies_without_a_session_get_401_or_429(tmp_path: Path) -> None:
    with running_app(tmp_path, signed_in=False) as (client, _):
        for path in ("/api/search", "/api/reestimate", "/api/outcomes", "/api/outcomes/import"):
            r = client.post(path, content=b"{not json", headers=JSON)
            assert (r.status_code, r.json()["code"]) == (401, "signed-out"), path
            assert r.headers["Cache-Control"] == "no-store"
        bad = {**JSON, "Authorization": "Bearer wrong"}
        for _ in range(5):
            client.post("/api/auth/claim/options", content=b"[1,2", headers=bad)
        r = client.post("/api/auth/claim/finish", content=b"{bad", headers=DEVICE)
        assert r.status_code == 429
        assert int(r.headers["Retry-After"]) > 0


def test_every_api_route_needs_a_session(tmp_path: Path) -> None:
    app = create_app(settings(tmp_path))
    guard = next(m for m in app.user_middleware if m.cls is Guard)
    routes = [
        r for r in guard.kwargs["routes"] if isinstance(r, APIRoute) and r.path.startswith("/api/")
    ]
    covered = set()
    for n, route in enumerate(routes):
        path = route.path
        for name in ("outcome_id", "passkey_id", "session_id", "account_id", "link_id"):
            path = path.replace("{" + name + "}", "abcdefghijklmnopqrstuv")
        for method in sorted(route.methods):
            if (method, route.path) in PUBLIC_ROUTES | CLAIM_ROUTES:
                continue
            scope = {
                **http_scope(method, path, {**JSON, "Content-Length": "2"}),
                "client": (f"203.0.113.{n}", 40000),
            }
            assert asgi_call(app, scope, [b"{}"]) == (401, 0), (method, route.path)
            covered.add((method, route.path))
    assert {
        ("GET", "/api/outcomes"), ("POST", "/api/outcomes"),
        ("PATCH", "/api/outcomes/{outcome_id}"), ("DELETE", "/api/outcomes/{outcome_id}"),
        ("GET", "/api/outcomes/export"), ("POST", "/api/outcomes/import"),
        ("POST", "/api/search"), ("POST", "/api/reestimate"), ("GET", "/api/status"),
        ("GET", "/api/station-options"), ("POST", "/api/live"),
        ("GET", "/api/calibration"), ("GET", "/api/calibration/settings"),
        ("PUT", "/api/calibration/settings"),
        ("POST", "/api/auth/signout"), ("POST", "/api/auth/step-up/options"),
        ("POST", "/api/auth/step-up/finish"),
        ("POST", "/api/account/passkeys/options"), ("POST", "/api/account/passkeys/finish"),
        ("GET", "/api/account/passkeys"), ("PATCH", "/api/account/passkeys/{passkey_id}"),
        ("DELETE", "/api/account/passkeys/{passkey_id}"), ("GET", "/api/account/sessions"),
        ("DELETE", "/api/account/sessions/{session_id}"),
        ("POST", "/api/account/sessions/sign-out-others"),
        ("POST", "/api/account/recovery-codes"), ("GET", "/api/account/export"),
        ("POST", "/api/account/delete"),
        ("GET", "/api/profiles"), ("PUT", "/api/profiles"), ("PUT", "/api/profiles/active"),
        ("GET", "/api/admin/accounts"), ("PUT", "/api/admin/accounts/{account_id}/disabled"),
        ("PUT", "/api/admin/accounts/{account_id}/role"),
        ("DELETE", "/api/admin/accounts/{account_id}"),
        ("POST", "/api/admin/accounts/{account_id}/recovery-link"),
        ("POST", "/api/admin/invites"), ("GET", "/api/admin/links"),
        ("DELETE", "/api/admin/links/{link_id}"), ("GET", "/api/admin/sign-up"),
        ("PUT", "/api/admin/sign-up"), ("GET", "/api/admin/audit"),
    } == covered  # fmt: skip
    # Paths under /api that no route serves are refused the same way.
    scope = {**http_scope("GET", "/api/nothing-here", {}), "client": ("203.0.113.250", 1)}
    assert asgi_call(app, scope, []) == (401, 0)
    # The public routes are exactly these (each answers without a session).
    assert {(m, p) for m, p in PUBLIC_ROUTES} == {
        ("GET", "/api/auth/state"), ("POST", "/api/auth/signup/options"),
        ("POST", "/api/auth/signup/finish"), ("POST", "/api/auth/signin/options"),
        ("POST", "/api/auth/signin/finish"), ("POST", "/api/auth/recover"),
        ("POST", "/api/auth/recover/link"),
    }  # fmt: skip


# ---- 2. body limits by counted bytes ------------------------------------------------------------


def chunks(total: int, *, prefix: bytes = b"[", piece: int = 8192) -> Iterator[bytes]:
    yield prefix
    sent = len(prefix)
    while sent < total:
        n = min(piece, total - sent)
        yield b"1," * (n // 2) + b" " * (n % 2)
        sent += n
    yield b"1]"


def test_chunked_bodies_are_counted(tmp_path: Path) -> None:
    install_snapshot(tmp_path, SAMPLE, SAMPLE_ID)
    with running_app(tmp_path) as (client, _):
        too_big = client.post(
            "/api/search", content=chunks(ROUTING_BODY_BYTES + 10_000), headers={**AUTH, **JSON}
        )
        assert (too_big.status_code, too_big.json()["code"]) == (413, "body-too-large")
        r = client.post(
            "/api/outcomes/import",
            content=chunks(IMPORT_BODY_BYTES + 100_000, piece=1 << 20),
            headers={**AUTH, **JSON},
        )
        assert r.status_code == 413

        # Within the limit, a chunked body is read and answered as usual.
        body = json.dumps(
            {"from": "stoparea:ut", "to": "stoparea:asd", "departAfter": SAMPLE_1400,
             "profileId": "running"}
        ).encode()  # fmt: skip
        ok = client.post(
            "/api/search", content=iter([body[:100], body[100:]]), headers={**AUTH, **JSON}
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["snapshotId"] == SAMPLE_ID

        # PATCH on the import path is an outcome edit: 16 KiB, not the import's 26 MiB.
        r = client.patch(
            "/api/outcomes/import", content=b"{" + b" " * 20_000 + b"}", headers={**AUTH, **JSON}
        )
        assert r.status_code == 413
        padded = json.dumps(
            {"from": "stoparea:ut", "to": "stoparea:asd", "departAfter": SAMPLE_1400,
             "profileId": "running"}
        )[:-1] + " " * 20_000 + "}"  # fmt: skip
        r = client.post("/api/search", content=padded, headers={**AUTH, **JSON})
        assert r.status_code == 200  # 20 KB: over the default 4 KiB, within 64 KiB


def test_body_limit_table() -> None:
    assert body_limit("POST", "/api/search") == ROUTING_BODY_BYTES == 64 * 1024
    assert body_limit("POST", "/api/reestimate") == ROUTING_BODY_BYTES
    assert body_limit("POST", "/api/outcomes") == OUTCOME_BODY_BYTES == 16 * 1024
    assert body_limit("PATCH", "/api/outcomes/abc") == OUTCOME_BODY_BYTES
    assert body_limit("PATCH", "/api/outcomes/import") == OUTCOME_BODY_BYTES
    assert body_limit("POST", "/api/outcomes/import") == IMPORT_BODY_BYTES == 26 * 1024 * 1024
    assert body_limit("PUT", "/api/outcomes/import") == DEFAULT_BODY_BYTES == 4096
    assert body_limit("POST", "/api/live") == DEFAULT_BODY_BYTES
    assert body_limit("PATCH", "/api/outcomes/a/b") == DEFAULT_BODY_BYTES


# ---- 3. caps: a full store exports, every export imports; contentless 500s ---------------------


def test_outcome_caps_hold_for_realistic_and_largest_records(tmp_path: Path) -> None:
    assert MAX_STORED == MAX_RECORDS == 20_000
    for kind in ("realistic", "worst"):
        source = tmp_path / kind / "a"
        records = [
            OutcomeRecord.model_validate(record(f"r{i:05d}", worst=kind == "worst"))
            for i in range(MAX_RECORDS)
        ]
        with running_app(source) as (client, _):
            store = services(client).outcomes
            assert store.import_records(account_id(client), records).added == MAX_RECORDS
            full = client.post(
                "/api/outcomes", json={"record": record("one-more"), "display": None}, headers=AUTH
            )
            assert (full.status_code, full.json()["code"]) == (409, "outcome-log-full")
            export = client.get("/api/outcomes/export", headers=AUTH)
            assert export.status_code == 200
            assert len(export.content) <= IMPORT_BODY_BYTES, kind
            assert len(OutcomeExport.model_validate_json(export.content).records) == MAX_RECORDS
        with running_app(tmp_path / kind / "b") as (client, _):
            r = client.post(
                "/api/outcomes/import", content=export.content, headers={**AUTH, **JSON}
            )
            assert r.json() == {"added": MAX_RECORDS, "skipped": 0}, kind


@pytest.mark.allows_server_errors
def test_unhandled_errors_are_contentless(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    secret = OutcomeRecord.model_validate(record("secret-outcome-id"))
    with running_app(tmp_path) as (client, host):
        # More records than an export may hold: the contract refuses them inside the route.
        monkeypatch.setattr(
            OutcomeStore, "records", lambda self, account: [secret] * (MAX_RECORDS + 1)
        )
        r = client.get("/api/outcomes/export", headers=AUTH)
        assert r.status_code == 500
        assert r.json() == {"detail": "internal error", "code": "failed"}
        assert r.headers["Content-Security-Policy"]

        def boom(*_: Any) -> dict[str, Any]:
            raise RuntimeError("stoparea:secret-station 399185453@20261214")

        monkeypatch.setattr(host, "status", boom)
        r = client.get("/api/status", headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (500, "failed")

        def invalid(*_: Any) -> dict[str, Any]:
            OutcomeRecord.model_validate({"id": "secret value with spaces"})
            return {}

        monkeypatch.setattr(host, "status", invalid)
        assert client.get("/api/status", headers=AUTH).status_code == 500
    text = caplog.text
    assert "GET /api/outcomes/export failed (ValidationError)" in text
    assert "GET /api/status failed (RuntimeError)" in text
    assert "GET /api/status failed (ValidationError)" in text
    assert "Traceback" not in text
    for needle in ("secret", "399185453", "2860697"):
        assert needle not in text, needle
    names = {rec.name for rec in caplog.records}
    assert not any(n.startswith("uvicorn") for n in names)


PREDICTED = record("k")["predicted"]


def test_import_validation_errors_name_fields_only(tmp_path: Path) -> None:
    with running_app(tmp_path) as (client, _):
        bad = {
            "exported_at": NOW,
            "app_version": "0.1.0",
            "records": [
                {**record("ok"), "secretField": 1},
                {**record("k"), "predicted": {**PREDICTED, "breakdown": {"secret-key": 1}}},
            ],
        }  # fmt: skip
        r = client.post("/api/outcomes/import", json=bad, headers=AUTH)
        assert r.status_code == 422
        assert r.json()["fields"] == ["body.records.0", "body.records.1.predicted.breakdown"]
        assert "secret" not in r.text
        r = client.post("/api/outcomes/import", content=b"{oops", headers={**AUTH, **JSON})
        assert (r.status_code, r.json()["fields"]) == (422, ["body"])


# ---- 6. outcome ids and 422 field paths ---------------------------------------------------------


def test_outcome_ids_have_a_safe_format(tmp_path: Path) -> None:
    with running_app(tmp_path) as (client, _):
        uuid = "0f8fad5b-d9cb-469f-a165-70867728950e"  # crypto.randomUUID(), as the app makes
        ok = client.post(
            "/api/outcomes", json={"record": record(uuid), "display": None}, headers=AUTH
        )
        assert ok.status_code == 201
        assert (
            client.patch(f"/api/outcomes/{uuid}", json={"spare_s": 1}, headers=AUTH).status_code
            == 200
        )
        for bad in ("a b", "a/b", "a.b", "x" * 65, "é", ""):
            r = client.post(
                "/api/outcomes", json={"record": record(bad), "display": None}, headers=AUTH
            )
            assert r.status_code == 422, bad
            assert r.json()["fields"] == ["body.record.id"]
        assert client.delete("/api/outcomes/a.b", headers=AUTH).status_code == 422
        assert (
            client.patch("/api/outcomes/%20x", json={"spare_s": 1}, headers=AUTH).status_code == 422
        )
        assert client.delete(f"/api/outcomes/{uuid}", headers=AUTH).status_code == 204


def test_422_fields_never_echo_caller_keys(tmp_path: Path) -> None:
    with running_app(tmp_path) as (client, _):
        rec = record("a")
        cases = {
            "body.record.predicted.breakdown": {
                **rec, "predicted": {**rec["predicted"], "breakdown": {"secret-key-in-body": 1}}
            },
            "body.record": {**rec, "secret-extra-field": 1},
            "body.record.transfer.complex_id": {
                **rec, "transfer": {**rec["transfer"], "complex_id": "secret value"}
            },
        }  # fmt: skip
        for expected, body in cases.items():
            r = client.post("/api/outcomes", json={"record": body, "display": None}, headers=AUTH)
            assert (r.status_code, r.json()["fields"]) == (422, [expected])
            assert "secret" not in r.text
        r = client.post("/api/search", json={"secret-top": 1}, headers=AUTH)
        assert "secret" not in r.text


def test_field_path_cuts_at_unknown_segments() -> None:
    known = frozenset({"body", "records", "predicted", "breakdown"})
    assert field_path(("body", "records", 3, "predicted"), known) == "body.records.3.predicted"
    assert field_path(("body", "records", 0, "x", "breakdown"), known) == "body.records.0"
    assert field_path(("nope",), known) == "body"
    assert field_path(("body", True), known) == "body"


# ---- 7. DeviceAuth under threads ----------------------------------------------------------------


def test_device_auth_is_thread_safe() -> None:
    now = [0.0]
    token_sha = "0" * 64
    auth = DeviceAuth(token_sha, max_failures=2, window_s=600, lockout_s=1, clock=lambda: now[0])
    errors: list[BaseException] = []
    start = threading.Barrier(16)

    def hammer(worker: int) -> None:
        start.wait()
        try:
            for i in range(2000):
                client = f"c{(worker + i) % 4}"
                auth.check(client, "Bearer wrong")
                if i % 50 == 0:
                    now[0] += 2  # lockouts expire while other threads look at them
        except BaseException as exc:  # the test collects every failure
            errors.append(exc)

    threads = [threading.Thread(target=hammer, args=(w,)) for w in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []


def test_record_contract_rejects_what_cannot_round_trip() -> None:
    with pytest.raises(ValidationError):
        OutcomeRecord.model_validate(
            {**record("a"), "transfer": {**record("a")["transfer"], "complex_id": "x" * 65}}
        )
    with pytest.raises(ValidationError):
        OutcomeExport.model_validate(
            {"exported_at": NOW, "app_version": "x", "records": [record("a")] * (MAX_RECORDS + 1)}
        )
