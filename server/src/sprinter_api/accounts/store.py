"""The account tables in the server's database (decisions D17–D20).

The tables live in ``sprinter.db`` next to the outcome log; ``outcomes.py`` opens, migrates and
backs up the file, and this module reaches the connection through ``OutcomeStore.run`` and
``OutcomeStore.transaction``. Every statement is parameterised.

- ``accounts``: random id, username (lower case, unique), the WebAuthn user handle (32 random
  bytes), role (``user`` or ``admin``), created, ``last_seen_day`` (the UTC day number of the
  latest use: only the day is kept), disabled, when the privacy notice was accepted, the active
  profile, and ``onboarded`` (the first-run walkthrough was seen; ``AccountSettings``).
- ``settings`` (created by ``outcomes.py``; one row per account and key): besides the learning
  setting (``calibration.py``), ``excluded-modes``, the modes the account leaves out of its
  searches as a sorted JSON list (``AccountSettings.excludedModes``, decision D34); no row:
  none.
- ``passkeys``: random id, credential id, account, COSE public key, signature counter, label,
  whether the authenticator called it backed up, created, last used.
- ``sessions``: the SHA-256 of the session token, a random id, account, created, last used,
  ``expires`` (``SESSION_MAX_S`` after creation, ``RECOVERY_SESSION_S`` for a recovery-only
  session), ``reauth_at`` (the latest passkey check in this session) and ``recovery_only``.
- ``recovery_codes``: account, salt, scrypt hash, when used (``tokens.py``).
- ``links``: the SHA-256 of an invite or recovery link token, a random id, kind, the account a
  recovery link is for, who created it, created, expires, when used.
- ``audit``: time, actor id, action, target id. Never usernames (the admin view joins them from
  ``accounts`` while the account exists), journeys or addresses.
- ``profiles``: an account's edited ``MobilityProfile`` per profile id, as JSON. A profile not
  stored is the engine's default (``sprinter_engine.profiles``).
- ``favourites``: an account's favourite journeys (decision D25), one row per account: the
  ordered list of ``Favourite`` as JSON. Station ids are kept as given, also when the timetable
  in service has no such station.
- ``server_settings``: ``sign_up``, the ``SignUpSettings`` the admin set (without it, the
  defaults from the server settings).

**Sessions** end ``SESSION_IDLE_S`` after their last use (recovery-only ones do not extend),
at ``expires``, at sign-out, when the account is disabled or deleted, and when revoked from the
sessions list. A session found ended is deleted. Its ``last_used`` is written at most every
``TOUCH_S`` seconds, the account's ``last_seen_day`` at most once a day.

**Single use.** A recovery code, an invite and a recovery link are spent by an ``UPDATE … WHERE
used_at IS NULL`` that must change exactly one row, so two requests cannot both use one.

**At least one admin.** Revoking the role, disabling or deleting an account (by an admin, by the
account itself or by the inactive cleanup) is refused (``last-admin``) when it would leave no
enabled admin.

**Deletion** removes the account's rows from every table (outcomes, settings, profiles,
favourites, passkeys, sessions, recovery codes, links for it); links it created keep no
creator. Audit entries keep the account's random id, which nothing else names any more.
``secure_delete`` overwrites the freed pages in ``sprinter.db``; a pre-migration copy
(``sprinter.schema<version>.db``) is not changed.
"""

from __future__ import annotations

import hmac
import json
import logging
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass, replace
from functools import partial
from typing import Any, Literal, cast

from pydantic import TypeAdapter, ValidationError

from sprinter_contracts.account import (
    MAX_PASSKEYS,
    MAX_SESSIONS,
    AccountEvent,
    AccountEventsPage,
    AccountExport,
    AccountSettings,
    AccountSettingsUpdate,
    AccountView,
    AdminAccount,
    AuditAction,
    AuditEntry,
    AuditPage,
    ExcludedModes,
    Favourite,
    LinkView,
    PasskeyView,
    ProfilesView,
    Role,
    SessionView,
    SignUpSettings,
    SignUpView,
)
from sprinter_contracts.calibration import CalibrationSettings
from sprinter_contracts.common import Mode, ProfileId
from sprinter_contracts.outcome import StoredOutcome
from sprinter_contracts.search import MobilityProfile
from sprinter_engine.profiles import DEFAULT_PROFILES, PROFILE_ORDER
from sprinter_engine.serialize import to_json

from ..errors import ApiProblem
from ..outcomes import UNCLAIMED, AccountGone, OutcomeStore
from .passkeys import NewPasskey
from .tokens import hash_code, new_id, new_recovery_codes, new_salt, new_token, token_hash

log = logging.getLogger("sprinter.accounts")

DAY_S = 86_400
SESSION_IDLE_S = 30 * DAY_S
SESSION_MAX_S = 180 * DAY_S
RECOVERY_SESSION_S = 15 * 60
STEP_UP_S = 300
TOUCH_S = 60
RECOVERY_LINK_S = DAY_S
CAP_HITS_KEY = "sign_up_cap_hits"
EVENT_ACTIONS: tuple[AuditAction, ...] = (
    "account.claimed",
    "account.created",
    "account.disabled",
    "account.enabled",
    "role.granted",
    "role.revoked",
    "passkey.added",
    "passkey.renamed",
    "passkey.removed",
    "recovery.code-used",
    "recovery.link-used",
    "recovery.codes-replaced",
    "link.recovery-created",
    "session.ended",
    "sessions.ended",
    "link.revoked",
)
"""The audit actions an account sees as its own security events."""
EVENT_ID_SCALE = 10_000
"""An account event's id is its second times this, plus its place within that second."""
DELETE_CHUNK = 1000
"""Outcomes deleted per transaction when an account is deleted."""
SIGN_UP_KEY = "sign_up"
DEFAULT_ACTIVE: ProfileId = ProfileId.RUNNING
_DUMMY_SALT = b"\x00" * 16
_FAVOURITES: TypeAdapter[list[Favourite]] = TypeAdapter(list[Favourite])


def day_of(now: int) -> int:
    return now // DAY_S


def default_profiles() -> dict[ProfileId, MobilityProfile]:
    return {
        ProfileId(pid): MobilityProfile.model_validate(to_json(DEFAULT_PROFILES[pid]))
        for pid in PROFILE_ORDER
    }


@dataclass(frozen=True, slots=True)
class Account:
    id: str
    username: str
    user_handle: bytes
    role: Role
    created: int
    last_seen_day: int
    disabled: bool
    privacy_accepted: int
    active_profile: str

    @property
    def last_seen_at(self) -> int:
        return self.last_seen_day * DAY_S

    def view(self) -> AccountView:
        return AccountView(
            id=self.id,
            username=self.username,
            role=self.role,
            created_at=self.created,
            last_seen_at=self.last_seen_at,
        )


@dataclass(frozen=True, slots=True)
class Session:
    token_hash: str
    id: str
    account: Account
    created: int
    last_used: int
    expires: int
    reauth_at: int | None
    recovery_only: bool

    def step_up_until(self) -> int | None:
        if self.recovery_only or self.reauth_at is None:
            return None
        return self.reauth_at + STEP_UP_S

    def stepped_up(self, now: int) -> bool:
        until = self.step_up_until()
        return until is not None and now < until


@dataclass(frozen=True, slots=True)
class Passkey:
    id: str
    credential_id: bytes
    account_id: str
    public_key: bytes
    sign_count: int
    label: str
    backed_up: bool
    created: int
    last_used: int | None

    def view(self) -> PasskeyView:
        return PasskeyView(
            id=self.id,
            label=self.label,
            created_at=self.created,
            last_used_at=self.last_used,
            synced=self.backed_up,
        )


@dataclass(frozen=True, slots=True)
class NewAccount:
    """What a sign-up or the claim creates, in one transaction."""

    username: str
    user_handle: bytes
    passkey: NewPasskey
    label: str
    privacy_accepted: int
    claim: bool = False
    invite_hash: str | None = None
    profiles: Sequence[MobilityProfile] = ()
    active_profile: ProfileId | None = None


_ACCOUNT = (
    "a.id, a.username, a.user_handle, a.role, a.created, a.last_seen_day, a.disabled, "
    "a.privacy_accepted, a.active_profile"
)
_PASSKEY = (
    "id, credential_id, account_id, public_key, sign_count, label, backed_up, created, last_used"
)
_SESSION_QUERY = (
    "SELECT s.token_hash, s.id, s.created, s.last_used, s.expires, s.reauth_at, "  # noqa: S608
    f"s.recovery_only, {_ACCOUNT} FROM sessions s "
    "JOIN accounts a ON a.id = s.account_id WHERE s.token_hash = ?"
)
"""The session of a token hash, with its account (fixed column lists only)."""
_AUDIT_QUERY = (
    "SELECT e.id, e.at, e.actor_id, a.username, e.action, e.target_id, t.username "
    "FROM audit e LEFT JOIN accounts a ON a.id = e.actor_id "
    "LEFT JOIN accounts t ON t.id = e.target_id WHERE {where} ORDER BY e.id DESC LIMIT ?"
)
_AUDIT_WHERE = {
    "all": "1 = 1",
    "before": "e.id < ?",
    "account": "(e.actor_id = ? OR e.target_id = ?)",
}


def _account(row: Sequence[Any]) -> Account:
    return Account(
        id=str(row[0]),
        username=str(row[1]),
        user_handle=bytes(row[2]),
        role=cast(Role, row[3]),
        created=int(row[4]),
        last_seen_day=int(row[5]),
        disabled=bool(row[6]),
        privacy_accepted=int(row[7]),
        active_profile=str(row[8]),
    )


def _passkey(row: Sequence[Any]) -> Passkey:
    return Passkey(
        id=str(row[0]),
        credential_id=bytes(row[1]),
        account_id=str(row[2]),
        public_key=bytes(row[3]),
        sign_count=int(row[4]),
        label=str(row[5]),
        backed_up=bool(row[6]),
        created=int(row[7]),
        last_used=None if row[8] is None else int(row[8]),
    )


def _audit(
    db: sqlite3.Connection, now: int, actor: str | None, action: AuditAction, target: str | None
) -> None:
    db.execute(
        "INSERT INTO audit (at, actor_id, action, target_id) VALUES (?, ?, ?, ?)",
        (now, actor, action, target),
    )


class _CapHit(Exception):
    def __init__(self, cap: str) -> None:
        super().__init__(cap)
        self.cap = cap


def _require_account(db: sqlite3.Connection, account_id: str) -> None:
    if db.execute("SELECT 1 FROM accounts WHERE id = ?", (account_id,)).fetchone() is None:
        raise AccountGone


def _insert_session(
    db: sqlite3.Connection,
    account_id: str,
    now: int,
    *,
    recovery_only: bool,
    passkey_id: str | None = None,
) -> str:
    """A new session; the account's oldest sessions beyond ``MAX_SESSIONS`` end."""
    _require_account(db, account_id)
    token = new_token()
    digest = token_hash(token)
    expires = now + (RECOVERY_SESSION_S if recovery_only else SESSION_MAX_S)
    db.execute(
        "INSERT INTO sessions (token_hash, id, account_id, created, last_used, expires, "
        "reauth_at, recovery_only, passkey_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            digest,
            new_id(),
            account_id,
            now,
            now,
            expires,
            None if recovery_only else now,
            int(recovery_only),
            passkey_id,
        ),
    )
    db.execute(
        "DELETE FROM sessions WHERE account_id = ? AND token_hash != ? AND token_hash NOT IN "
        "(SELECT token_hash FROM sessions WHERE account_id = ? AND token_hash != ? "
        "ORDER BY last_used DESC, created DESC, rowid DESC LIMIT ?)",
        (account_id, digest, account_id, digest, MAX_SESSIONS - 1),
    )
    db.execute(
        "UPDATE accounts SET last_seen_day = MAX(last_seen_day, ?) WHERE id = ?",
        (day_of(now), account_id),
    )
    return token


def _replace_codes(
    db: sqlite3.Connection, account_id: str, salt: bytes, hashes: list[bytes]
) -> None:
    db.execute("DELETE FROM recovery_codes WHERE account_id = ?", (account_id,))
    db.executemany(
        "INSERT INTO recovery_codes (account_id, salt, code_hash, used_at) VALUES (?, ?, ?, NULL)",
        [(account_id, salt, h) for h in hashes],
    )


def _enabled_admins_besides(db: sqlite3.Connection, account_id: str) -> int:
    return int(
        db.execute(
            "SELECT COUNT(*) FROM accounts WHERE role = 'admin' AND disabled = 0 AND id != ?",
            (account_id,),
        ).fetchone()[0]
    )


def _keep_an_admin(db: sqlite3.Connection, target: Account) -> None:
    if (
        target.role == "admin"
        and not target.disabled
        and _enabled_admins_besides(db, target.id) == 0
    ):
        raise ApiProblem(409, "last-admin", "this is the last admin account")


def _get_account(db: sqlite3.Connection, account_id: str) -> Account | None:
    row = db.execute(f"SELECT {_ACCOUNT} FROM accounts a WHERE a.id = ?", (account_id,)).fetchone()  # noqa: S608 - fixed column list
    return None if row is None else _account(row)


def _delete_rows(db: sqlite3.Connection, account_id: str) -> None:
    """Every row of the account but its outcomes, in every table but the audit log (its stored
    fit goes with the account row)."""
    for statement in (
        "DELETE FROM settings WHERE account_id = ?",
        "DELETE FROM profiles WHERE account_id = ?",
        "DELETE FROM favourites WHERE account_id = ?",
        "DELETE FROM recovery_codes WHERE account_id = ?",
        "DELETE FROM sessions WHERE account_id = ?",
        "DELETE FROM passkeys WHERE account_id = ?",
        "DELETE FROM links WHERE account_id = ?",
        "UPDATE links SET created_by = NULL WHERE created_by = ?",
        "DELETE FROM accounts WHERE id = ?",
    ):
        db.execute(statement, (account_id,))


def _next_owner(db: sqlite3.Connection, *, table: str, after: str) -> tuple[str, bool] | None:
    """The next account id after ``after`` with rows in ``table`` (``outcomes`` or ``settings``,
    an index walk), and whether that account exists."""
    row = db.execute(
        f"SELECT account_id FROM {table} WHERE account_id > ? "  # noqa: S608 - fixed names
        "ORDER BY account_id LIMIT 1",
        (after,),
    ).fetchone()
    if row is None:
        return None
    owner = str(row[0])
    exists = db.execute("SELECT 1 FROM accounts WHERE id = ?", (owner,)).fetchone() is not None
    return owner, exists


EXCLUDED_MODES_KEY = "excluded-modes"
"""The ``settings`` row of the modes an account leaves out of its searches (decision D34)."""
_EXCLUDED_MODES: TypeAdapter[list[Mode]] = TypeAdapter(ExcludedModes)


def _excluded_modes(raw: str | None) -> list[Mode]:
    """The stored modes left out; none when there is no row, or (logged without its content)
    when the row cannot be read, so every mode is searched."""
    if raw is None:
        return []
    try:
        return _EXCLUDED_MODES.validate_json(raw)
    except ValidationError:
        log.warning("an account's excluded modes could not be read: every mode is searched")
        return []


def _delete_settings_of(db: sqlite3.Connection, *, account_id: str) -> None:
    db.execute("DELETE FROM settings WHERE account_id = ?", (account_id,))


_UNUSED = (
    "a.role = 'user' AND a.outcome_count = 0 AND a.onboarded = 0 "
    "AND NOT EXISTS (SELECT 1 FROM favourites f WHERE f.account_id = a.id)"
)
"""A user account (not an admin) without outcomes or favourites that never finished the
first-run walkthrough: what the admin's bulk action may disable or delete."""


def _unused_user(db: sqlite3.Connection, account_id: str) -> bool:
    return (
        db.execute(
            f"SELECT 1 FROM accounts a WHERE a.id = ? AND {_UNUSED}",  # noqa: S608 - fixed text
            (account_id,),
        ).fetchone()
        is not None
    )


class AccountStore:
    def __init__(self, db: OutcomeStore, sign_up_defaults: SignUpSettings) -> None:
        self._db = db
        self._defaults = sign_up_defaults

    # -- server-wide ----------------------------------------------------------------------------

    def has_admin(self) -> bool:
        """True when any admin account exists (enabled or not): the claim is closed."""
        return self._db.run(
            lambda db: (
                db.execute("SELECT 1 FROM accounts WHERE role = 'admin' LIMIT 1").fetchone()
                is not None
            )
        )

    def sign_up_settings(self) -> SignUpSettings:
        raw = self._db.get_server_setting(SIGN_UP_KEY)
        if raw is None:
            return self._defaults
        try:
            return SignUpSettings.model_validate_json(raw)
        except ValidationError:
            log.warning("stored sign-up settings do not match the contract: using the defaults")
            return self._defaults

    def set_sign_up_settings(self, settings: SignUpSettings, actor: str, now: int) -> None:
        def write(db: sqlite3.Connection) -> None:
            db.execute(
                "INSERT INTO server_settings (key, value) VALUES (?, ?) "
                "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                (SIGN_UP_KEY, settings.model_dump_json(by_alias=True)),
            )
            _audit(db, now, actor, "sign-up.settings-changed", None)

        self._db.transaction(write)

    def sign_up_mode(self) -> Literal["open", "invite", "closed", "unavailable"]:
        if not self.has_admin():
            return "unavailable"
        return self.sign_up_settings().mode

    # -- accounts -------------------------------------------------------------------------------

    def account(self, account_id: str) -> Account | None:
        return self._db.run(lambda db: _get_account(db, account_id))

    def account_by_username(self, username: str) -> Account | None:
        def find(db: sqlite3.Connection) -> Account | None:
            row = db.execute(
                f"SELECT {_ACCOUNT} FROM accounts a WHERE a.username = ?",  # noqa: S608 - fixed column list
                (username.lower(),),
            ).fetchone()
            return None if row is None else _account(row)

        return self._db.run(find)

    def username_taken(self, username: str) -> bool:
        return self.account_by_username(username) is not None

    def create_account(
        self, new: NewAccount, now: int, limits: SignUpSettings | None
    ) -> tuple[Account, str, list[str]]:
        """Sign-up (``limits`` set) or claim (``new.claim``): the account, its passkey, recovery
        codes, profiles, a session and an audit entry, in one transaction. Returns the account,
        the session token and the recovery codes."""
        codes = new_recovery_codes()
        salt = new_salt()
        hashes = [hash_code(c, salt) for c in codes]  # outside the lock: scrypt is slow

        def create(db: sqlite3.Connection) -> tuple[Account, str]:
            admin = db.execute("SELECT 1 FROM accounts WHERE role = 'admin' LIMIT 1").fetchone()
            if new.claim:
                if admin is not None:
                    raise ApiProblem(409, "claim-unavailable", "an admin account exists")
            else:
                if admin is None:
                    raise ApiProblem(403, "sign-up-unavailable", "sign-up is not open yet")
                assert limits is not None  # noqa: S101 - sign-up always passes them
                total = int(db.execute("SELECT COUNT(*) FROM accounts").fetchone()[0])
                recent = int(
                    db.execute(
                        "SELECT COUNT(*) FROM accounts WHERE created > ?", (now - DAY_S,)
                    ).fetchone()[0]
                )
                if total >= limits.max_accounts:
                    raise _CapHit("maxAccounts")
                if recent >= limits.per_day:
                    raise _CapHit("perDay")
            if new.invite_hash is not None:
                used = db.execute(
                    "UPDATE links SET used_at = ? WHERE token_hash = ? AND kind = 'invite' "
                    "AND used_at IS NULL AND expires > ?",
                    (now, new.invite_hash, now),
                )
                if used.rowcount != 1:
                    raise ApiProblem(403, "invite-invalid", "the invite is not valid")
            username = new.username.lower()
            if db.execute("SELECT 1 FROM accounts WHERE username = ?", (username,)).fetchone():
                raise ApiProblem(409, "username-taken", "this username is taken")
            if db.execute(
                "SELECT 1 FROM passkeys WHERE credential_id = ?", (new.passkey.credential_id,)
            ).fetchone():
                raise ApiProblem(409, "passkey-failed", "this passkey is already registered")
            account_id = new_id()
            active = new.active_profile or DEFAULT_ACTIVE
            db.execute(
                "INSERT INTO accounts (id, username, user_handle, role, created, last_seen_day, "
                "disabled, privacy_accepted, active_profile) VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)",
                (
                    account_id,
                    username,
                    new.user_handle,
                    "admin" if new.claim else "user",
                    now,
                    day_of(now),
                    new.privacy_accepted,
                    str(active),
                ),
            )
            passkey_id = self._insert_passkey(db, account_id, new.passkey, new.label, now)
            _replace_codes(db, account_id, salt, hashes)
            for profile in new.profiles:
                self._put_profile(db, account_id, profile)
            if new.claim:
                moved = db.execute(
                    "UPDATE outcomes SET account_id = ? WHERE account_id = ?",
                    (account_id, UNCLAIMED),
                ).rowcount
                db.execute(
                    "UPDATE accounts SET outcome_count = ?, log_version = log_version + 1 "
                    "WHERE id = ?",
                    (moved, account_id),
                )
                db.execute(
                    "UPDATE settings SET account_id = ? WHERE account_id = ?",
                    (account_id, UNCLAIMED),
                )
            token = _insert_session(db, account_id, now, recovery_only=False, passkey_id=passkey_id)
            _audit(
                db,
                now,
                account_id,
                "account.claimed" if new.claim else "account.created",
                account_id,
            )
            account = _get_account(db, account_id)
            assert account is not None  # noqa: S101 - inserted above
            return account, token

        try:
            account, token = self._db.transaction(create)
        except _CapHit as hit:
            self._note_cap_hit(hit.cap, now)
            raise ApiProblem(
                429, "sign-up-limit", "no new accounts for now", retry_after_s=3600
            ) from None
        return account, token, codes

    def _note_cap_hit(self, cap: str, now: int) -> None:
        def write(db: sqlite3.Connection) -> None:
            row = db.execute(
                "SELECT value FROM server_settings WHERE key = ?", (CAP_HITS_KEY,)
            ).fetchone()
            hits = {} if row is None else json.loads(str(row[0]))
            hits[cap] = now
            db.execute(
                "INSERT INTO server_settings (key, value) VALUES (?, ?) "
                "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                (CAP_HITS_KEY, json.dumps(hits)),
            )

        self._db.transaction(write)

    def sign_up_view(self, now: int) -> SignUpView:
        """The sign-up settings, the number of accounts, and when a cap last refused a
        sign-up."""
        settings = self.sign_up_settings()

        def read(db: sqlite3.Connection) -> tuple[int, int, dict[str, Any]]:
            total = int(db.execute("SELECT COUNT(*) FROM accounts").fetchone()[0])
            recent = int(
                db.execute(
                    "SELECT COUNT(*) FROM accounts WHERE created > ?", (now - DAY_S,)
                ).fetchone()[0]
            )
            row = db.execute(
                "SELECT value FROM server_settings WHERE key = ?", (CAP_HITS_KEY,)
            ).fetchone()
            hits = {} if row is None else json.loads(str(row[0]))
            return total, recent, hits if isinstance(hits, dict) else {}

        total, recent, hits = self._db.run(read)

        def at(key: str) -> int | None:
            value = hits.get(key)
            return value if isinstance(value, int) and value >= 0 else None

        return SignUpView(
            **settings.model_dump(),
            accounts=total,
            created_last_day=recent,
            per_day_hit_at=at("perDay"),
            max_accounts_hit_at=at("maxAccounts"),
        )

    # -- sessions -------------------------------------------------------------------------------

    def create_session(
        self,
        account_id: str,
        now: int,
        *,
        recovery_only: bool = False,
        passkey_id: str | None = None,
    ) -> str:
        """A new session (and its token) for the account, opened with ``passkey_id`` (removing
        that passkey ends the session)."""
        return self._db.transaction(
            lambda db: _insert_session(
                db, account_id, now, recovery_only=recovery_only, passkey_id=passkey_id
            )
        )

    def session_exists(self, digest: str) -> bool:
        return self._db.run(
            lambda db: (
                db.execute("SELECT 1 FROM sessions WHERE token_hash = ?", (digest,)).fetchone()
                is not None
            )
        )

    def resolve_session(self, token: str, now: int) -> Session | None:
        """The live session of this token (its use recorded), or None."""
        digest = token_hash(token)

        def resolve(db: sqlite3.Connection) -> Session | None:
            row = db.execute(_SESSION_QUERY, (digest,)).fetchone()
            if row is None:
                return None
            account = _account(row[7:])
            session = Session(
                token_hash=str(row[0]),
                id=str(row[1]),
                account=account,
                created=int(row[2]),
                last_used=int(row[3]),
                expires=int(row[4]),
                reauth_at=None if row[5] is None else int(row[5]),
                recovery_only=bool(row[6]),
            )
            idle = not session.recovery_only and now >= session.last_used + SESSION_IDLE_S
            if now >= session.expires or idle or account.disabled:
                db.execute("DELETE FROM sessions WHERE token_hash = ?", (digest,))
                return None
            if now - session.last_used >= TOUCH_S:
                db.execute("UPDATE sessions SET last_used = ? WHERE token_hash = ?", (now, digest))
                session = replace(session, last_used=now)
            if day_of(now) > account.last_seen_day:
                db.execute(
                    "UPDATE accounts SET last_seen_day = ? WHERE id = ?", (day_of(now), account.id)
                )
                session = replace(session, account=replace(account, last_seen_day=day_of(now)))
            return session

        return self._db.run(resolve)

    def end_session(self, digest: str) -> None:
        self._db.run(lambda db: db.execute("DELETE FROM sessions WHERE token_hash = ?", (digest,)))

    def end_session_by_id(self, account_id: str, session_id: str, now: int) -> bool:
        def end(db: sqlite3.Connection) -> bool:
            gone = (
                db.execute(
                    "DELETE FROM sessions WHERE account_id = ? AND id = ?",
                    (account_id, session_id),
                ).rowcount
                > 0
            )
            if gone:
                _audit(db, now, account_id, "session.ended", account_id)
            return gone

        return self._db.transaction(end)

    def end_other_sessions(self, account_id: str, keep: str, now: int) -> int:
        def end(db: sqlite3.Connection) -> int:
            gone = int(
                db.execute(
                    "DELETE FROM sessions WHERE account_id = ? AND token_hash != ?",
                    (account_id, keep),
                ).rowcount
            )
            _audit(db, now, account_id, "sessions.ended", account_id)
            return gone

        return self._db.transaction(end)

    def stepped_up(self, digest: str, now: int) -> None:
        self._db.run(
            lambda db: db.execute(
                "UPDATE sessions SET reauth_at = ? WHERE token_hash = ? AND recovery_only = 0",
                (now, digest),
            )
        )

    def sessions(self, account_id: str, current: str | None) -> list[SessionView]:
        def read(db: sqlite3.Connection) -> list[SessionView]:
            rows = db.execute(
                "SELECT token_hash, id, created, last_used, expires, recovery_only FROM sessions "
                "WHERE account_id = ? ORDER BY last_used DESC, id",
                (account_id,),
            ).fetchall()
            return [
                SessionView(
                    id=str(r[1]),
                    created_at=int(r[2]),
                    last_used_at=int(r[3]),
                    expires_at=int(r[4]),
                    current=current is not None and hmac.compare_digest(str(r[0]), current),
                    recovery_only=bool(r[5]),
                )
                for r in rows
            ]

        return self._db.run(read)

    # -- passkeys -------------------------------------------------------------------------------

    @staticmethod
    def _insert_passkey(
        db: sqlite3.Connection, account_id: str, new: NewPasskey, label: str, now: int
    ) -> str:
        passkey_id = new_id()
        db.execute(
            f"INSERT INTO passkeys ({_PASSKEY}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)",  # noqa: S608 - fixed column list
            (
                passkey_id,
                new.credential_id,
                account_id,
                new.public_key,
                new.sign_count,
                label,
                int(new.backed_up),
                now,
            ),
        )
        return passkey_id

    def passkey_by_credential(self, credential_id: bytes) -> Passkey | None:
        def find(db: sqlite3.Connection) -> Passkey | None:
            row = db.execute(
                f"SELECT {_PASSKEY} FROM passkeys WHERE credential_id = ?",  # noqa: S608 - fixed column list
                (credential_id,),
            ).fetchone()
            return None if row is None else _passkey(row)

        return self._db.run(find)

    def passkeys(self, account_id: str) -> list[Passkey]:
        return self._db.run(
            lambda db: [
                _passkey(r)
                for r in db.execute(
                    f"SELECT {_PASSKEY} FROM passkeys WHERE account_id = ? ORDER BY created, id",  # noqa: S608 - fixed column list
                    (account_id,),
                ).fetchall()
            ]
        )

    def add_passkey(
        self,
        account_id: str,
        new: NewPasskey,
        label: str,
        now: int,
        *,
        recovery_session: str | None = None,
    ) -> tuple[Passkey, str | None]:
        """Register a passkey. From a recovery session (its token hash given), every session of
        the account ends and a new full session starts: its token is returned."""

        def add(db: sqlite3.Connection) -> tuple[Passkey, str | None]:
            _require_account(db, account_id)
            if db.execute(
                "SELECT 1 FROM passkeys WHERE credential_id = ?", (new.credential_id,)
            ).fetchone():
                raise ApiProblem(409, "passkey-failed", "this passkey is already registered")
            count = int(
                db.execute(
                    "SELECT COUNT(*) FROM passkeys WHERE account_id = ?", (account_id,)
                ).fetchone()[0]
            )
            if count >= MAX_PASSKEYS:
                raise ApiProblem(409, "passkey-limit", f"at most {MAX_PASSKEYS} passkeys")
            passkey_id = self._insert_passkey(db, account_id, new, label, now)
            token = None
            if recovery_session is not None:
                db.execute("DELETE FROM sessions WHERE account_id = ?", (account_id,))
                token = _insert_session(
                    db, account_id, now, recovery_only=False, passkey_id=passkey_id
                )
            _audit(db, now, account_id, "passkey.added", account_id)
            row = db.execute(
                f"SELECT {_PASSKEY} FROM passkeys WHERE id = ?",  # noqa: S608 - fixed column list
                (passkey_id,),
            ).fetchone()
            return _passkey(row), token

        return self._db.transaction(add)

    def passkey_used(self, passkey_id: str, sign_count: int, backed_up: bool, now: int) -> None:
        """Record a use; the signature counter only moves forward."""
        self._db.run(
            lambda db: db.execute(
                "UPDATE passkeys SET sign_count = MAX(sign_count, ?), backed_up = ?, "
                "last_used = ? WHERE id = ?",
                (sign_count, int(backed_up), now, passkey_id),
            )
        )

    def rename_passkey(
        self, account_id: str, passkey_id: str, label: str, now: int
    ) -> Passkey | None:
        def rename(db: sqlite3.Connection) -> Passkey | None:
            changed = db.execute(
                "UPDATE passkeys SET label = ? WHERE account_id = ? AND id = ?",
                (label, account_id, passkey_id),
            ).rowcount
            if changed:
                _audit(db, now, account_id, "passkey.renamed", account_id)
            row = db.execute(
                f"SELECT {_PASSKEY} FROM passkeys WHERE account_id = ? AND id = ?",  # noqa: S608
                (account_id, passkey_id),
            ).fetchone()
            return None if row is None else _passkey(row)

        return self._db.transaction(rename)

    def passkey_count(self, account_id: str) -> int:
        return self._db.run(
            lambda db: int(
                db.execute(
                    "SELECT COUNT(*) FROM passkeys WHERE account_id = ?", (account_id,)
                ).fetchone()[0]
            )
        )

    def remove_passkey(self, account_id: str, passkey_id: str, now: int) -> bool:
        """Remove a passkey (not the last one); the sessions it opened end with it."""

        def remove(db: sqlite3.Connection) -> bool:
            found = db.execute(
                "SELECT 1 FROM passkeys WHERE account_id = ? AND id = ?", (account_id, passkey_id)
            ).fetchone()
            if found is None:
                return False
            count = int(
                db.execute(
                    "SELECT COUNT(*) FROM passkeys WHERE account_id = ?", (account_id,)
                ).fetchone()[0]
            )
            if count <= 1:
                raise ApiProblem(409, "last-passkey", "the last passkey cannot be removed")
            db.execute(
                "DELETE FROM passkeys WHERE account_id = ? AND id = ?", (account_id, passkey_id)
            )
            _audit(db, now, account_id, "passkey.removed", account_id)
            return True

        return self._db.transaction(remove)

    # -- recovery -------------------------------------------------------------------------------

    def replace_recovery_codes(self, account_id: str, now: int) -> list[str]:
        codes = new_recovery_codes()
        salt = new_salt()
        hashes = [hash_code(c, salt) for c in codes]

        def write(db: sqlite3.Connection) -> None:
            _require_account(db, account_id)
            _replace_codes(db, account_id, salt, hashes)
            _audit(db, now, account_id, "recovery.codes-replaced", account_id)

        self._db.transaction(write)
        return codes

    def recovery_codes_left(self, account_id: str) -> int:
        return self._db.run(
            lambda db: int(
                db.execute(
                    "SELECT COUNT(*) FROM recovery_codes WHERE account_id = ? AND used_at IS NULL",
                    (account_id,),
                ).fetchone()[0]
            )
        )

    def use_recovery_code(self, username: str, code: str, now: int) -> Account | None:
        """The account when ``code`` is one of its unused recovery codes, else None. The code is
        spent unless the account is disabled. An unknown username costs the same scrypt hash as
        a known one."""

        def read(db: sqlite3.Connection) -> tuple[Account | None, bytes, list[bytes]]:
            row = db.execute(
                f"SELECT {_ACCOUNT} FROM accounts a WHERE a.username = ?",  # noqa: S608 - fixed column list
                (username.lower(),),
            ).fetchone()
            if row is None:
                return None, _DUMMY_SALT, []
            account = _account(row)
            rows = db.execute(
                "SELECT salt, code_hash FROM recovery_codes "
                "WHERE account_id = ? AND used_at IS NULL",
                (account.id,),
            ).fetchall()
            salt = bytes(rows[0][0]) if rows else _DUMMY_SALT
            return account, salt, [bytes(r[1]) for r in rows]

        account, salt, hashes = self._db.run(read)
        typed = hash_code(code, salt, wait=False)  # HashBusy at once when the slots are taken
        match = None
        for stored in hashes:
            if hmac.compare_digest(stored, typed):
                match = stored
        if account is None or match is None:
            return None
        if account.disabled:  # the code matched; it stays unspent
            return account

        def spend(db: sqlite3.Connection) -> bool:
            used = db.execute(
                "UPDATE recovery_codes SET used_at = ? WHERE account_id = ? AND code_hash = ? "
                "AND used_at IS NULL",
                (now, account.id, match),
            )
            if used.rowcount != 1:
                return False
            _audit(db, now, account.id, "recovery.code-used", account.id)
            return True

        return account if self._db.transaction(spend) else None

    # -- links ----------------------------------------------------------------------------------

    def create_link(
        self,
        kind: Literal["invite", "recovery"],
        account_id: str | None,
        actor: str,
        now: int,
        valid_s: int,
    ) -> tuple[str, str, int]:
        """A new link: (id, token, expires). The token is returned once and stored hashed."""
        token = new_token()
        link_id = new_id()
        expires = now + valid_s

        def write(db: sqlite3.Connection) -> None:
            db.execute(
                "INSERT INTO links (token_hash, id, kind, account_id, created_by, created, "
                "expires, used_at) VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
                (token_hash(token), link_id, kind, account_id, actor, now, expires),
            )
            _audit(
                db,
                now,
                actor,
                "link.invite-created" if kind == "invite" else "link.recovery-created",
                account_id,
            )

        self._db.transaction(write)
        return link_id, token, expires

    def invite_valid(self, token: str, now: int) -> bool:
        return self._db.run(
            lambda db: (
                db.execute(
                    "SELECT 1 FROM links WHERE token_hash = ? AND kind = 'invite' "
                    "AND used_at IS NULL AND expires > ?",
                    (token_hash(token), now),
                ).fetchone()
                is not None
            )
        )

    def use_recovery_link(self, token: str, now: int) -> Account | None:
        digest = token_hash(token)

        def spend(db: sqlite3.Connection) -> Account | None:
            row = db.execute(
                "SELECT account_id FROM links WHERE token_hash = ? AND kind = 'recovery' "
                "AND used_at IS NULL AND expires > ?",
                (digest, now),
            ).fetchone()
            if row is None or row[0] is None:
                return None
            target = _get_account(db, str(row[0]))
            if target is None or target.disabled:
                return target  # a disabled account's link stays unspent
            used = db.execute(
                "UPDATE links SET used_at = ? WHERE token_hash = ? AND used_at IS NULL",
                (now, digest),
            )
            if used.rowcount != 1:
                return None
            account = _get_account(db, str(row[0]))
            if account is not None:
                _audit(db, now, account.id, "recovery.link-used", account.id)
            return account

        return self._db.transaction(spend)

    def links(self, now: int) -> list[LinkView]:
        def read(db: sqlite3.Connection) -> list[LinkView]:
            rows = db.execute(
                "SELECT l.id, l.kind, l.account_id, a.username, l.created, l.expires, l.used_at "
                "FROM links l LEFT JOIN accounts a ON a.id = l.account_id WHERE l.expires > ? "
                "ORDER BY l.created DESC, l.id",
                (now,),
            ).fetchall()
            return [
                LinkView(
                    id=str(r[0]),
                    kind=r[1],
                    account_id=None if r[2] is None else str(r[2]),
                    username=None if r[3] is None else str(r[3]),
                    created_at=int(r[4]),
                    expires_at=int(r[5]),
                    used_at=None if r[6] is None else int(r[6]),
                )
                for r in rows
            ]

        return self._db.run(read)

    def revoke_link(self, link_id: str, actor: str, now: int) -> bool:
        def revoke(db: sqlite3.Connection) -> bool:
            row = db.execute("SELECT account_id FROM links WHERE id = ?", (link_id,)).fetchone()
            if row is None:
                return False
            db.execute("DELETE FROM links WHERE id = ?", (link_id,))
            _audit(db, now, actor, "link.revoked", None if row[0] is None else str(row[0]))
            return True

        return self._db.transaction(revoke)

    # -- audit ----------------------------------------------------------------------------------

    def audit(self, now: int, actor: str | None, action: AuditAction, target: str | None) -> None:
        self._db.run(lambda db: _audit(db, now, actor, action, target))

    @staticmethod
    def _entries(
        db: sqlite3.Connection,
        where: Literal["all", "before", "account"],
        args: tuple[Any, ...],
        limit: int,
    ) -> list[AuditEntry]:
        query = _AUDIT_QUERY.format(where=_AUDIT_WHERE[where])  # a fixed condition
        rows = db.execute(query, (*args, limit)).fetchall()
        return [
            AuditEntry(
                id=int(r[0]),
                at=int(r[1]),
                actor_id=r[2],
                actor=r[3],
                action=r[4],
                target_id=r[5],
                target=r[6],
            )
            for r in rows
        ]

    def audit_page(self, before: int | None, limit: int) -> AuditPage:
        def read(db: sqlite3.Connection) -> AuditPage:
            if before is None:
                entries = self._entries(db, "all", (), limit + 1)
            else:
                entries = self._entries(db, "before", (before,), limit + 1)
            more = len(entries) > limit
            entries = entries[:limit]
            return AuditPage(
                entries=entries, next_before=entries[-1].id if more and entries else None
            )

        return self._db.run(read)

    def account_events(self, account_id: str, before: int | None, limit: int) -> AccountEventsPage:
        """The account's own security events (``EVENT_ACTIONS`` about it), newest first; the
        actor as "you", "admin" or "system" (a recovery link is always an admin's doing). An
        event's id is ``at * EVENT_ID_SCALE + k``, ``k`` its place among the account's events of
        that second: unique within the account (below ``EVENT_ID_SCALE`` events a second) and
        free of the server-wide audit sequence. ``before`` is such an id; one that names no event
        pages from the second before its own."""
        marks = ",".join("?" * len(EVENT_ACTIONS))
        mine = f"target_id = ? AND action IN ({marks})"

        def read(db: sqlite3.Connection) -> list[tuple[Any, ...]]:
            older, args = "", cast(tuple[int, ...], ())
            if before is not None:
                at, place = divmod(before, EVENT_ID_SCALE)
                row = db.execute(
                    f"SELECT id FROM audit WHERE {mine} AND at = ? "  # noqa: S608 - fixed text
                    "ORDER BY id LIMIT 1 OFFSET ?",
                    (account_id, *EVENT_ACTIONS, at, place),
                ).fetchone()
                if row is None:  # no such event: start before its second
                    older, args = "AND a.at < ?", (at,)
                else:
                    older = "AND (a.at < ? OR (a.at = ? AND a.id < ?))"
                    args = (at, at, int(row[0]))
            query = (
                "SELECT a.at, a.actor_id, a.action, (SELECT COUNT(*) FROM audit b "  # noqa: S608
                f"WHERE b.target_id = a.target_id AND b.action IN ({marks}) AND b.at = a.at "
                f"AND b.id < a.id) FROM audit a WHERE a.target_id = ? AND a.action IN ({marks}) "
                f"{older} ORDER BY a.at DESC, a.id DESC LIMIT ?"
            )
            return [
                tuple(r)
                for r in db.execute(
                    query, (*EVENT_ACTIONS, account_id, *EVENT_ACTIONS, *args, limit + 1)
                ).fetchall()
            ]

        rows = self._db.run(read)
        more = len(rows) > limit
        rows = rows[:limit]
        events = [
            AccountEvent(
                id=int(r[0]) * EVENT_ID_SCALE + min(int(r[3]), EVENT_ID_SCALE - 1),
                at=int(r[0]),
                action=r[2],
                actor=(
                    "admin"
                    if r[2] == "recovery.link-used"
                    else "system"
                    if r[1] is None
                    else "you"
                    if r[1] == account_id
                    else "admin"
                ),
            )
            for r in rows
        ]
        return AccountEventsPage(
            entries=events, next_before=events[-1].id if more and events else None
        )

    def audit_of(self, account_id: str) -> list[AuditEntry]:
        return self._db.run(
            lambda db: self._entries(db, "account", (account_id, account_id), 100_000)
        )

    # -- profiles -------------------------------------------------------------------------------

    @staticmethod
    def _put_profile(db: sqlite3.Connection, account_id: str, profile: MobilityProfile) -> None:
        db.execute(
            "INSERT INTO profiles (account_id, profile_id, profile) VALUES (?, ?, ?) "
            "ON CONFLICT (account_id, profile_id) DO UPDATE SET profile = excluded.profile",
            (account_id, str(profile.id), profile.model_dump_json(by_alias=True)),
        )

    def profiles(self, account_id: str) -> ProfilesView:
        """The account's four profiles (a profile not stored, or stored in a shape the contract
        no longer accepts, is the default) and the active one."""

        def read(db: sqlite3.Connection) -> tuple[list[tuple[str, str]], str | None]:
            rows = db.execute(
                "SELECT profile_id, profile FROM profiles WHERE account_id = ?", (account_id,)
            ).fetchall()
            active = db.execute(
                "SELECT active_profile FROM accounts WHERE id = ?", (account_id,)
            ).fetchone()
            return [(str(r[0]), str(r[1])) for r in rows], None if active is None else str(
                active[0]
            )

        rows, active = self._db.run(read)
        profiles = default_profiles()
        for pid, raw in rows:
            try:
                profile = MobilityProfile.model_validate_json(raw)
            except ValidationError:
                log.warning("a stored profile does not match the contract: using the default")
                continue
            if profile.id.value == pid:
                profiles[profile.id] = profile
        try:
            current = ProfileId(active) if active is not None else DEFAULT_ACTIVE
        except ValueError:
            current = DEFAULT_ACTIVE
        return ProfilesView(
            profiles=[profiles[ProfileId(p)] for p in PROFILE_ORDER], active=current
        )

    def profile(self, account_id: str, profile_id: ProfileId) -> MobilityProfile:
        view = self.profiles(account_id)
        return next(p for p in view.profiles if p.id == profile_id)

    def put_profiles(self, account_id: str, profiles: Sequence[MobilityProfile]) -> ProfilesView:
        def write(db: sqlite3.Connection) -> None:
            _require_account(db, account_id)
            for profile in profiles:
                self._put_profile(db, account_id, profile)

        self._db.transaction(write)
        return self.profiles(account_id)

    def set_active_profile(self, account_id: str, profile_id: ProfileId) -> ProfilesView:
        self._db.run(
            lambda db: db.execute(
                "UPDATE accounts SET active_profile = ? WHERE id = ?", (str(profile_id), account_id)
            )
        )
        return self.profiles(account_id)

    # -- favourites and settings ---------------------------------------------------------------

    def favourites(self, account_id: str) -> list[Favourite]:
        """The account's favourites in their order (none stored, or stored in a shape the
        contract no longer accepts: an empty list)."""
        row = self._db.run(
            lambda db: db.execute(
                "SELECT items FROM favourites WHERE account_id = ?", (account_id,)
            ).fetchone()
        )
        if row is None:
            return []
        try:
            return _FAVOURITES.validate_json(str(row[0]))
        except ValidationError:
            log.warning("stored favourites do not match the contract: none shown")
            return []

    def put_favourites(self, account_id: str, items: Sequence[Favourite]) -> None:
        """Replaces the account's favourites; none deletes the row (``AccountGone`` when the
        account does not exist)."""
        encoded = _FAVOURITES.dump_json(list(items), by_alias=True).decode()

        def write(db: sqlite3.Connection) -> None:
            _require_account(db, account_id)
            if not items:
                db.execute("DELETE FROM favourites WHERE account_id = ?", (account_id,))
                return
            db.execute(
                "INSERT INTO favourites (account_id, items) VALUES (?, ?) "
                "ON CONFLICT (account_id) DO UPDATE SET items = excluded.items",
                (account_id, encoded),
            )

        self._db.transaction(write)

    def settings(self, account_id: str) -> AccountSettings:
        def read(db: sqlite3.Connection) -> tuple[bool, str | None] | None:
            row = db.execute(
                "SELECT onboarded FROM accounts WHERE id = ?", (account_id,)
            ).fetchone()
            if row is None:
                return None
            modes = db.execute(
                "SELECT value FROM settings WHERE account_id = ? AND key = ?",
                (account_id, EXCLUDED_MODES_KEY),
            ).fetchone()
            return bool(row[0]), None if modes is None else str(modes[0])

        found = self._db.run(read)
        if found is None:
            raise AccountGone
        onboarded, modes = found
        return AccountSettings(onboarded=onboarded, excluded_modes=_excluded_modes(modes))

    def put_settings(self, account_id: str, update: AccountSettingsUpdate) -> AccountSettings:
        """Stores the settings the update names (the others keep their values) and answers
        them all."""

        def write(db: sqlite3.Connection) -> None:
            _require_account(db, account_id)
            if update.onboarded is not None:
                db.execute(
                    "UPDATE accounts SET onboarded = ? WHERE id = ?",
                    (1 if update.onboarded else 0, account_id),
                )
            if update.excluded_modes is None:
                return
            if update.excluded_modes:
                db.execute(
                    "INSERT INTO settings (account_id, key, value) VALUES (?, ?, ?) "
                    "ON CONFLICT (account_id, key) DO UPDATE SET value = excluded.value",
                    (
                        account_id,
                        EXCLUDED_MODES_KEY,
                        json.dumps(sorted(str(m) for m in update.excluded_modes)),
                    ),
                )
            else:
                db.execute(
                    "DELETE FROM settings WHERE account_id = ? AND key = ?",
                    (account_id, EXCLUDED_MODES_KEY),
                )

        self._db.transaction(write)
        return self.settings(account_id)

    # -- admin ----------------------------------------------------------------------------------

    def admin_accounts(self) -> list[AdminAccount]:
        def read(db: sqlite3.Connection) -> list[AdminAccount]:
            rows = db.execute(
                f"SELECT {_ACCOUNT}, a.outcome_count, "  # noqa: S608 - fixed column list
                "(SELECT COUNT(*) FROM passkeys p WHERE p.account_id = a.id), "
                "(SELECT COUNT(*) FROM sessions s WHERE s.account_id = a.id) "
                "FROM accounts a ORDER BY a.created DESC, a.id"
            ).fetchall()
            return [self._admin_view(_account(r), r[9], r[10], r[11]) for r in rows]

        return self._db.run(read)

    @staticmethod
    def _admin_view(account: Account, outcomes: Any, passkeys: Any, sessions: Any) -> AdminAccount:
        return AdminAccount(
            id=account.id,
            username=account.username,
            role=account.role,
            created_at=account.created,
            last_seen_at=account.last_seen_at,
            disabled=account.disabled,
            outcomes=int(outcomes),
            passkeys=int(passkeys),
            sessions=int(sessions),
        )

    def admin_account(self, account_id: str) -> AdminAccount | None:
        return next((a for a in self.admin_accounts() if a.id == account_id), None)

    def set_disabled(
        self, actor: str, target_id: str, disabled: bool, now: int, *, unused_only: bool = False
    ) -> bool:
        """Disable (ending every session) or enable an account; False when there is none, or
        with ``unused_only`` when it is not an unused user account (``_UNUSED``; checked in the same
        transaction)."""

        def write(db: sqlite3.Connection) -> bool:
            target = _get_account(db, target_id)
            if target is None or (unused_only and not _unused_user(db, target_id)):
                return False
            if disabled == target.disabled:
                return True
            if disabled:
                if target.id == actor:
                    raise ApiProblem(409, "forbidden", "you cannot disable your own account")
                _keep_an_admin(db, target)
                db.execute("DELETE FROM sessions WHERE account_id = ?", (target_id,))
            db.execute("UPDATE accounts SET disabled = ? WHERE id = ?", (int(disabled), target_id))
            _audit(db, now, actor, "account.disabled" if disabled else "account.enabled", target_id)
            return True

        return self._db.transaction(write)

    def set_role(self, actor: str, target_id: str, role: Role, now: int) -> bool:
        def write(db: sqlite3.Connection) -> bool:
            target = _get_account(db, target_id)
            if target is None:
                return False
            if role == target.role:
                return True
            if role == "user":
                _keep_an_admin(db, target)
            db.execute("UPDATE accounts SET role = ? WHERE id = ?", (role, target_id))
            _audit(db, now, actor, "role.granted" if role == "admin" else "role.revoked", target_id)
            return True

        return self._db.transaction(write)

    def delete_account(
        self,
        actor: str | None,
        target_id: str,
        now: int,
        action: AuditAction = "account.deleted",
        *,
        unused_only: bool = False,
    ) -> bool:
        """Hard delete of the account and every row it owns; False when there is none, or with
        ``unused_only`` when it is not an unused user account (``_UNUSED``). The checks (the last
        enabled admin stays: 409 ``last-admin``), the account row with every row but its
        outcomes, and the audit entry go in one transaction, so a refused deletion changes
        nothing and nothing can be written for the account afterwards. Its outcomes then go
        ``DELETE_CHUNK`` at a time (the store's lock is released between chunks), and freed
        pages are given back to the file system (``PRAGMA incremental_vacuum``)."""

        def delete(db: sqlite3.Connection) -> bool:
            target = _get_account(db, target_id)
            if target is None or (unused_only and not _unused_user(db, target_id)):
                return False
            _keep_an_admin(db, target)
            _delete_rows(db, target_id)
            _audit(db, now, actor, action, target_id)
            return True

        if not self._db.transaction(delete):
            return False
        self._delete_outcomes(target_id)
        # The pragma frees pages as its rows are read: read them all.
        self._db.run(lambda db: db.execute("PRAGMA incremental_vacuum").fetchall())
        return True

    def _delete_outcomes(self, account_id: str) -> None:
        """The outcomes of an account that no longer exists, ``DELETE_CHUNK`` per transaction."""

        def chunk(db: sqlite3.Connection) -> int:
            return int(
                db.execute(
                    "DELETE FROM outcomes WHERE rowid IN (SELECT rowid FROM outcomes "
                    "WHERE account_id = ? LIMIT ?)",
                    (account_id, DELETE_CHUNK),
                ).rowcount
            )

        while self._db.transaction(chunk) >= DELETE_CHUNK:
            pass

    def bulk(
        self,
        actor: str,
        action: Literal["disable", "delete"],
        created_from: int,
        created_to: int,
        now: int,
    ) -> list[str]:
        """Disable or delete the unused user accounts (``_UNUSED``: no outcomes, no favourites,
        the walkthrough not finished) created in ``[created_from, created_to)``; never an admin.
        Each account is checked again in the transaction that disables or deletes it, so one
        that logged its first outcome, saved a favourite or became an admin meanwhile is
        skipped. Each is audited; the ids are returned."""

        def pick(db: sqlite3.Connection) -> list[str]:
            return [
                str(r[0])
                for r in db.execute(
                    f"SELECT a.id FROM accounts a WHERE {_UNUSED} "  # noqa: S608 - fixed text
                    "AND a.created >= ? AND a.created < ? AND a.id != ? ORDER BY a.created, a.id",
                    (created_from, created_to, actor),
                ).fetchall()
            ]

        done = []
        for account_id in self._db.run(pick):
            if action == "delete":
                if self.delete_account(actor, account_id, now, unused_only=True):
                    done.append(account_id)
            elif self.set_disabled(actor, account_id, True, now, unused_only=True):
                done.append(account_id)
        return done

    # -- cleanup --------------------------------------------------------------------------------

    def delete_inactive(self, now: int, inactive_days: int) -> list[str]:
        """Delete accounts unused for more than ``inactive_days`` (never the last enabled
        admin); the ids deleted."""
        cutoff = day_of(now) - inactive_days

        def candidates(db: sqlite3.Connection) -> list[str]:
            return [
                str(r[0])
                for r in db.execute(
                    "SELECT id FROM accounts WHERE last_seen_day < ? ORDER BY last_seen_day, id",
                    (cutoff,),
                ).fetchall()
            ]

        deleted = []
        for account_id in self._db.run(candidates):
            try:
                if self.delete_account(None, account_id, now, "account.deleted-inactive"):
                    deleted.append(account_id)
            except ApiProblem:  # the last admin stays
                continue
        return deleted

    def purge(self, now: int, audit_days: int) -> None:
        """Ended sessions, expired links, audit entries older than ``audit_days``, and outcomes
        and settings of accounts that no longer exist (a deletion removes its own; this catches
        what an interrupted one left). The orphans are found account by account along the
        indexes and deleted ``DELETE_CHUNK`` at a time, the store's lock released between
        steps."""

        def expired(db: sqlite3.Connection) -> None:
            db.execute(
                "DELETE FROM sessions WHERE expires <= ? OR (recovery_only = 0 AND last_used <= ?)",
                (now, now - SESSION_IDLE_S),
            )
            db.execute("DELETE FROM links WHERE expires <= ?", (now,))
            db.execute("DELETE FROM audit WHERE at < ?", (now - audit_days * DAY_S,))

        self._db.transaction(expired)
        for table in ("outcomes", "settings"):
            after = UNCLAIMED  # rows of no account yet are kept for the claim
            while True:
                found = self._db.run(partial(_next_owner, table=table, after=after))
                if found is None:
                    break
                after, exists = found
                if exists:
                    continue
                if table == "outcomes":
                    self._delete_outcomes(after)
                else:
                    self._db.transaction(partial(_delete_settings_of, account_id=after))

    # -- export ---------------------------------------------------------------------------------

    def export(
        self,
        session: Session,
        outcomes: list[StoredOutcome],
        calibration: CalibrationSettings,
        now: int,
    ) -> AccountExport:
        """Everything about the account; its audit entries name no other account by username
        (an admin who acted on it appears by random id only)."""
        account = self.account(session.account.id) or session.account
        return AccountExport(
            exported_at=now,
            account=account.view(),
            privacy_accepted_at=account.privacy_accepted,
            disabled=account.disabled,
            passkeys=[p.view() for p in self.passkeys(account.id)],
            sessions=self.sessions(account.id, session.token_hash),
            recovery_codes_left=self.recovery_codes_left(account.id),
            profiles=self.profiles(account.id),
            favourites=self.favourites(account.id),
            settings=self.settings(account.id),
            calibration_settings=calibration,
            outcomes=outcomes,
            audit=[
                entry.model_copy(
                    update={
                        "actor": entry.actor if entry.actor_id == account.id else None,
                        "target": entry.target if entry.target_id == account.id else None,
                    }
                )
                for entry in self.audit_of(account.id)
            ],
        )

    def row_counts(self, account_id: str) -> dict[str, int]:
        """Rows that name the account, per table (tests and tools)."""

        def count(db: sqlite3.Connection) -> dict[str, int]:
            queries = {
                "accounts": "SELECT COUNT(*) FROM accounts WHERE id = ?",
                "passkeys": "SELECT COUNT(*) FROM passkeys WHERE account_id = ?",
                "sessions": "SELECT COUNT(*) FROM sessions WHERE account_id = ?",
                "recovery_codes": "SELECT COUNT(*) FROM recovery_codes WHERE account_id = ?",
                "links": "SELECT COUNT(*) FROM links WHERE account_id = ? OR created_by = ?",
                "profiles": "SELECT COUNT(*) FROM profiles WHERE account_id = ?",
                "favourites": "SELECT COUNT(*) FROM favourites WHERE account_id = ?",
                "outcomes": "SELECT COUNT(*) FROM outcomes WHERE account_id = ?",
                "settings": "SELECT COUNT(*) FROM settings WHERE account_id = ?",
                "fits": "SELECT COUNT(*) FROM fits WHERE account_id = ?",
            }
            out = {}
            for table, sql in queries.items():
                args = (account_id,) * sql.count("?")
                out[table] = int(db.execute(sql, args).fetchone()[0])
            return out

        return self._db.run(count)
