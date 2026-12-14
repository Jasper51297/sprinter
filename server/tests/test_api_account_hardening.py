"""Accounts under attack: bounded scrypt and one recovery at a time per address, challenge
stores that one client cannot flush, caps on sessions and passkeys, the bulk clean-up and cap
records, the account-change guard, the account's own events, and the smaller hardening (passkey
removal ends its sessions, userHandle required, old sessions end, the counter only moves
forward, a disabled account's link stays unspent)."""

from __future__ import annotations

import hashlib
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from api_helpers import (
    AUTH,
    NOW,
    REPO,
    account_id,
    make_account,
    running_app,
    services,
    step_up,
    use_session,
)
from passkey_helpers import SoftAuthenticator, b64url, unb64url
from sprinter_api.accounts import tokens
from sprinter_api.accounts.passkeys import (
    Ceremonies,
    CeremoniesFull,
    RelyingParty,
    SignedCeremonies,
)
from sprinter_api.errors import ApiProblem
from sprinter_api.limits import Limits, LimitSettings
from sprinter_contracts.account import (
    MAX_PASSKEYS,
    MAX_SESSIONS,
    RESERVED_PREFIXES,
    RESERVED_USERNAMES,
)
from test_api_accounts import (
    PRIVACY,
    other_client,
    real_step_up,
    record,
    sign_in,
    sign_up,
    state,
    with_admin,
)

RP = RelyingParty("sprinter.example.org", "https://sprinter.example.org")


# ---- S1: recovery cannot exhaust memory -----------------------------------------------------


def test_one_recovery_at_a_time_per_address_and_bounded_hashing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    running = [0, 0]
    lock = threading.Lock()
    real = tokens.hashlib.scrypt

    def slow(*a: Any, **kw: Any) -> bytes:
        with lock:
            running[0] += 1
            running[1] = max(running[1], running[0])
        time.sleep(0.05)
        try:
            return real(*a, **kw)
        finally:
            with lock:
                running[0] -= 1

    monkeypatch.setattr(tokens.hashlib, "scrypt", slow)
    with with_admin(tmp_path) as (admin, _):
        codes: list[int] = []
        barrier = threading.Barrier(12)

        def attempt(i: int, address: str) -> None:
            c = other_client(admin, address)
            barrier.wait()
            r = c.post(
                "/api/auth/recover", json={"username": f"nobody{i}", "code": "x"}, headers=AUTH
            )
            codes.append(r.status_code)

        # Twelve at once from one address: one is hashed at a time, and at most five count.
        threads = [threading.Thread(target=attempt, args=(i, "203.0.113.1")) for i in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        assert codes.count(401) <= 5 and set(codes) <= {401, 429}
        # From many addresses at once, at most HASHING_AT_ONCE hashes run together.
        running[1] = 0
        codes.clear()
        barrier = threading.Barrier(12)
        threads = [threading.Thread(target=attempt, args=(i, f"198.51.100.{i}")) for i in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        assert running[1] <= tokens.HASHING_AT_ONCE
        assert set(codes) <= {401, 503}


# ---- M3: challenges -------------------------------------------------------------------------


def test_a_key_cannot_flush_another_keys_challenges() -> None:
    store = Ceremonies(max_pending=10, per_key=3)
    victim = store.start("signin", RP, key="victim")
    for _ in range(50):  # one key keeps at most three pending
        store.start("signin", RP, key="attacker")
    assert len(store) == 4
    for i in range(6):
        store.start("signin", RP, key=f"addr{i}")
    with pytest.raises(CeremoniesFull):  # full of live challenges: new ones are refused
        store.start("signin", RP, key="late")
    credential = {"response": {"clientDataJSON": _client_data(victim.challenge)}}
    assert store.take(credential, "signin") is victim


def _client_data(challenge: bytes) -> str:
    import base64
    import json

    raw = json.dumps(
        {
            "type": "webauthn.get",
            "challenge": base64.urlsafe_b64encode(challenge).rstrip(b"=").decode(),
            "origin": RP.origin,
        }
    ).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def test_ceremonies_are_limited_and_kept_apart(tmp_path: Path) -> None:
    limits = Limits.build(LimitSettings(ceremonies_per_account_minute=5))
    with with_admin(tmp_path, limits=limits) as (admin, _):
        victim_device = SoftAuthenticator()
        sign_up(other_client(admin, "198.51.100.7"), victim_device, "victim")
        victim = other_client(admin, "198.51.100.7")
        options = victim.post("/api/auth/signin/options", headers=AUTH).json()
        # A signed-in account asking for registration options: rate-limited, and never more
        # than four pending; none of it touches the anonymous store.
        attacker = other_client(admin, "203.0.113.9")
        sign_up(attacker, SoftAuthenticator(), "attacker")
        step_up(attacker, attacker.cookies["__Host-sprinter"])
        answers = [
            attacker.post("/api/account/passkeys/options", headers=AUTH).status_code
            for _ in range(8)
        ]
        assert answers.count(200) == 5 and answers.count(429) == 3
        assert len(services(admin).account_ceremonies) <= 5
        # Anonymous sign-in options from another address do not evict the victim's.
        for _ in range(30):
            other_client(admin, "203.0.113.10").post("/api/auth/signin/options", headers=AUTH)
        r = victim.post(
            "/api/auth/signin/finish", json={"credential": victim_device.get(options)}, headers=AUTH
        )
        assert r.status_code == 200
        # An expired or unknown challenge is not a credential failure: no lockout follows.
        late = other_client(admin, "192.0.2.50")
        for _ in range(8):
            stale = victim_device.get(options)  # its challenge was spent above
            r = late.post("/api/auth/signin/finish", json={"credential": stale}, headers=AUTH)
            assert (r.status_code, r.json()["code"]) == (400, "challenge-expired")
        assert sign_in(late, victim_device).status_code == 200


# ---- M4: caps ---------------------------------------------------------------------------------


def test_sessions_and_passkeys_have_caps(tmp_path: Path) -> None:
    with with_admin(tmp_path) as (admin, _):
        device = SoftAuthenticator()
        browser = other_client(admin)
        sign_up(browser, device, "hoarder")
        aid = account_id(admin, "hoarder")
        first = browser.cookies["__Host-sprinter"]
        for _ in range(MAX_SESSIONS + 5):
            assert sign_in(other_client(admin), device).status_code == 200
        assert services(admin).accounts.row_counts(aid)["sessions"] == MAX_SESSIONS
        use_session(browser, first)
        assert browser.get("/api/status").status_code == 401  # the oldest went first
        assert sign_in(browser, device).status_code == 200
        extra = SoftAuthenticator()
        for _ in range(MAX_PASSKEYS - 1):
            r = browser.post("/api/account/passkeys/options", headers=AUTH)
            created = browser.post(
                "/api/account/passkeys/finish",
                json={"credential": extra.create(r.json())},
                headers=AUTH,
            )
            assert created.status_code == 201
        r = browser.post("/api/account/passkeys/options", headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (409, "passkey-limit")
        assert len(browser.get("/api/account/sessions").json()) <= MAX_SESSIONS


# ---- M7: bulk clean-up and cap records ----------------------------------------------------------


def test_bulk_clean_up_and_cap_records(tmp_path: Path) -> None:
    now = [float(NOW)]
    with with_admin(tmp_path, clock=lambda: now[0]) as (admin, device):
        for i in range(4):
            sign_up(other_client(admin, f"198.51.100.{i}"), SoftAuthenticator(), f"spam{i}")
        keeper = other_client(admin, "192.0.2.9")
        sign_up(keeper, SoftAuthenticator(), "keeper")
        assert (
            keeper.post(
                "/api/outcomes", json={"record": record("k"), "display": None}, headers=AUTH
            ).status_code
            == 201
        )
        caps = {"mode": "open", "perAddressPerHour": 100, "perDay": 6, "maxAccounts": 100}
        assert admin.put("/api/admin/sign-up", json=caps, headers=AUTH).status_code == 200
        late = other_client(admin, "198.51.100.99")
        r = late.post(
            "/api/auth/signup/options", json={"username": "toolate", **PRIVACY}, headers=AUTH
        )
        credential = SoftAuthenticator().create(r.json())
        r = late.post("/api/auth/signup/finish", json={"credential": credential}, headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (429, "sign-up-limit")
        view = admin.get("/api/admin/sign-up", headers=AUTH).json()
        assert view["perDayHitAt"] == NOW and view["maxAccountsHitAt"] is None
        assert (view["accounts"], view["createdLastDay"]) == (6, 6)
        body = {"action": "disable", "createdFrom": NOW - 10, "createdTo": NOW + 10}
        assert admin.post("/api/admin/accounts/bulk", json=body, headers=AUTH).json() == {
            "accounts": 4
        }
        listed = {
            a["username"]: a
            for a in admin.get("/api/admin/accounts", headers=AUTH).json()["accounts"]
        }
        assert all(listed[f"spam{i}"]["disabled"] for i in range(4))
        assert not listed["keeper"]["disabled"] and not listed["jasper"]["disabled"]
        body = {**body, "action": "delete"}
        assert admin.post("/api/admin/accounts/bulk", json=body, headers=AUTH).json() == {
            "accounts": 4
        }
        names = {
            a["username"] for a in admin.get("/api/admin/accounts", headers=AUTH).json()["accounts"]
        }
        assert names == {"jasper", "keeper"}
        bad = {**body, "createdTo": NOW - 20}
        assert admin.post("/api/admin/accounts/bulk", json=bad, headers=AUTH).status_code == 422
        del device


# ---- the account-change guard and the account's own events --------------------------------------


def test_a_request_for_another_account_is_refused(tmp_path: Path) -> None:
    with running_app(tmp_path) as (client, _):
        me = account_id(client)
        assert client.get("/api/status", headers={"X-Sprinter-Account": me}).status_code == 200
        assert client.get("/api/status").status_code == 200  # no header: as before
        r = client.post(
            "/api/outcomes",
            json={"record": record("x"), "display": None},
            headers={**AUTH, "X-Sprinter-Account": "someone-else-entirely"},
        )
        assert (r.status_code, r.json()["code"]) == (409, "account-changed")
        assert client.get("/api/outcomes", headers=AUTH).json() == []  # nothing filed
        # The auth state (and the other public routes) never refuse for the header: it is how
        # the app learns whose session it is.
        r = client.get("/api/auth/state", headers={"X-Sprinter-Account": "someone-else-entirely"})
        assert r.status_code == 200 and r.json()["account"]["id"] == me
        r = client.post(
            "/api/auth/signin/options", headers={**AUTH, "X-Sprinter-Account": "someone-else"}
        )
        assert r.status_code == 200
        # A stale tab can always sign out.
        r = client.post(
            "/api/auth/signout", headers={**AUTH, "X-Sprinter-Account": "someone-else-entirely"}
        )
        assert r.status_code == 204
        assert client.get("/api/status").status_code == 401


def test_an_account_exports_at_most_three_times_an_hour(tmp_path: Path) -> None:
    with running_app(tmp_path, limits=Limits.build(LimitSettings())) as (client, _):
        for _ in range(3):
            assert client.get("/api/outcomes/export", headers=AUTH).status_code == 200
        r = client.get("/api/account/export", headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (429, "rate-limited")


def test_the_account_sees_its_own_security_events(tmp_path: Path) -> None:
    with with_admin(tmp_path) as (admin, admin_device):
        device = SoftAuthenticator()
        browser = other_client(admin)
        codes = sign_up(browser, device, "alice")["recoveryCodes"]
        aid = account_id(admin, "alice")
        passkeys = browser.get("/api/account/passkeys").json()
        browser.patch(
            f"/api/account/passkeys/{passkeys[0]['id']}", json={"label": "Phone"}, headers=AUTH
        )
        assert real_step_up(admin, admin_device).status_code == 200
        admin.put(f"/api/admin/accounts/{aid}/disabled", json={"disabled": True}, headers=AUTH)
        admin.put(f"/api/admin/accounts/{aid}/disabled", json={"disabled": False}, headers=AUTH)
        spare = admin.post(f"/api/admin/accounts/{aid}/recovery-link", headers=AUTH).json()
        admin.delete(f"/api/admin/links/{spare['id']}", headers=AUTH)
        admin.post(f"/api/admin/accounts/{aid}/recovery-link", headers=AUTH)
        recovered = other_client(admin, "192.0.2.77")
        assert (
            recovered.post(
                "/api/auth/recover", json={"username": "alice", "code": codes[0]}, headers=AUTH
            ).status_code
            == 200
        )
        assert sign_in(browser, device).status_code == 200
        browser.post("/api/account/sessions/sign-out-others", headers=AUTH)
        page = browser.get("/api/account/events?limit=4", headers=AUTH).json()
        assert len(page["entries"]) == 4 and page["nextBefore"] is not None
        older = browser.get(f"/api/account/events?before={page['nextBefore']}", headers=AUTH).json()
        events = page["entries"] + older["entries"]
        seen = [(e["action"], e["actor"]) for e in events]
        assert seen == [
            ("sessions.ended", "you"),
            ("recovery.code-used", "you"),
            ("link.recovery-created", "admin"),
            ("link.revoked", "admin"),
            ("link.recovery-created", "admin"),
            ("account.enabled", "admin"),
            ("account.disabled", "admin"),
            ("passkey.renamed", "you"),
            ("account.created", "you"),
        ]
        text = str(page) + str(older)
        assert "jasper" not in text and account_id(admin, "jasper") not in text
        assert set(events[0]) == {"id", "at", "action", "actor"}


def test_account_event_ids_are_the_accounts_own_and_a_link_is_an_admins_doing(
    tmp_path: Path,
) -> None:
    from sprinter_api.accounts.store import EVENT_ID_SCALE

    with with_admin(tmp_path) as (admin, admin_device):
        browser = other_client(admin)
        sign_up(browser, SoftAuthenticator(), "alice")
        aid = account_id(admin, "alice")
        before = browser.get("/api/account/events", headers=AUTH).json()["entries"]
        assert [e["id"] for e in before] == [NOW * EVENT_ID_SCALE]  # its first event
        assert real_step_up(admin, admin_device).status_code == 200
        sign_up(other_client(admin, "192.0.2.5"), SoftAuthenticator(), "bob")
        bid = account_id(admin, "bob")
        for _ in range(3):  # other accounts' events leave alice's ids as they are
            admin.put(f"/api/admin/accounts/{bid}/disabled", json={"disabled": True}, headers=AUTH)
            admin.put(f"/api/admin/accounts/{bid}/disabled", json={"disabled": False}, headers=AUTH)
        link = admin.post(f"/api/admin/accounts/{aid}/recovery-link", headers=AUTH).json()
        r = other_client(admin, "192.0.2.6").post(
            "/api/auth/recover/link", json={"token": link["token"]}, headers=AUTH
        )
        assert r.status_code == 200
        events = browser.get("/api/account/events", headers=AUTH).json()["entries"]
        assert [(e["action"], e["actor"], e["id"]) for e in events] == [
            ("recovery.link-used", "admin", NOW * EVENT_ID_SCALE + 2),
            ("link.recovery-created", "admin", NOW * EVENT_ID_SCALE + 1),
            ("account.created", "you", NOW * EVENT_ID_SCALE),
        ]
        page = browser.get(f"/api/account/events?before={events[1]['id']}", headers=AUTH).json()
        assert [e["action"] for e in page["entries"]] == ["account.created"]
        r = browser.get(f"/api/account/events?before={2**60}", headers=AUTH)
        assert r.status_code == 422  # beyond any id
        # An id that names no event (past that second's events) starts before its second.
        past = browser.get(
            f"/api/account/events?before={NOW * EVENT_ID_SCALE + 50}", headers=AUTH
        ).json()
        assert past["entries"] == []


def test_bulk_actions_skip_an_account_that_changed_meanwhile(tmp_path: Path) -> None:
    from sprinter_api.accounts.store import AccountStore

    with running_app(tmp_path) as (client, _):
        svc = services(client)
        admin_id = account_id(client)
        logger, logger_token = make_account(client, "logger")
        promoted, _ = make_account(client, "promoted")
        idle, _ = make_account(client, "idle")
        original = AccountStore.delete_account

        def changed_meanwhile(
            self: Any, actor: Any, target_id: str, now: int, *a: Any, **kw: Any
        ) -> Any:
            if target_id == logger.id:  # its first outcome arrives after the pick
                use_session(client, logger_token)
                body = {"record": record("first"), "display": None}
                assert client.post("/api/outcomes", json=body, headers=AUTH).status_code == 201
            if target_id == promoted.id:  # made an admin after the pick
                svc.outcomes.run(
                    lambda db: db.execute(
                        "UPDATE accounts SET role = 'admin' WHERE id = ?", (promoted.id,)
                    )
                )
            return original(self, actor, target_id, now, *a, **kw)

        AccountStore.delete_account = changed_meanwhile  # type: ignore[method-assign]
        try:
            done = svc.accounts.bulk(admin_id, "delete", 0, 2**40, svc.now())
        finally:
            AccountStore.delete_account = original  # type: ignore[method-assign]
        assert done == [idle.id]
        assert svc.outcomes.count(logger.id) == 1 and svc.accounts.account(promoted.id) is not None
        disabler, _ = make_account(client, "disabler")
        svc.outcomes.run(
            lambda db: db.execute("UPDATE accounts SET role = 'admin' WHERE id = ?", (disabler.id,))
        )
        assert disabler.id not in svc.accounts.bulk(admin_id, "disable", 0, 2**40, svc.now())


def test_a_refused_deletion_leaves_everything_in_place(tmp_path: Path) -> None:
    """The last-admin check and the deletion of the account row are one transaction, before any
    outcome goes: an admin disabled while the deletion runs cannot leave it half done."""
    with running_app(tmp_path) as (client, _):
        svc = services(client)
        other_admin = account_id(client)
        target, token = make_account(client, "target")
        svc.outcomes.run(
            lambda db: db.execute("UPDATE accounts SET role = 'admin' WHERE id = ?", (target.id,))
        )
        use_session(client, token)
        for i in range(3):
            body = {"record": record(f"r{i}"), "display": None}
            assert client.post("/api/outcomes", json=body, headers=AUTH).status_code == 201
        calls = [0]
        real_run, real_transaction = svc.outcomes.run, svc.outcomes.transaction

        def disable_other_admin_on_the_third_call() -> None:
            calls[0] += 1  # the third store call is after any up-front check
            if calls[0] == 3:
                real_run(
                    lambda db: db.execute(
                        "UPDATE accounts SET disabled = 1 WHERE id = ?", (other_admin,)
                    )
                )

        def run(fn: Any) -> Any:
            disable_other_admin_on_the_third_call()
            return real_run(fn)

        def transaction(fn: Any) -> Any:
            disable_other_admin_on_the_third_call()
            return real_transaction(fn)

        svc.outcomes.run, svc.outcomes.transaction = run, transaction  # type: ignore[method-assign]
        try:
            deleted = svc.accounts.delete_account(target.id, target.id, svc.now())
        except ApiProblem as exc:
            assert exc.code == "last-admin"
            deleted = False
        finally:
            svc.outcomes.run, svc.outcomes.transaction = real_run, real_transaction  # type: ignore[method-assign]
        # Either all of it went, or none of it.
        if deleted:
            assert svc.accounts.account(target.id) is None and svc.outcomes.count(target.id) == 0
        else:
            assert svc.accounts.account(target.id) is not None
            assert svc.outcomes.count(target.id) == 3


# ---- the smaller hardening ------------------------------------------------------------------


def test_sign_in_needs_the_user_handle(tmp_path: Path) -> None:
    with with_admin(tmp_path) as (admin, _):
        device = SoftAuthenticator()
        sign_up(other_client(admin), device, "dave")
        fresh = other_client(admin, "10.0.0.2")
        r = fresh.post("/api/auth/signin/options", headers=AUTH)
        credential = device.get(r.json())
        del credential["response"]["userHandle"]
        r = fresh.post("/api/auth/signin/finish", json={"credential": credential}, headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (401, "passkey-failed")


def test_signing_up_or_recovering_ends_the_session_the_browser_held(tmp_path: Path) -> None:
    with with_admin(tmp_path) as (admin, _):
        device = SoftAuthenticator()
        browser = other_client(admin)
        codes = sign_up(browser, device, "erin")["recoveryCodes"]
        old = browser.cookies["__Host-sprinter"]
        aid = account_id(admin, "erin")
        assert (
            browser.post(
                "/api/auth/recover", json={"username": "erin", "code": codes[0]}, headers=AUTH
            ).status_code
            == 200
        )
        assert not services(admin).accounts.session_exists(hashlib.sha256(old.encode()).hexdigest())
        held = browser.cookies["__Host-sprinter"]
        sign_up(browser, SoftAuthenticator(), "frank")
        assert not services(admin).accounts.session_exists(
            hashlib.sha256(held.encode()).hexdigest()
        )
        del aid


def test_the_signature_counter_only_moves_forward(tmp_path: Path) -> None:
    with running_app(tmp_path) as (client, _):
        svc = services(client)
        passkey = svc.accounts.passkeys(account_id(client))[0]
        svc.accounts.passkey_used(passkey.id, 10, False, NOW)
        svc.accounts.passkey_used(passkey.id, 3, False, NOW)
        assert svc.accounts.passkeys(account_id(client))[0].sign_count == 10


def test_a_disabled_accounts_recovery_link_stays_unspent(tmp_path: Path) -> None:
    with with_admin(tmp_path) as (admin, admin_device):
        sign_up(other_client(admin), SoftAuthenticator(), "gina")
        aid = account_id(admin, "gina")
        link = admin.post(f"/api/admin/accounts/{aid}/recovery-link", headers=AUTH).json()
        admin.put(f"/api/admin/accounts/{aid}/disabled", json={"disabled": True}, headers=AUTH)
        r = other_client(admin).post(
            "/api/auth/recover/link", json={"token": link["token"]}, headers=AUTH
        )
        assert (r.status_code, r.json()["code"]) == (403, "account-disabled")
        admin.put(f"/api/admin/accounts/{aid}/disabled", json={"disabled": False}, headers=AUTH)
        r = other_client(admin).post(
            "/api/auth/recover/link", json={"token": link["token"]}, headers=AUTH
        )
        assert r.status_code == 200
        del admin_device


def test_the_reserved_names_reach_the_app() -> None:
    limits = (REPO / "web/contracts/src/generated/limits.ts").read_text(encoding="utf-8")
    assert "export const ACCOUNT_LIMITS" in limits
    for name in (*RESERVED_USERNAMES, *RESERVED_PREFIXES):
        assert f'"{name}"' in limits
    from sprinter_api.accounts.routes import username_allowed

    assert not username_allowed("Admin-team") and username_allowed("jasper")


def test_the_auth_state_names_the_audit_retention(tmp_path: Path) -> None:
    with running_app(tmp_path, sprinter_audit_days=90) as (client, _):
        assert state(client)["auditDays"] == 90


# ---- R2: ceremonies without a session keep nothing until they succeed -----------------------


def _credential(challenge: bytes) -> dict[str, Any]:
    return {"response": {"clientDataJSON": _client_data(challenge)}}


def test_signed_challenges_carry_their_ceremony_and_are_spent_once() -> None:
    now = [1_800_000_000.0]
    store = SignedCeremonies(key=b"k" * 32, clock=lambda: now[0], max_spent=2)
    handle = b"h" * 32
    signup = store.start(
        "signup", RP, username="newcomer", user_handle=handle, invite_hash="ab" * 32
    )
    taken = store.take(_credential(signup.challenge), "signup", RP)
    assert taken is not None
    assert (taken.username, taken.user_handle, taken.invite_hash) == ("newcomer", handle, "ab" * 32)
    signin = store.start("signin", RP)
    assert store.take(_credential(signin.challenge), "signin", RP) is not None
    forged = bytearray(signin.challenge)
    forged[10] ^= 1  # a random byte changed: the MAC no longer matches
    assert store.take(_credential(bytes(forged)), "signin", RP) is None
    assert store.take(_credential(signin.challenge), "signup", RP) is None  # another ceremony
    other_site = RelyingParty("other.example", "https://other.example")
    assert store.take(_credential(signin.challenge), "signin", other_site) is None
    restarted = SignedCeremonies(clock=lambda: now[0])  # another key, as after a restart
    assert restarted.take(_credential(signin.challenge), "signin", RP) is None
    assert store.spend(signin) is True
    assert store.take(_credential(signin.challenge), "signin", RP) is None  # spent
    assert store.spend(signin) is False
    assert store.spend(signup) is True
    with pytest.raises(CeremoniesFull):  # two live spent challenges held: refuse, never drop
        store.spend(store.start("signin", RP))
    now[0] += 301  # every challenge expired: refused, and the spent ones are let go
    late = store.start("signin", RP)
    assert store.take(_credential(signup.challenge), "signup", RP) is None
    assert store.spend(late) is True


def test_sign_in_options_from_many_addresses_keep_nothing_on_the_server(tmp_path: Path) -> None:
    with with_admin(tmp_path, limits=Limits.build(LimitSettings())) as (admin, _):
        svc = services(admin)
        device = SoftAuthenticator()
        sign_up(other_client(admin, "198.51.100.7"), device, "victim")
        for i in range(300):  # 300 /48s: no address limit stands in the way
            c = other_client(admin, f"2001:db8:{i:x}::1")
            for _ in range(4):
                assert c.post("/api/auth/signin/options", headers=AUTH).status_code == 200
        assert len(svc.ceremonies._spent) == 2  # the two sign-ups' challenges, nothing pending
        assert sign_in(other_client(admin, "198.51.100.8"), device).status_code == 200


def test_a_forged_expired_wrong_or_reused_sign_in_challenge_is_refused(tmp_path: Path) -> None:
    with with_admin(tmp_path) as (admin, _):
        svc = services(admin)
        device = SoftAuthenticator()
        sign_up(other_client(admin, "198.51.100.7"), device, "victim")
        browser = other_client(admin, "198.51.100.9")

        def finish(credential: dict[str, Any]) -> Any:
            return browser.post(
                "/api/auth/signin/finish", json={"credential": credential}, headers=AUTH
            )

        def options() -> dict[str, Any]:
            r = browser.post("/api/auth/signin/options", headers=AUTH)
            assert r.status_code == 200
            result: dict[str, Any] = r.json()
            return result

        forged = options()
        raw = bytearray(unb64url(forged["publicKey"]["challenge"]))
        raw[8] ^= 1
        forged["publicKey"]["challenge"] = b64url(bytes(raw))
        r = finish(device.get(forged))
        assert (r.status_code, r.json()["code"]) == (400, "challenge-expired")
        signup = browser.post(
            "/api/auth/signup/options", json={"username": "other", **PRIVACY}, headers=AUTH
        ).json()
        wrong = options()
        wrong["publicKey"]["challenge"] = signup["publicKey"]["challenge"]
        r = finish(device.get(wrong))  # a sign-up challenge answered as a sign-in
        assert (r.status_code, r.json()["code"]) == (400, "challenge-expired")
        stale = options()
        real_clock = svc.ceremonies._clock
        svc.ceremonies._clock = lambda: real_clock() + 301  # type: ignore[method-assign]
        r = finish(device.get(stale))
        assert (r.status_code, r.json()["code"]) == (400, "challenge-expired")
        svc.ceremonies._clock = real_clock  # type: ignore[method-assign]
        credential = device.get(options())
        assert finish(credential).status_code == 200
        r = other_client(admin, "198.51.100.10").post(
            "/api/auth/signin/finish", json={"credential": credential}, headers=AUTH
        )
        assert (r.status_code, r.json()["code"]) == (400, "challenge-expired")  # replayed


# ---- R3, R4: the recovery throttle ----------------------------------------------------------


def _recover(client: Any, username: str, code: str = "aaaa-bbbb-cccc") -> Any:
    return client.post("/api/auth/recover", json={"username": username, "code": code}, headers=AUTH)


def test_made_up_usernames_do_not_close_code_recovery_for_everyone(tmp_path: Path) -> None:
    from sprinter_api.auth import MAX_TRACKED_CLIENTS

    with with_admin(tmp_path, limits=Limits.build(LimitSettings())) as (admin, _):
        codes = sign_up(other_client(admin, "10.0.0.1"), SoftAuthenticator(), "grace")[
            "recoveryCodes"
        ]
        throttle = services(admin).limits.recovery_account
        for i in range(MAX_TRACKED_CLIENTS):  # failed attempts for made-up names fill its table
            held = throttle.reserve(f"ghost{i:05d}")
            assert not isinstance(held, int)
            throttle.settle(held, False)
        assert _recover(other_client(admin, "198.51.100.1"), "zz000").status_code == 401
        r = _recover(other_client(admin, "10.9.9.9"), "grace", codes[0])
        assert r.status_code == 200, r.text


def test_a_paused_username_or_a_busy_server_does_not_reset_an_address(tmp_path: Path) -> None:
    with with_admin(tmp_path, limits=Limits.build(LimitSettings())) as (admin, _):
        sign_up(other_client(admin, "10.0.0.1"), SoftAuthenticator(), "paused")
        sign_up(other_client(admin, "10.0.0.2"), SoftAuthenticator(), "target")
        for n in range(30):  # pause one username's code recovery
            _recover(other_client(admin, f"198.18.0.{n}"), "paused")
        attacker = other_client(admin, "203.0.113.50")
        for _ in range(2):
            assert _recover(attacker, "target").status_code == 401
        r = _recover(attacker, "paused")  # refused by the username's pause: never tried
        assert (r.status_code, r.json()["code"]) == (429, "too-many-attempts")
        assert _recover(attacker, "target").status_code == 401  # the third failure
        for _ in range(tokens.HASHING_AT_ONCE):  # every scrypt slot taken
            assert tokens._HASHING.acquire(blocking=False)
        try:
            r, took = _timed(lambda: _recover(attacker, "target"))
            assert (r.status_code, r.json()["code"]) == (503, "busy")
            assert took < 1.0  # no wait for a slot in a threadpool thread
        finally:
            for _ in range(tokens.HASHING_AT_ONCE):
                tokens._HASHING.release()
        assert _recover(attacker, "target").status_code == 401  # the fourth
        r = _recover(attacker, "target")  # the fifth locks the address out
        assert (r.status_code, r.json()["code"]) == (429, "too-many-attempts")


def _timed(fn: Any) -> tuple[Any, float]:
    started = time.perf_counter()
    result = fn()
    return result, time.perf_counter() - started


# ---- the last hardening: request limits on recovery and sign-in options ----------------------


def test_recovery_requests_are_limited_whatever_their_result(tmp_path: Path) -> None:
    limits = Limits.build(LimitSettings(recover_per_address_minute=4))
    with with_admin(tmp_path, limits=limits) as (admin, _):
        sign_up(other_client(admin, "10.0.0.1"), SoftAuthenticator(), "target")
        attacker = other_client(admin, "203.0.113.70")
        for _ in range(tokens.HASHING_AT_ONCE):  # busy: each attempt is refunded
            assert tokens._HASHING.acquire(blocking=False)
        try:
            codes = [_recover(attacker, "target").status_code for _ in range(3)]
            link = attacker.post("/api/auth/recover/link", json={"token": "x" * 43}, headers=AUTH)
            r = _recover(attacker, "target")
        finally:
            for _ in range(tokens.HASHING_AT_ONCE):
                tokens._HASHING.release()
        assert codes == [503, 503, 503] and link.status_code == 401
        assert (r.status_code, r.json()["code"]) == (429, "rate-limited")
        assert _recover(other_client(admin, "203.0.113.71"), "target").status_code == 401


def test_sign_in_options_are_limited_per_slash_48_too(tmp_path: Path) -> None:
    limits = Limits.build(LimitSettings(sign_in_options_per_address_minute=2))
    with with_admin(tmp_path, limits=limits) as (admin, _):
        codes = [
            other_client(admin, f"2001:db8:5:{i:x}::1")
            .post("/api/auth/signin/options", headers=AUTH)
            .status_code
            for i in range(9)
        ]
        assert codes == [200] * 8 + [429]  # four times the /64's limit for the whole /48
        other = other_client(admin, "2001:db8:6:1::1")
        assert other.post("/api/auth/signin/options", headers=AUTH).status_code == 200


def test_signed_challenges_expire_on_the_monotonic_clock() -> None:
    assert SignedCeremonies()._clock is time.monotonic
