"""Accounts through the real routes and the real passkey verification (a software authenticator):
sign-up modes and caps, the claim and its migration, sign-in, cookies and session ends,
recovery, step-up, passkeys, profiles, export and deletion, the inactive cleanup, and the
per-account and per-address limits."""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api_helpers import (
    AUTH,
    DEVICE,
    NOW,
    ORIGIN,
    SAMPLE,
    SAMPLE_ID,
    install_snapshot,
    make_account,
    running_app,
    services,
    step_up,
    use_session,
)
from passkey_helpers import SoftAuthenticator
from sprinter_api.accounts.cleanup import run_cleanup
from sprinter_api.accounts.store import DAY_S, SESSION_IDLE_S, SESSION_MAX_S
from sprinter_api.accounts.tokens import token_hash
from sprinter_api.limits import Limits, LimitSettings
from sprinter_api.outcomes import SCHEMA_VERSION, backup_path
from sprinter_contracts.account import AccountExport, AuthState, SignUpResult
from sprinter_contracts.outcome import OutcomeRecord, StoredOutcome
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.serialize import to_json

PRIVACY = {"acceptPrivacy": True}


def record(outcome_id: str, at: int = NOW) -> dict[str, Any]:
    return {
        "id": outcome_id,
        "at": at,
        "transfer": {
            "complex_id": "stoparea:17894", "from_platform_id": "rtd-6",
            "to_platform_id": "rtd-14", "inbound_trip_id": "T5015@20261214",
            "onward_trip_id": "T28527@20261214", "service_date": "20261214",
        },
        "profile_id": "running",
        "predicted": {"needed_s": 41.5, "available_s": 60, "breakdown": {"alight": 8}},
        "outcome": "just",
    }  # fmt: skip


def other_client(client: TestClient, address: str = "testclient") -> TestClient:
    """A second browser on the same app (its own cookie jar)."""
    return TestClient(client.app, base_url=ORIGIN, client=(address, 50001))


def sign_up(
    client: TestClient, device: SoftAuthenticator, username: str, invite: str | None = None
) -> dict[str, Any]:
    body: dict[str, Any] = {"username": username, **PRIVACY}
    if invite is not None:
        body["invite"] = invite
    r = client.post("/api/auth/signup/options", json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    credential = device.create(r.json())
    r = client.post(
        "/api/auth/signup/finish", json={"credential": credential, "label": "Phone"}, headers=AUTH
    )
    assert r.status_code == 201, r.text
    SignUpResult.model_validate_json(r.content)
    result: dict[str, Any] = r.json()
    return result


def sign_in(client: TestClient, device: SoftAuthenticator, **kw: Any) -> Any:
    r = client.post("/api/auth/signin/options", headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["publicKey"].get("allowCredentials", []) == []  # username-less
    return client.post(
        "/api/auth/signin/finish", json={"credential": device.get(r.json(), **kw)}, headers=AUTH
    )


def real_step_up(client: TestClient, device: SoftAuthenticator) -> Any:
    r = client.post("/api/auth/step-up/options", headers=AUTH)
    assert r.status_code == 200, r.text
    return client.post(
        "/api/auth/step-up/finish", json={"credential": device.get(r.json())}, headers=AUTH
    )


def claim(
    client: TestClient, device: SoftAuthenticator, username: str = "jasper", **extra: Any
) -> Any:
    r = client.post(
        "/api/auth/claim/options", json={"username": username, **PRIVACY}, headers=DEVICE
    )
    assert r.status_code == 200, r.text
    body = {"credential": device.create(r.json()), **extra}
    return client.post("/api/auth/claim/finish", json=body, headers=DEVICE)


@contextmanager
def with_admin(tmp_path: Path, **kw: Any) -> Iterator[tuple[TestClient, SoftAuthenticator]]:
    """An app whose first admin was claimed through the real routes."""
    with running_app(tmp_path, signed_in=False, **kw) as (client, _):
        device = SoftAuthenticator()
        assert claim(client, device).status_code == 201
        yield client, device


def sign_up_settings(admin: TestClient) -> dict[str, Any]:
    """The settings part of ``GET /api/admin/sign-up`` (what ``PUT`` takes)."""
    view = admin.get("/api/admin/sign-up", headers=AUTH).json()
    return {k: view[k] for k in ("mode", "perAddressPerHour", "perDay", "maxAccounts")}


def state(client: TestClient) -> dict[str, Any]:
    r = client.get("/api/auth/state")
    assert r.status_code == 200
    AuthState.model_validate_json(r.content)
    result: dict[str, Any] = r.json()
    return result


# ---- the claim -------------------------------------------------------------------------------


def _version_2_database(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE outcomes (id TEXT PRIMARY KEY NOT NULL, at INTEGER NOT NULL,"
                 " record TEXT NOT NULL, display TEXT)")  # fmt: skip
    conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY NOT NULL, value TEXT NOT NULL)")
    for i in range(3):
        rec = OutcomeRecord.model_validate(record(f"old{i}", at=NOW - i))
        conn.execute(
            "INSERT INTO outcomes VALUES (?, ?, ?, NULL)", (rec.id, rec.at, rec.model_dump_json())
        )
    conn.execute(
        "INSERT INTO settings VALUES ('calibration', ?)",
        (json.dumps({"enabled": False, "learnFrom": NOW - 100}),),
    )
    conn.execute("PRAGMA user_version = 2")
    conn.commit()
    conn.close()


def test_the_claim_takes_over_a_version_2_log_and_retires_the_token(tmp_path: Path) -> None:
    _version_2_database(tmp_path / "sprinter.db")
    with running_app(tmp_path, signed_in=False) as (client, _):
        before = state(client)
        assert (before["signUp"], before["claimable"], before["account"]) == (
            "unavailable",
            True,
            None,
        )
        # No sign-up at all before the admin exists.
        r = client.post(
            "/api/auth/signup/options", json={"username": "early", **PRIVACY}, headers=AUTH
        )
        assert (r.status_code, r.json()["code"]) == (403, "sign-up-unavailable")
        # The migration kept a checked copy of the version 2 database.
        backup = backup_path(tmp_path / "sprinter.db", 2)
        with closing(sqlite3.connect(backup)) as old:
            assert old.execute("PRAGMA user_version").fetchone()[0] == 2
            assert old.execute("SELECT COUNT(*) FROM outcomes").fetchone()[0] == 3
        device = SoftAuthenticator()
        profile = {**running_profile(), "flatPaceMps": 4.0, "label": "My run"}
        r = claim(client, device, profiles=[profile], activeProfile="sprint")
        assert r.status_code == 201, r.text
        result = r.json()
        assert result["state"]["account"]["role"] == "admin"
        assert result["state"]["account"]["username"] == "jasper"
        assert len(result["recoveryCodes"]) == 8 and len(set(result["recoveryCodes"])) == 8
        # The session works at once: the outcomes, setting and profiles are the admin's.
        ids = [o["record"]["id"] for o in client.get("/api/outcomes", headers=AUTH).json()]
        assert ids == ["old0", "old1", "old2"]
        assert client.get("/api/calibration/settings", headers=AUTH).json() == {
            "enabled": False,
            "learnFrom": NOW - 100,
        }
        profiles = client.get("/api/profiles", headers=AUTH).json()
        assert profiles["active"] == "sprint"
        assert profiles["profiles"][2]["label"] == "My run"
        assert profiles["profiles"][2]["flatPaceMps"] == 4.0
        # The token is refused everywhere from now on.
        r = client.post(
            "/api/auth/claim/options", json={"username": "again", **PRIVACY}, headers=DEVICE
        )
        assert (r.status_code, r.json()["code"]) == (409, "claim-unavailable")
        stranger = other_client(client)
        assert stranger.get("/api/outcomes", headers=DEVICE).status_code == 401
        after = state(stranger)
        assert (after["signUp"], after["claimable"]) == ("open", False)
    with closing(sqlite3.connect(tmp_path / "sprinter.db")) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert (
            conn.execute("SELECT COUNT(*) FROM outcomes WHERE account_id = ''").fetchone()[0] == 0
        )


def running_profile() -> dict[str, Any]:
    value: dict[str, Any] = to_json(DEFAULT_PROFILES["running"])
    return value


# ---- sign-up ---------------------------------------------------------------------------------


def test_sign_up_in_each_mode(tmp_path: Path) -> None:
    with with_admin(tmp_path) as (admin, admin_device):
        assert real_step_up(admin, admin_device).status_code == 200
        visitor = other_client(admin)
        # Open: anyone with the URL.
        result = sign_up(visitor, SoftAuthenticator(), "Alice")
        assert result["state"]["account"]["username"] == "alice"  # stored in lower case
        assert result["state"]["account"]["role"] == "user"
        # Unique without regard to case; reserved and malformed names are refused.
        for name, status, code in (
            ("ALICE", 409, "username-taken"),
            ("admin", 422, "username-invalid"),
            ("sprinter-ops", 422, "username-invalid"),
        ):
            r = other_client(admin).post(
                "/api/auth/signup/options", json={"username": name, **PRIVACY}, headers=AUTH
            )
            assert (r.status_code, r.json()["code"]) == (status, code), name
        for bad in ({"username": "ab", **PRIVACY}, {"username": "a b c", **PRIVACY},
                    {"username": "x" * 25, **PRIVACY}, {"username": "carol"},
                    {"username": "carol", "acceptPrivacy": False}):  # fmt: skip
            r = other_client(admin).post("/api/auth/signup/options", json=bad, headers=AUTH)
            assert r.status_code == 422, bad

        # Invite only: an invite link is needed, and works once.
        settings = sign_up_settings(admin)
        r = admin.put("/api/admin/sign-up", json={**settings, "mode": "invite"}, headers=AUTH)
        assert r.json()["mode"] == "invite"
        r = other_client(admin).post(
            "/api/auth/signup/options", json={"username": "bob", **PRIVACY}, headers=AUTH
        )
        assert (r.status_code, r.json()["code"]) == (403, "invite-invalid")
        invite = admin.post("/api/admin/invites", json={"validHours": 1}, headers=AUTH).json()
        assert invite["kind"] == "invite" and len(invite["token"]) == 43
        sign_up(other_client(admin), SoftAuthenticator(), "bob", invite=invite["token"])
        r = other_client(admin).post(
            "/api/auth/signup/options",
            json={"username": "carol", "invite": invite["token"], **PRIVACY},
            headers=AUTH,
        )
        assert (r.status_code, r.json()["code"]) == (403, "invite-invalid")  # spent

        # Closed: nobody.
        admin.put("/api/admin/sign-up", json={**settings, "mode": "closed"}, headers=AUTH)
        r = other_client(admin).post(
            "/api/auth/signup/options", json={"username": "dave", **PRIVACY}, headers=AUTH
        )
        assert (r.status_code, r.json()["code"]) == (403, "sign-up-closed")
        assert state(other_client(admin))["signUp"] == "closed"


def test_sign_up_caps(tmp_path: Path) -> None:
    with with_admin(tmp_path) as (admin, device):
        step_up_ok = real_step_up(admin, device)
        assert step_up_ok.status_code == 200
        caps = {"mode": "open", "perAddressPerHour": 2, "perDay": 100, "maxAccounts": 100}
        assert admin.put("/api/admin/sign-up", json=caps, headers=AUTH).status_code == 200
        sign_up(other_client(admin, "198.51.100.1"), SoftAuthenticator(), "one")
        sign_up(other_client(admin, "198.51.100.1"), SoftAuthenticator(), "two")
        r = other_client(admin, "198.51.100.1").post(
            "/api/auth/signup/options", json={"username": "three", **PRIVACY}, headers=AUTH
        )
        assert (r.status_code, r.json()["code"]) == (429, "sign-up-limit")
        assert int(r.headers["Retry-After"]) > 0
        # Another address may; the day's cap counts every account created in 24 hours (4).
        admin.put("/api/admin/sign-up", json={**caps, "perDay": 4}, headers=AUTH)
        sign_up(other_client(admin, "198.51.100.2"), SoftAuthenticator(), "four")
        late = other_client(admin, "198.51.100.3")
        r = late.post(
            "/api/auth/signup/options", json={"username": "five", **PRIVACY}, headers=AUTH
        )
        assert r.status_code == 200  # the options do not count; the account would
        credential = SoftAuthenticator().create(r.json())
        r = late.post("/api/auth/signup/finish", json={"credential": credential}, headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (429, "sign-up-limit")
        # The account cap.
        admin.put(
            "/api/admin/sign-up", json={**caps, "perDay": 100, "maxAccounts": 4}, headers=AUTH
        )
        r = late.post(
            "/api/auth/signup/options", json={"username": "five", **PRIVACY}, headers=AUTH
        )
        credential = SoftAuthenticator().create(r.json())
        r = late.post("/api/auth/signup/finish", json={"credential": credential}, headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (429, "sign-up-limit")
        assert len(services(admin).accounts.admin_accounts()) == 4


def test_sign_up_options_are_limited_per_address(tmp_path: Path) -> None:
    limits = Limits.build(LimitSettings(sign_up_options_per_address_hour=2))
    with with_admin(tmp_path, limits=limits) as (admin, _):
        visitor = other_client(admin, "198.51.100.9")
        for name in ("aa1", "aa2"):
            body = {"username": name, **PRIVACY}
            assert (
                visitor.post("/api/auth/signup/options", json=body, headers=AUTH).status_code == 200
            )
        r = visitor.post(
            "/api/auth/signup/options", json={"username": "aa3", **PRIVACY}, headers=AUTH
        )
        assert (r.status_code, r.json()["code"]) == (429, "rate-limited")


def test_a_passkey_must_verify(tmp_path: Path) -> None:
    with with_admin(tmp_path) as (admin, _):
        visitor = other_client(admin)

        def finish(**kw: Any) -> Any:
            r = visitor.post(
                "/api/auth/signup/options", json={"username": "eve", **PRIVACY}, headers=AUTH
            )
            credential = SoftAuthenticator().create(r.json(), **kw)
            return visitor.post(
                "/api/auth/signup/finish", json={"credential": credential}, headers=AUTH
            )

        r = finish(uv=False)  # user verification is required
        assert (r.status_code, r.json()["code"]) == (400, "passkey-failed")
        r = finish(origin="https://evil.example")
        assert (r.status_code, r.json()["code"]) == (400, "passkey-failed")
        r = finish(rp_id="evil.example")
        assert (r.status_code, r.json()["code"]) == (400, "passkey-failed")
        r = finish(challenge="A" * 43)  # a challenge the server never gave
        assert (r.status_code, r.json()["code"]) == (400, "challenge-expired")
        # A challenge works once.
        r = visitor.post(
            "/api/auth/signup/options", json={"username": "eve", **PRIVACY}, headers=AUTH
        )
        credential = SoftAuthenticator().create(r.json())
        first = visitor.post(
            "/api/auth/signup/finish", json={"credential": credential}, headers=AUTH
        )
        assert first.status_code == 201
        again = visitor.post(
            "/api/auth/signup/finish", json={"credential": credential}, headers=AUTH
        )
        assert (again.status_code, again.json()["code"]) == (400, "challenge-expired")
        assert "eve" not in again.text


# ---- sign-in, cookies, session ends ------------------------------------------------------------


def test_sign_in_sets_a_host_only_secure_cookie(tmp_path: Path) -> None:
    with with_admin(tmp_path) as (admin, admin_device):
        cookie = admin.cookies.get("__Host-sprinter")
        assert cookie is not None and len(cookie) == 43
        device = SoftAuthenticator()
        sign_up(other_client(admin), device, "alice")
        browser = other_client(admin)
        r = sign_in(browser, device)
        assert r.status_code == 200, r.text
        assert r.json()["account"]["username"] == "alice"
        assert r.json()["stepUpUntil"] is not None  # signing in is a passkey check
        header = r.headers["set-cookie"]
        name, _, rest = header.partition("=")
        assert name == "__Host-sprinter"
        flags = {part.strip().split("=")[0].lower() for part in rest.split(";")[1:]}
        assert {"httponly", "secure", "path", "samesite", "max-age"} <= flags
        assert "domain" not in flags
        assert "SameSite=strict" in header or "samesite=strict" in header.lower()
        assert f"Max-Age={SESSION_MAX_S}" in header and "Path=/" in header
        # The server keeps only the token's SHA-256.
        token = browser.cookies.get("__Host-sprinter")
        with closing(sqlite3.connect(tmp_path / "sprinter.db")) as conn:
            hashes = [row[0] for row in conn.execute("SELECT token_hash FROM sessions")]
        assert token not in hashes and all(len(h) == 64 for h in hashes)
        # Each sign-in issues a new token and ends this browser's previous session.
        assert sign_in(browser, device).status_code == 200
        assert browser.cookies.get("__Host-sprinter") != token
        assert len(services(admin).accounts.sessions(state(browser)["account"]["id"], None)) == 2
        # The admin's own passkey signs into the admin account, not alice's.
        assert sign_in(other_client(admin), admin_device).json()["account"]["role"] == "admin"


def test_sign_in_refusals_are_counted_and_lock_the_address_out(tmp_path: Path) -> None:
    with with_admin(tmp_path) as (admin, _):
        device = SoftAuthenticator()
        sign_up(other_client(admin), device, "alice")
        browser = other_client(admin, "198.51.100.20")
        stranger = SoftAuthenticator()  # a passkey this server never saw
        stranger.create(
            {"rp": {"id": "sprinter.example.org"}, "user": {"id": "AA"}, "challenge": "AA"}
        )
        refusals = [
            sign_in(browser, stranger),
            sign_in(browser, device, tamper=True),
            sign_in(browser, device, uv=False),
            sign_in(browser, device, origin="https://evil.example"),
            sign_in(browser, device, user_handle=b"someone else"),
        ]
        for r in refusals[:4]:
            assert (r.status_code, r.json()["code"]) == (401, "passkey-failed"), r.text
        # The fifth failure locks the address out, and then even a good passkey waits.
        assert (refusals[4].status_code, refusals[4].json()["code"]) == (429, "too-many-attempts")
        r = browser.post("/api/auth/signin/finish", json={"credential": {}}, headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (429, "too-many-attempts")
        r = browser.post("/api/auth/signin/options", headers=AUTH)
        assert r.status_code == 429
        # Another address is not affected.
        assert sign_in(other_client(admin, "198.51.100.21"), device).status_code == 200


def test_sessions_end_after_idle_time_at_their_maximum_and_at_sign_out(tmp_path: Path) -> None:
    now = [float(NOW)]
    with running_app(tmp_path, clock=lambda: now[0], signed_in=False) as (client, _):
        _, token = make_account(client, "tester")
        use_session(client, token)
        assert client.get("/api/status").status_code == 200
        # Used within 30 days: it stays; 30 days without use: it ends.
        for _ in range(6):
            now[0] += SESSION_IDLE_S - DAY_S
            assert client.get("/api/status").status_code == 200
        # 174 days old now; used every 29 days, it still ends at 180 days.
        now[0] += 5 * DAY_S
        assert client.get("/api/status").status_code == 200
        now[0] += DAY_S
        r = client.get("/api/status")
        assert (r.status_code, r.json()["code"]) == (401, "signed-out")
        _, token = make_account(client, "tester")
        use_session(client, token)
        now[0] += SESSION_IDLE_S
        assert client.get("/api/status").status_code == 401
        # Sign-out deletes the session and clears the cookie.
        _, token = make_account(client, "tester")
        use_session(client, token)
        r = client.post("/api/auth/signout", headers=AUTH)
        assert r.status_code == 204
        assert "Max-Age=0" in r.headers["set-cookie"]
        use_session(client, token)
        assert client.get("/api/status").status_code == 401


def test_sessions_can_be_listed_and_revoked(tmp_path: Path) -> None:
    with running_app(tmp_path) as (client, _):
        account, second = make_account(client, "tester")
        phone = other_client(client)
        use_session(phone, second)
        sessions = client.get("/api/account/sessions", headers=AUTH).json()
        assert len(sessions) == 2 and sum(s["current"] for s in sessions) == 1
        other = next(s for s in sessions if not s["current"])
        assert (
            client.delete(f"/api/account/sessions/{other['id']}", headers=AUTH).status_code == 204
        )
        assert phone.get("/api/status").status_code == 401
        assert (
            client.delete(f"/api/account/sessions/{other['id']}", headers=AUTH).status_code == 404
        )
        # Sign out every other session.
        _, third = make_account(client, "tester")
        use_session(phone, third)
        r = client.post("/api/account/sessions/sign-out-others", headers=AUTH)
        assert r.status_code == 204
        assert phone.get("/api/status").status_code == 401
        assert client.get("/api/status").status_code == 200
        # Another account's session id is not found.
        _, bob = make_account(client, "bob")
        use_session(phone, bob)
        bob_session = phone.get("/api/account/sessions", headers=AUTH).json()[0]["id"]
        assert (
            client.delete(f"/api/account/sessions/{bob_session}", headers=AUTH).status_code == 404
        )
        assert phone.get("/api/status").status_code == 200
        del account


# ---- recovery ----------------------------------------------------------------------------------


def test_recovery_codes_are_single_use_and_give_a_recovery_session(tmp_path: Path) -> None:
    with with_admin(tmp_path) as (admin, _):
        old_phone = SoftAuthenticator()
        browser = other_client(admin)
        codes = sign_up(browser, old_phone, "alice")["recoveryCodes"]
        assert browser.get("/api/status").status_code == 200
        new_phone = other_client(admin)
        typed = codes[0].upper().replace("-", " ")  # capitals, spaces and hyphens are ignored
        r = new_phone.post(
            "/api/auth/recover", json={"username": "Alice", "code": typed}, headers=AUTH
        )
        assert r.status_code == 200, r.text
        assert r.json()["recoveryOnly"] is True and r.json()["stepUpUntil"] is None
        # A recovery session can do one thing: register a passkey.
        for method, path in (("GET", "/api/outcomes"), ("GET", "/api/account/passkeys"),
                             ("POST", "/api/account/recovery-codes"), ("GET", "/api/profiles"),
                             ("GET", "/api/account/export")):  # fmt: skip
            r = new_phone.request(method, path, headers=AUTH)
            assert (r.status_code, r.json()["code"]) == (403, "recovery-only"), path
        device = SoftAuthenticator()
        options = new_phone.post("/api/account/passkeys/options", headers=AUTH)
        assert options.status_code == 200
        exclude = options.json()["publicKey"]["excludeCredentials"]
        assert len(exclude) == 1  # the passkey the account has
        r = new_phone.post(
            "/api/account/passkeys/finish",
            json={"credential": device.create(options.json()), "label": "New phone"},
            headers=AUTH,
        )
        assert r.status_code == 201, r.text
        # It became a full session; every other session of the account ended.
        assert state(new_phone)["recoveryOnly"] is False
        assert new_phone.get("/api/outcomes", headers=AUTH).status_code == 200
        assert browser.get("/api/status").status_code == 401
        assert sign_in(other_client(admin), device).status_code == 200
        # The code is spent; the other seven remain.
        r = other_client(admin).post(
            "/api/auth/recover", json={"username": "alice", "code": codes[0]}, headers=AUTH
        )
        assert (r.status_code, r.json()["code"]) == (401, "recovery-failed")
        account_id = state(new_phone)["account"]["id"]
        assert services(admin).accounts.recovery_codes_left(account_id) == 7
        # New codes (after a step-up) replace all of them.
        step_up(new_phone, new_phone.cookies["__Host-sprinter"])
        fresh = new_phone.post("/api/account/recovery-codes", headers=AUTH).json()["codes"]
        assert len(fresh) == 8 and not set(fresh) & set(codes)
        r = other_client(admin).post(
            "/api/auth/recover", json={"username": "alice", "code": codes[1]}, headers=AUTH
        )
        assert r.status_code == 401


def test_recovery_attempts_are_throttled_per_address_and_per_account(tmp_path: Path) -> None:
    with with_admin(tmp_path) as (admin, _):
        codes = sign_up(other_client(admin), SoftAuthenticator(), "alice")["recoveryCodes"]
        wrong = {"username": "alice", "code": "aaaa-bbbb-cccc"}
        attacker = other_client(admin, "198.51.100.30")
        for _ in range(4):
            assert attacker.post("/api/auth/recover", json=wrong, headers=AUTH).status_code == 401
        r = attacker.post("/api/auth/recover", json=wrong, headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (429, "too-many-attempts")
        # Locked out: even the right code is not looked at.
        right = {"username": "alice", "code": codes[0]}
        assert attacker.post("/api/auth/recover", json=right, headers=AUTH).status_code == 429
        # Unknown usernames answer exactly like wrong codes.
        r = other_client(admin, "198.51.100.31").post(
            "/api/auth/recover", json={"username": "nobody", "code": "x"}, headers=AUTH
        )
        assert (r.status_code, r.json()) == (
            401,
            {"detail": "this username and code do not match", "code": "recovery-failed"},
        )
        # Per account the limit is soft: a stranger's few failures do not lock the owner out...
        for n in range(5):
            other_client(admin, f"203.0.113.{n}").post(
                "/api/auth/recover", json=wrong, headers=AUTH
            )
        owner = other_client(admin, "192.0.2.1")
        assert owner.post("/api/auth/recover", json=right, headers=AUTH).status_code == 200
        # ...but 30 failures within a day from many addresses pause it for an hour.
        right = {"username": "alice", "code": codes[1]}
        for n in range(30):
            other_client(admin, f"198.18.0.{n}").post("/api/auth/recover", json=wrong, headers=AUTH)
        r = other_client(admin, "203.0.113.99").post("/api/auth/recover", json=right, headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (429, "too-many-attempts")
        account_id = services(admin).accounts.account_by_username("alice").id  # type: ignore[union-attr]
        assert services(admin).accounts.recovery_codes_left(account_id) == 7  # one spent above


def test_recovery_links_from_an_admin(tmp_path: Path) -> None:
    now = [float(NOW)]
    with with_admin(tmp_path, clock=lambda: now[0]) as (admin, admin_device):
        sign_up(other_client(admin), SoftAuthenticator(), "alice")
        alice = services(admin).accounts.account_by_username("alice")
        assert alice is not None
        now[0] += 301  # the claim's passkey check is over
        r = admin.post(f"/api/admin/accounts/{alice.id}/recovery-link", headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (403, "step-up-required")
        assert real_step_up(admin, admin_device).status_code == 200
        link = admin.post(f"/api/admin/accounts/{alice.id}/recovery-link", headers=AUTH).json()
        assert link["kind"] == "recovery" and link["expiresAt"] == int(now[0]) + DAY_S
        browser = other_client(admin)
        r = browser.post("/api/auth/recover/link", json={"token": link["token"]}, headers=AUTH)
        assert r.status_code == 200 and r.json()["recoveryOnly"] is True
        assert r.json()["account"]["username"] == "alice"
        r = other_client(admin).post(
            "/api/auth/recover/link", json={"token": link["token"]}, headers=AUTH
        )
        assert (r.status_code, r.json()["code"]) == (401, "recovery-failed")  # single use
        listed = admin.get("/api/admin/links", headers=AUTH).json()["links"]
        assert listed[0]["usedAt"] == int(now[0]) and listed[0]["username"] == "alice"
        # A revoked link no longer works.
        second = admin.post(f"/api/admin/accounts/{alice.id}/recovery-link", headers=AUTH).json()
        assert admin.delete(f"/api/admin/links/{second['id']}", headers=AUTH).status_code == 204
        r = other_client(admin).post(
            "/api/auth/recover/link", json={"token": second["token"]}, headers=AUTH
        )
        assert r.status_code == 401


def test_recovery_links_expire(tmp_path: Path) -> None:
    now = [float(NOW)]
    with with_admin(tmp_path, clock=lambda: now[0]) as (admin, device):
        sign_up(other_client(admin), SoftAuthenticator(), "alice")
        alice = services(admin).accounts.account_by_username("alice")
        assert alice is not None and real_step_up(admin, device).status_code == 200
        link = admin.post(f"/api/admin/accounts/{alice.id}/recovery-link", headers=AUTH).json()
        now[0] += DAY_S
        r = other_client(admin).post(
            "/api/auth/recover/link", json={"token": link["token"]}, headers=AUTH
        )
        assert r.status_code == 401


# ---- step-up and admin -------------------------------------------------------------------------


def test_admin_routes_need_the_role_and_a_fresh_step_up(tmp_path: Path) -> None:
    now = [float(NOW)]
    with with_admin(tmp_path, clock=lambda: now[0]) as (admin, admin_device):
        # A claim (and a sign-in) is itself a passkey check: admin routes open for 5 minutes.
        assert admin.get("/api/admin/accounts", headers=AUTH).status_code == 200
        now[0] += 301
        r = admin.get("/api/admin/accounts", headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (403, "step-up-required")
        r = real_step_up(admin, admin_device)
        assert r.status_code == 200 and r.json()["stepUpUntil"] == int(now[0]) + 300
        listed = admin.get("/api/admin/accounts", headers=AUTH).json()["accounts"]
        assert [a["username"] for a in listed] == ["jasper"]
        assert set(listed[0]) == {
            "id", "username", "role", "createdAt", "lastSeenAt", "disabled", "outcomes",
            "passkeys", "sessions",
        }  # fmt: skip
        # A step-up with a passkey of another account does not count.
        alice_device = SoftAuthenticator()
        sign_up(other_client(admin), alice_device, "alice")
        options = admin.post("/api/auth/step-up/options", headers=AUTH).json()
        assert len(options["publicKey"]["allowCredentials"]) == 1
        foreign = alice_device.get(
            options, credential=next(iter(alice_device.credentials.values()))
        )
        r = admin.post("/api/auth/step-up/finish", json={"credential": foreign}, headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (401, "passkey-failed")
        # Users get 403 forbidden, stepped up or not.
        user = other_client(admin)
        assert sign_in(user, alice_device).status_code == 200
        admin_only = (
            ("GET", "/api/admin/accounts"), ("GET", "/api/admin/audit"),
            ("PUT", "/api/admin/sign-up"), ("POST", "/api/admin/invites"),
        )  # fmt: skip
        for method, path in admin_only:
            r = user.request(method, path, json={}, headers=AUTH)
            assert (r.status_code, r.json()["code"]) == (403, "forbidden"), path


def test_admin_actions_and_the_last_admin(tmp_path: Path) -> None:
    with with_admin(tmp_path) as (admin, _):
        me = state(admin)["account"]["id"]
        assert admin.get("/api/admin/accounts", headers=AUTH).status_code == 200
        alice_device = SoftAuthenticator()
        sign_up(other_client(admin), alice_device, "alice")
        alice = services(admin).accounts.account_by_username("alice")
        assert alice is not None
        # The last admin cannot lose the role, be disabled or delete itself.
        r = admin.put(f"/api/admin/accounts/{me}/role", json={"role": "user"}, headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (409, "last-admin")
        r = admin.put(f"/api/admin/accounts/{me}/disabled", json={"disabled": True}, headers=AUTH)
        assert r.status_code == 409
        r = admin.post("/api/account/delete", json={"confirmUsername": "jasper"}, headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (409, "last-admin")
        # Disabling ends the account's sessions and refuses its sign-in.
        browser = other_client(admin)
        assert sign_in(browser, alice_device).status_code == 200
        r = admin.put(
            f"/api/admin/accounts/{alice.id}/disabled", json={"disabled": True}, headers=AUTH
        )
        assert r.json()["disabled"] is True and r.json()["sessions"] == 0
        assert browser.get("/api/status").status_code == 401
        r = sign_in(other_client(admin), alice_device)
        assert (r.status_code, r.json()["code"]) == (403, "account-disabled")
        admin.put(
            f"/api/admin/accounts/{alice.id}/disabled", json={"disabled": False}, headers=AUTH
        )
        assert sign_in(other_client(admin), alice_device).status_code == 200
        # Granting the role makes a second admin; then the first may step down.
        r = admin.put(f"/api/admin/accounts/{alice.id}/role", json={"role": "admin"}, headers=AUTH)
        assert r.json()["role"] == "admin"
        assert (
            admin.put(
                f"/api/admin/accounts/{me}/role", json={"role": "user"}, headers=AUTH
            ).status_code
            == 200
        )
        assert admin.get("/api/admin/accounts", headers=AUTH).json()["code"] == "forbidden"
        # Unknown ids are 404; malformed ones 422.
        new_admin = other_client(admin)
        assert sign_in(new_admin, alice_device).status_code == 200
        r = new_admin.delete("/api/admin/accounts/" + "x" * 22, headers=AUTH)
        assert r.status_code == 404
        assert new_admin.delete("/api/admin/accounts/bad id", headers=AUTH).status_code == 422
        # An admin deletes another account.
        r = new_admin.delete(f"/api/admin/accounts/{me}", headers=AUTH)
        assert r.status_code == 204
        assert admin.get("/api/status").status_code == 401
        # Every action is in the audit log, newest first, with ids and usernames only.
        page = new_admin.get("/api/admin/audit?limit=3", headers=AUTH).json()
        assert len(page["entries"]) == 3 and page["nextBefore"] is not None
        older = new_admin.get(f"/api/admin/audit?before={page['nextBefore']}", headers=AUTH).json()
        actions = [e["action"] for e in page["entries"] + older["entries"]]
        expected = (
            "account.claimed", "account.created", "account.disabled", "account.enabled",
            "role.granted", "role.revoked", "account.deleted", "admin.accounts-listed",
        )  # fmt: skip
        for action in expected:
            assert action in actions, action
        deleted = next(
            e for e in page["entries"] + older["entries"] if e["action"] == "account.deleted"
        )
        assert deleted["targetId"] == me and deleted["target"] is None  # the name is gone


def test_invite_links_expire_and_can_be_revoked(tmp_path: Path) -> None:
    now = [float(NOW)]
    with with_admin(tmp_path, clock=lambda: now[0]) as (admin, device):
        settings = sign_up_settings(admin)
        admin.put("/api/admin/sign-up", json={**settings, "mode": "invite"}, headers=AUTH)
        invite = admin.post("/api/admin/invites", json={"validHours": 1}, headers=AUTH).json()
        assert invite["expiresAt"] == NOW + 3600
        for bad in ({"validHours": 0}, {"validHours": 721}, {"validHours": "1"}):
            assert admin.post("/api/admin/invites", json=bad, headers=AUTH).status_code == 422
        now[0] += 3600
        body = {"username": "late", "invite": invite["token"], **PRIVACY}
        r = other_client(admin).post("/api/auth/signup/options", json=body, headers=AUTH)
        assert r.status_code == 403
        assert real_step_up(admin, device).status_code == 200
        fresh = admin.post("/api/admin/invites", json={}, headers=AUTH).json()
        assert fresh["expiresAt"] == int(now[0]) + 7 * DAY_S
        assert admin.delete(f"/api/admin/links/{fresh['id']}", headers=AUTH).status_code == 204
        body = {"username": "late", "invite": fresh["token"], **PRIVACY}
        assert (
            other_client(admin)
            .post("/api/auth/signup/options", json=body, headers=AUTH)
            .status_code
            == 403
        )


# ---- passkeys ----------------------------------------------------------------------------------


def test_passkeys_add_rename_remove(tmp_path: Path) -> None:
    now = [float(NOW)]
    with with_admin(tmp_path, clock=lambda: now[0]) as (admin, device):
        now[0] += 301  # the claim's passkey check is over
        r = admin.post("/api/account/passkeys/options", headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (403, "step-up-required")
        assert real_step_up(admin, device).status_code == 200
        laptop = SoftAuthenticator(synced=True)
        options = admin.post("/api/account/passkeys/options", headers=AUTH).json()
        created = admin.post(
            "/api/account/passkeys/finish",
            json={"credential": laptop.create(options), "label": "Laptop"},
            headers=AUTH,
        )
        assert created.status_code == 201
        assert created.json()["synced"] is True and created.json()["label"] == "Laptop"
        listed = admin.get("/api/account/passkeys", headers=AUTH).json()
        assert [p["label"] for p in listed] == ["Passkey", "Laptop"]
        # The same authenticator credential cannot be registered twice.
        options = admin.post("/api/account/passkeys/options", headers=AUTH).json()
        assert len(options["publicKey"]["excludeCredentials"]) == 2
        # Both passkeys sign in (a synced passkey's counter stays 0).
        assert sign_in(other_client(admin), laptop).status_code == 200
        assert sign_in(other_client(admin), laptop).status_code == 200
        pid = created.json()["id"]
        r = admin.patch(f"/api/account/passkeys/{pid}", json={"label": "Work laptop"}, headers=AUTH)
        assert r.json()["label"] == "Work laptop"
        assert (
            admin.patch(
                f"/api/account/passkeys/{pid}", json={"label": ""}, headers=AUTH
            ).status_code
            == 422
        )
        first = listed[0]["id"]
        r = admin.delete(f"/api/account/passkeys/{first}", headers=AUTH)
        assert r.status_code == 204
        # This session was opened with that passkey (the claim): it ends with it.
        assert "Max-Age=0" in r.headers["set-cookie"]
        assert admin.get("/api/status").status_code == 401
        laptop_browser = other_client(admin)
        assert sign_in(laptop_browser, laptop).status_code == 200  # a passkey check too
        r = laptop_browser.delete(f"/api/account/passkeys/{pid}", headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (409, "last-passkey")
        r = sign_in(other_client(admin), device)  # the removed passkey
        assert (r.status_code, r.json()["code"]) == (401, "passkey-failed")


# ---- profiles ------------------------------------------------------------------------------------


def test_profiles_are_stored_per_account(tmp_path: Path) -> None:
    with running_app(tmp_path) as (client, _):
        view = client.get("/api/profiles", headers=AUTH).json()
        assert [p["id"] for p in view["profiles"]] == ["relaxed", "brisk", "running", "sprint"]
        assert view["active"] == "running"
        profiles = view["profiles"]
        profiles[3] = {**profiles[3], "label": "Mine", "personalReserveS": 7}
        r = client.put("/api/profiles", json={"profiles": profiles}, headers=AUTH)
        assert r.json()["profiles"][3]["label"] == "Mine"
        r = client.put("/api/profiles/active", json={"active": "sprint"}, headers=AUTH)
        assert r.json()["active"] == "sprint"
        for bad in ({"profiles": profiles[:3]}, {"profiles": [profiles[0]] * 4},
                    {"profiles": profiles, "x": 1}):  # fmt: skip
            assert client.put("/api/profiles", json=bad, headers=AUTH).status_code == 422
        assert (
            client.put("/api/profiles/active", json={"active": "ninja"}, headers=AUTH).status_code
            == 422
        )
        # Another account still has the defaults.
        _, token = make_account(client, "bob")
        bob = other_client(client)
        use_session(bob, token)
        theirs = bob.get("/api/profiles", headers=AUTH).json()
        assert theirs["active"] == "running" and theirs["profiles"][3]["label"] != "Mine"


# ---- export and deletion -----------------------------------------------------------------------


def test_export_holds_everything_and_deletion_removes_every_row(tmp_path: Path) -> None:
    with with_admin(tmp_path) as (admin, _):
        device = SoftAuthenticator()
        browser = other_client(admin)
        sign_up(browser, device, "alice")
        aid = state(browser)["account"]["id"]
        for i in range(3):
            body = {"record": record(f"a{i}", at=NOW - i), "display": None}
            assert browser.post("/api/outcomes", json=body, headers=AUTH).status_code == 201
        settings = {"enabled": False, "learnFrom": None}
        browser.put("/api/calibration/settings", json=settings, headers=AUTH)
        browser.put("/api/profiles/active", json={"active": "brisk"}, headers=AUTH)
        favourite = {"fromId": "stoparea:a", "toId": "stoparea:b", "label": "Work"}
        assert (
            browser.put(
                "/api/favourites", json={"favourites": [favourite]}, headers=AUTH
            ).status_code
            == 200
        )
        browser.put("/api/account/settings", json={"onboarded": True}, headers=AUTH)
        r = browser.get("/api/account/export", headers=AUTH)
        assert r.status_code == 200
        assert "attachment" in r.headers["content-disposition"]
        export = AccountExport.model_validate_json(r.content)
        assert export.account.username == "alice" and export.account.id == aid
        assert [o.record.id for o in export.outcomes] == ["a0", "a1", "a2"]
        assert export.calibration_settings.enabled is False
        assert export.profiles.active == "brisk" and len(export.profiles.profiles) == 4
        assert [f.model_dump(by_alias=True) for f in export.favourites] == [favourite]
        assert export.settings.onboarded is True
        assert len(export.passkeys) == 1 and export.recovery_codes_left == 8
        assert any(s.current for s in export.sessions)
        assert [e.action for e in export.audit] == ["account.created"]
        # An admin's action on the account shows the admin by id only.
        admin_id = state(admin)["account"]["id"]
        svc = services(admin)
        assert svc.accounts.set_disabled(admin_id, aid, True, svc.now())
        assert svc.accounts.set_disabled(admin_id, aid, False, svc.now())
        use_session(browser, svc.accounts.create_session(aid, svc.now()))
        export = AccountExport.model_validate_json(browser.get("/api/account/export").content)
        disabled = next(e for e in export.audit if e.action == "account.disabled")
        assert (disabled.actor_id, disabled.actor, disabled.target) == (admin_id, None, "alice")
        assert "jasper" not in browser.get("/api/account/export").text
        assert "public_key" not in r.text and "publicKey" not in r.text
        # Deleting needs a step-up and the username typed again.
        svc = services(admin)  # the sign-up's passkey check, 400 s ago
        svc.accounts.stepped_up(token_hash(browser.cookies["__Host-sprinter"]), svc.now() - 400)
        r = browser.post("/api/account/delete", json={"confirmUsername": "alice"}, headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (403, "step-up-required")
        step_up(browser, browser.cookies["__Host-sprinter"])
        r = browser.post("/api/account/delete", json={"confirmUsername": "bob"}, headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (422, "confirmation-mismatch")
        host = services(admin).host
        loaded = host.loaded()
        if loaded is not None:  # the engine host knows the account until it is deleted
            host.await_fit(aid, loaded, 30)
        host.outcomes_changed(aid)
        r = browser.post("/api/account/delete", json={"confirmUsername": "ALICE"}, headers=AUTH)
        assert r.status_code == 204 and "Max-Age=0" in r.headers["set-cookie"]
        for table in (host._summaries, host._views, host._engines, host._generation, host._due):
            assert aid not in table
        assert services(admin).accounts.row_counts(aid) == dict.fromkeys(
            ("accounts", "passkeys", "sessions", "recovery_codes", "links", "profiles",
             "favourites", "outcomes", "settings", "fits"), 0
        )  # fmt: skip
        with closing(sqlite3.connect(tmp_path / "sprinter.db")) as conn:
            for query in (
                "SELECT COUNT(*) FROM outcomes WHERE account_id = ?",
                "SELECT COUNT(*) FROM settings WHERE account_id = ?",
                "SELECT COUNT(*) FROM passkeys WHERE account_id = ?",
                "SELECT COUNT(*) FROM sessions WHERE account_id = ?",
                "SELECT COUNT(*) FROM profiles WHERE account_id = ?",
                "SELECT COUNT(*) FROM recovery_codes WHERE account_id = ?",
                "SELECT COUNT(*) FROM accounts WHERE id = ?",
            ):
                assert conn.execute(query, (aid,)).fetchone()[0] == 0, query
            audit = conn.execute("SELECT action FROM audit WHERE target_id = ?", (aid,)).fetchall()
        assert ("account.deleted",) in audit
        assert sign_in(other_client(admin), device).status_code == 401
        assert state(other_client(admin))["signUp"] == "open"
        # The name is free again.
        sign_up(other_client(admin), SoftAuthenticator(), "alice")


# ---- the inactive cleanup ----------------------------------------------------------------------


def test_inactive_accounts_are_deleted_but_never_the_last_admin(tmp_path: Path) -> None:
    install_snapshot(tmp_path, SAMPLE, SAMPLE_ID)
    with running_app(tmp_path) as (client, host):
        svc = services(client)
        admin = svc.accounts.account_by_username("tester")
        old, old_token = make_account(client, "old")
        edge, _ = make_account(client, "edge")
        recent, _ = make_account(client, "recent")
        assert admin is not None
        # The old account is known to the engine host: a fit and an engine.
        svc.outcomes.put(
            old.id, StoredOutcome.model_validate({"record": record("x"), "display": None})
        )
        loaded = host.loaded()
        assert loaded is not None
        assert host.await_fit(old.id, loaded, 30) is not None
        assert old.id in host._summaries
        day = NOW // DAY_S
        with closing(sqlite3.connect(tmp_path / "sprinter.db")) as conn:
            for account, age in ((old, 549), (admin, 600), (edge, 548), (recent, 500)):
                conn.execute(
                    "UPDATE accounts SET last_seen_day = ? WHERE id = ?", (day - age, account.id)
                )
            conn.commit()
        deleted = run_cleanup(svc.accounts, host, NOW, 548, 365)
        assert deleted == [old.id]  # 549 days: deleted; 548: kept; the last admin: kept
        for kept in (admin, edge, recent):
            assert svc.accounts.account(kept.id) is not None
        assert svc.accounts.account(old.id) is None
        assert svc.outcomes.count(old.id) == 0
        for table in (host._summaries, host._views, host._engines, host._generation):
            assert old.id not in table  # forget() ran
        use_session(client, old_token)
        assert client.get("/api/status").status_code == 401
        entries = svc.accounts.audit_page(None, 10).entries
        assert entries[0].action == "account.deleted-inactive" and entries[0].actor_id is None
        # Old audit entries and ended sessions go too.
        run_cleanup(svc.accounts, host, NOW + 400 * DAY_S, 10_000, 365)
        assert svc.accounts.audit_page(None, 10).entries == []


# ---- isolation ---------------------------------------------------------------------------------


def test_one_account_cannot_read_change_or_delete_anothers_data(tmp_path: Path) -> None:
    with running_app(tmp_path) as (alice, _):
        body = {"record": record("shared-id"), "display": None}
        assert alice.post("/api/outcomes", json=body, headers=AUTH).status_code == 201
        alice.put(
            "/api/calibration/settings", json={"enabled": False, "learnFrom": None}, headers=AUTH
        )
        _, token = make_account(alice, "bob")
        bob = other_client(alice)
        use_session(bob, token)
        assert bob.get("/api/outcomes", headers=AUTH).json() == []
        assert bob.get("/api/outcomes/export", headers=AUTH).json()["records"] == []
        assert bob.get("/api/calibration/settings", headers=AUTH).json()["enabled"] is True
        r = bob.patch("/api/outcomes/shared-id", json={"spare_s": 1}, headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (404, "not-found")
        assert bob.delete("/api/outcomes/shared-id", headers=AUTH).status_code == 404
        # The same id in Bob's log is Bob's own record; Alice's stays as it was.
        mine = {"record": {**record("shared-id"), "outcome": "missed"}, "display": None}
        assert bob.post("/api/outcomes", json=mine, headers=AUTH).status_code == 201
        assert alice.get("/api/outcomes", headers=AUTH).json()[0]["record"]["outcome"] == "just"
        assert bob.delete("/api/outcomes/shared-id", headers=AUTH).status_code == 204
        assert len(alice.get("/api/outcomes", headers=AUTH).json()) == 1
        # Import goes into the importing account only.
        file = {"exported_at": NOW, "app_version": "x", "records": [record("imp")]}
        assert bob.post("/api/outcomes/import", json=file, headers=AUTH).json()["added"] == 1
        assert [o["record"]["id"] for o in alice.get("/api/outcomes", headers=AUTH).json()] == [
            "shared-id"
        ]


def test_imports_are_limited_per_account(tmp_path: Path) -> None:
    limits = Limits.build(LimitSettings(import_per_account_hour=1))
    with running_app(tmp_path, limits=limits) as (alice, _):
        file = {"exported_at": NOW, "app_version": "x", "records": [record("a")]}
        assert alice.post("/api/outcomes/import", json=file, headers=AUTH).status_code == 200
        r = alice.post("/api/outcomes/import", json=file, headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (429, "rate-limited")
        _, token = make_account(alice, "bob")
        bob = other_client(alice)
        use_session(bob, token)
        assert bob.post("/api/outcomes/import", json=file, headers=AUTH).status_code == 200


# ---- logs and the audit log --------------------------------------------------------------------


def test_logs_and_the_audit_log_hold_no_secrets_or_journeys(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    install_snapshot(
        tmp_path,
        Path(__file__).resolve().parents[2] / "data/fixtures/snapshots/contract-sample",
        "contract-sample-v1",
    )
    with with_admin(tmp_path) as (admin, admin_device):
        device = SoftAuthenticator()
        browser = other_client(admin)
        codes = sign_up(browser, device, "secretname")["recoveryCodes"]
        browser.post(
            "/api/outcomes",
            json={"record": record("outcome-private"), "display": None},
            headers=AUTH,
        )
        browser.post(
            "/api/search",
            json={
                "from": "stoparea:ut",
                "to": "stoparea:asd",
                "departAfter": 1796994000,
                "profileId": "running",
            },
            headers=AUTH,
        )
        other_client(admin).post(
            "/api/auth/recover", json={"username": "secretname", "code": "nope"}, headers=AUTH
        )
        recover = other_client(admin)
        recover.post(
            "/api/auth/recover", json={"username": "secretname", "code": codes[0]}, headers=AUTH
        )
        sign_in(other_client(admin), device, tamper=True)
        assert real_step_up(admin, admin_device).status_code == 200
        admin.get("/api/admin/accounts", headers=AUTH)
        token = browser.cookies["__Host-sprinter"]
    text = caplog.text
    assert "POST /api/auth/signup/finish 201" in text
    assert "POST /api/search 200" in text
    for secret in ("secretname", "jasper", token, codes[0], codes[1], "outcome-private",
                   "stoparea:ut", "stoparea:asd", "rtd-6"):  # fmt: skip
        assert secret not in text, secret
    with closing(sqlite3.connect(tmp_path / "sprinter.db")) as conn:
        rows = conn.execute("SELECT * FROM audit").fetchall()
        columns = [d[1] for d in conn.execute("PRAGMA table_info(audit)")]
    assert columns == ["id", "at", "actor_id", "action", "target_id"]
    flat = json.dumps(rows)
    for secret in ("secretname", "jasper", "outcome-private", "stoparea", codes[0]):
        assert secret not in flat


# ---- the outcome import into an account (make golden-outcomes USERNAME=...) ---------------------


def test_an_outcome_file_is_imported_into_one_account(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from sprinter_api.accounts import import_outcomes

    with running_app(tmp_path) as (client, _):
        bob, _ = make_account(client, "bob")
        file = tmp_path / "golden.json"
        records = [record("g1"), record("g2")]
        file.write_text(
            json.dumps({"exported_at": NOW, "app_version": "golden", "records": records}),
            encoding="utf-8",
        )
        args = ["--username", "BOB", "--file", str(file), "--data-dir", str(tmp_path)]
        assert import_outcomes.main(args) == 0
        assert import_outcomes.main(args) == 0  # again: nothing new
        out = capsys.readouterr().out
        assert "imported 2 outcome(s)" in out and "imported 0 outcome(s); 2 were" in out
        assert "bob" not in out.lower()
        assert services(client).outcomes.count(bob.id) == 2
        assert client.get("/api/outcomes", headers=AUTH).json() == []  # tester's log is apart
        missing = ["--username", "nobody", "--file", str(file), "--data-dir", str(tmp_path)]
        assert import_outcomes.main(missing) == 1
        bad = ["--username", "no way", "--file", str(file), "--data-dir", str(tmp_path)]
        assert import_outcomes.main(bad) == 2
