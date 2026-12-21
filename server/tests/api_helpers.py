"""Shared setup for the API tests: settings, data directories with snapshots, accounts, and an
app whose engine has finished loading.

``running_app`` signs its client in by default: it creates an account straight in the store
(the claim of the first admin, with a stand-in passkey) and puts its session cookie in the
client's jar. ``AUTH`` is what the tests send along: the JSON content type the guard requires on
state-changing requests (the session travels as the cookie). ``passkey_helpers`` has the
software authenticator for tests that go through the real passkey routes."""

from __future__ import annotations

import hashlib
import itertools
import json
import os
import shutil
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from sprinter_api.accounts.passkeys import NewPasskey
from sprinter_api.accounts.store import Account, NewAccount
from sprinter_api.accounts.tokens import token_hash
from sprinter_api.app import create_app
from sprinter_api.deps import Services
from sprinter_api.engine_host import EngineHost, HostOptions, Loaded, default_warmup
from sprinter_api.guard import COOKIE
from sprinter_api.limits import Limits, LimitSettings
from sprinter_api.outcomes import OutcomeStore
from sprinter_contracts.account import SignUpSettings
from sprinter_contracts.realtime import OVERLAY_FILE, RealtimeOverlay
from sprinter_data.realtime.overlay_file import overlay_bytes
from sprinter_data.settings import Settings

REPO = Path(__file__).resolve().parents[2]
SAMPLE = REPO / "data/fixtures/snapshots/contract-sample"
SAMPLE_ID = "contract-sample-v1"
FIXTURE_GTFS = REPO / "data/fixtures/timetables/tt2027_20261214/gtfs.zip"
STATIONS = REPO / "data/stations"
DELAY_MODEL = REPO / "data/models/delay-model.json"
TOKEN = "device-token-for-tests"  # noqa: S105 - test fixture, not a secret
TOKEN_SHA = hashlib.sha256(TOKEN.encode()).hexdigest()
DEVICE = {"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}
"""The device token, for the claim routes."""
AUTH = {"Content-Type": "application/json"}
ORIGIN = "https://sprinter.example.org"
HOST = "sprinter.example.org"
OPEN = SignUpSettings(mode="open", per_address_per_hour=1000, per_day=10_000, max_accounts=10_000)
GENEROUS = LimitSettings(
    search_per_account_minute=10_000,
    search_per_address_minute=10_000,
    live_per_account_minute=10_000,
    live_ns_calls_per_minute=10_000,
    live_ns_calls_per_account_minute=10_000,
    import_per_account_hour=10_000,
    exports_per_account_hour=10_000,
    sign_up_options_per_address_hour=10_000,
    sign_in_options_per_address_minute=10_000,
    recover_per_address_minute=10_000,
)
"""Limits no ordinary test reaches; the tests of the limits pass their own."""
NOW = 1_797_250_000  # 2026-12-14 12:26:40 UTC, inside the fixture snapshot's days


def settings(tmp_path: Path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "ns_api_key": None,
        "sprinter_device_token_sha256": SecretStr(TOKEN_SHA),
        "sprinter_public_origin": ORIGIN,
        "sprinter_data_dir": tmp_path,
        "sprinter_stations_dir": tmp_path / "no-stations",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def install_snapshot(
    data_dir: Path, source: Path, name: str, snapshot_id: str | None = None
) -> Path:
    """Copy a snapshot directory into the data dir and point ``current.json`` at it. With
    ``snapshot_id``, the copy's manifest carries that id."""
    snapshots = data_dir / "runtime" / "snapshots"
    target = snapshots / name
    if not target.exists():
        shutil.copytree(source, target, ignore=shutil.ignore_patterns("expected.json"))
    if snapshot_id is not None:
        manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
        manifest["snapshot_id"] = snapshot_id
        (target / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (snapshots / "current.json").write_text(
        json.dumps({"snapshot_id": snapshot_id or name, "dir": name}), encoding="utf-8"
    )
    return target


def install_delay_model(data_dir: Path) -> None:
    target = data_dir / "models" / "delay-model.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(DELAY_MODEL, target)


_overlay_writes = itertools.count(1)


def write_overlay(data_dir: Path, body: bytes | dict[str, Any]) -> Path:
    """Write the overlay file (``body`` as a ``RealtimeOverlay``'s JSON, or raw bytes) with a
    modification time no earlier write had (file systems with coarse timestamps would otherwise
    hide quick successive writes)."""
    path = data_dir / "runtime" / OVERLAY_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(
        body if isinstance(body, bytes) else overlay_bytes(RealtimeOverlay.model_validate(body))
    )
    stamp = 1_700_000_000_000_000_000 + next(_overlay_writes) * 1_000_000
    os.utime(path, ns=(stamp, stamp))
    return path


def services(app_or_client: FastAPI | TestClient) -> Services:
    app = app_or_client.app if isinstance(app_or_client, TestClient) else app_or_client
    found: Services = app.state.services  # type: ignore[union-attr]
    return found


def bare_account(store: OutcomeStore, account_id: str) -> None:
    """An ``accounts`` row for store-level tests (writes need the account to exist)."""

    def insert(db: sqlite3.Connection) -> None:
        db.execute(
            "INSERT OR IGNORE INTO accounts (id, username, user_handle, role, created, "
            "last_seen_day, disabled, privacy_accepted, active_profile) "
            "VALUES (?, ?, ?, 'user', 0, 0, 0, 0, 'running')",
            (account_id, f"store-{account_id}"[:24], account_id.encode()),
        )

    store.run(insert)


def stand_in_passkey() -> NewPasskey:
    """A passkey row for accounts made in the store (it never verifies)."""
    return NewPasskey(os.urandom(16), b"stand-in public key", 0, False)


def make_account(
    app: FastAPI | TestClient, username: str, *, role: str | None = None
) -> tuple[Account, str]:
    """An account straight in the store, and the token of a session for it. The first account
    is made by the claim, so it is an admin; later ones are users. ``role`` changes that. An
    account that exists gets a new session."""
    svc = services(app)
    now = svc.now()
    known = svc.accounts.account_by_username(username)
    if known is not None:  # the same data dir again (a restart)
        return known, svc.accounts.create_session(known.id, now)
    claim = not svc.accounts.has_admin()
    account, token, _ = svc.accounts.create_account(
        NewAccount(
            username=username,
            user_handle=os.urandom(32),
            passkey=stand_in_passkey(),
            label="test",
            privacy_accepted=now,
            claim=claim,
        ),
        now,
        None if claim else OPEN,
    )
    if role is not None and account.role != role:
        assert svc.accounts.set_role(account.id, account.id, role, now)  # type: ignore[arg-type]
        found = svc.accounts.account(account.id)
        assert found is not None
        account = found
    return account, token


def use_session(client: TestClient, token: str | None) -> None:
    """Send ``token`` as the session cookie from now on (None: no cookie)."""
    client.cookies.clear()
    if token is not None:
        client.cookies.set(COOKIE, token, domain=client.base_url.host, path="/")


def step_up(client: TestClient, token: str) -> None:
    """Mark the session as having passed a passkey check now (the store's own call)."""
    svc = services(client)
    svc.accounts.stepped_up(token_hash(token), svc.now())


@contextmanager
def running_app(
    tmp_path: Path,
    *,
    options: HostOptions | None = None,
    warmup: Callable[[Loaded], None] = default_warmup,
    clock: Callable[[], float] = lambda: NOW,
    limits: Limits | None = None,
    wait: bool = True,
    signed_in: bool = True,
    ns_transport: httpx.AsyncBaseTransport | None = None,
    **overrides: Any,
) -> Iterator[tuple[TestClient, EngineHost]]:
    """The app on ``tmp_path`` as data dir; with ``wait``, after its first engine load; with
    ``signed_in``, its client holds the session of an admin account named ``tester``. NS calls
    go to ``ns_transport`` (with ``ns_api_key`` among ``overrides``)."""
    s = settings(tmp_path, **overrides)
    host = EngineHost(s.paths, options or HostOptions(), clock=clock, warmup=warmup)
    app = create_app(
        s,
        engine_host=host,
        limits=limits or Limits.build(GENEROUS),
        clock=clock,
        ns_transport=ns_transport,
    )
    with TestClient(app, base_url=ORIGIN) as client:
        if wait:
            host.wait_idle(120)
        if signed_in:
            _, token = make_account(client, "tester")
            use_session(client, token)
        yield client, host


def account_id(client: TestClient, username: str = "tester") -> str:
    found = services(client).accounts.account_by_username(username)
    assert found is not None
    return found.id
