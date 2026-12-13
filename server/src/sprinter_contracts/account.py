"""Account contracts: sign-up, sign-in, recovery, the claim, self-service, profiles and admin
(decisions D17–D20). The JSON keys are camelCase, as in the search contracts.

- **Auth state** (``GET /api/auth/state``): ``AuthState``, with or without a session.
- **Passkey ceremonies**: an ``…/options`` route answers ``PasskeyOptions``, whose ``publicKey`` is
  the WebAuthn ``PublicKeyCredentialCreationOptionsJSON`` or ``…RequestOptionsJSON`` for
  ``PublicKeyCredential.parseCreationOptionsFromJSON`` / ``parseRequestOptionsFromJSON``; the
  matching ``…/finish`` route takes the credential's ``toJSON()`` form in ``credential``.
- **Sign-up and claim**: ``SignUpStart`` / ``ClaimStart``, then ``PasskeyFinish`` /
  ``ClaimFinish``; both answer ``SignUpResult`` with the 8 recovery codes, shown once.
- **Recovery**: ``RecoverWithCode`` or ``RecoverWithLink`` give a recovery-only session.
- **Self-service**: ``PasskeyView``, ``SessionView``, ``RecoveryCodes``, ``AccountExport``,
  ``DeleteAccount``.
- **Profiles**: ``ProfilesView``, ``ProfilesUpdate``, ``ActiveProfile``.
- **Admin**: ``AdminAccount``, ``SignUpSettings``, ``LinkCreated``, ``LinkView``, ``AuditPage``.

Usernames are 3–24 characters ``a–z 0–9 _ -``. A request may send capitals; the server stores
and answers the lower-case form, so two names that differ only in case are the same name. The
names in ``RESERVED_USERNAMES``, and names starting with one of ``RESERVED_PREFIXES``, are
refused (422 ``username-invalid``, "not available"); the generated ``limits.ts`` carries both
lists, so the app can say so before sending.
Invite and recovery link tokens are 43 URL-safe characters; the app keeps them in the URL
fragment (``#…``), which browsers never send to a server.
"""

from __future__ import annotations

from typing import Annotated, Final, Literal

from pydantic import Field, JsonValue, StrictBool, StringConstraints, field_validator

from .calibration import CalibrationSettings
from .common import Epoch, ProfileId
from .outcome import StoredOutcome
from .search import ApiContract, MobilityProfile

USERNAME_INPUT: Final = r"^[A-Za-z0-9_-]{3,24}$"
USERNAME: Final = r"^[a-z0-9_-]{3,24}$"
PUBLIC_ID: Final = r"^[A-Za-z0-9_-]{16,64}$"
LINK_TOKEN: Final = r"^[A-Za-z0-9_-]{32,64}$"  # noqa: S105 - a pattern, not a secret
RECOVERY_CODES: Final = 8
INVITE_MAX_HOURS: Final = 30 * 24
MAX_PASSKEYS: Final = 10
MAX_SESSIONS: Final = 20
RESERVED_USERNAMES: Final = (
    "abuse", "account", "accounts", "admin", "administrator", "anonymous", "api", "auth",
    "contact", "deleted", "guest", "help", "hostmaster", "info", "me", "moderator", "none",
    "ns", "null", "official", "operator", "owner", "postmaster", "privacy", "prorail",
    "ret", "root", "security", "server", "settings", "sprinter", "staff", "support",
    "system", "undefined", "unknown", "webmaster",
)  # fmt: skip
RESERVED_PREFIXES: Final = ("admin", "sprinter", "support", "official")

UsernameInput = Annotated[str, StringConstraints(pattern=USERNAME_INPUT)]
Username = Annotated[str, StringConstraints(pattern=USERNAME)]
PublicId = Annotated[str, StringConstraints(pattern=PUBLIC_ID)]
"""A random id of an account, passkey, session or link (never a secret)."""
LinkToken = Annotated[str, StringConstraints(pattern=LINK_TOKEN)]
RecoveryCodeInput = Annotated[
    str, StringConstraints(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9 -]+$")
]
"""A recovery code as typed: capitals, spaces and hyphens are ignored."""
Label = Annotated[
    str, StringConstraints(min_length=1, max_length=60, pattern=r"^[^\x00-\x1f\x7f]+$")
]
Role = Literal["user", "admin"]
SignUpMode = Literal["open", "invite", "closed"]
WebAuthnJson = dict[str, JsonValue]
"""A WebAuthn JSON object (options or a credential), checked by the server's WebAuthn library."""

AuditAction = Literal[
    "account.claimed",
    "account.created",
    "account.deleted",
    "account.deleted-inactive",
    "account.disabled",
    "account.enabled",
    "role.granted",
    "role.revoked",
    "passkey.added",
    "passkey.removed",
    "passkey.renamed",
    "session.ended",
    "sessions.ended",
    "recovery.code-used",
    "recovery.link-used",
    "recovery.codes-replaced",
    "link.recovery-created",
    "link.invite-created",
    "link.revoked",
    "sign-up.settings-changed",
    "admin.accounts-listed",
    "admin.links-listed",
    "admin.audit-read",
    "admin.sign-up-read",
]


# ---------------------------------------------------------------------------------------------
# Auth state, sign-up, sign-in, recovery, claim
# ---------------------------------------------------------------------------------------------


class AccountView(ApiContract):
    id: PublicId
    username: Username
    role: Role
    created_at: Epoch
    last_seen_at: Epoch = Field(
        description="Start (UTC) of the last day the account was used; only the day is kept."
    )


class AuthState(ApiContract):
    """``GET /api/auth/state``; also the answer of sign-in, recovery and step-up."""

    account: AccountView | None = Field(description="The signed-in account; null: signed out.")
    recovery_only: bool = Field(
        description="True in a recovery session: the only thing it can do is register a passkey."
    )
    step_up_until: Epoch | None = Field(
        description="Admin routes and the sensitive account routes are open until this time; "
        "null: they need a passkey check (step-up) first."
    )
    sign_up: Literal["open", "invite", "closed", "unavailable"] = Field(
        description="The sign-up mode; unavailable until the first admin account exists."
    )
    claimable: bool = Field(
        description="True while no admin exists and the server has a device-token hash: the "
        "first admin account can be claimed."
    )
    inactive_days: int = Field(
        description="An account not used for this many days is deleted (privacy notice)."
    )
    audit_days: int = Field(description="Audit entries are kept this many days (privacy notice).")
    session_idle_days: int
    session_max_days: int


class SignUpStart(ApiContract):
    """``POST /api/auth/signup/options``."""

    username: UsernameInput
    accept_privacy: Literal[True] = Field(description="The privacy notice was accepted.")
    invite: LinkToken | None = Field(
        default=None, description="The invite link's token; needed in the invite sign-up mode."
    )


class ClaimStart(ApiContract):
    """``POST /api/auth/claim/options`` (with the device token as a bearer token)."""

    username: UsernameInput
    accept_privacy: Literal[True]


class PasskeyOptions(ApiContract):
    """The options for ``navigator.credentials.create()`` or ``.get()``. They expire after
    five minutes and can be finished once."""

    public_key: WebAuthnJson


class PasskeyFinish(ApiContract):
    """Finishes a passkey ceremony: sign-up, sign-in, step-up or adding a passkey."""

    credential: WebAuthnJson = Field(description="The PublicKeyCredential's toJSON() form.")
    label: Label | None = Field(
        default=None, description="A name for a new passkey ('iPhone'); ignored at sign-in."
    )


class ClaimFinish(ApiContract):
    """``POST /api/auth/claim/finish``: the admin's passkey, and the phone's edited profiles."""

    credential: WebAuthnJson
    label: Label | None = None
    profiles: Annotated[list[MobilityProfile], Field(max_length=4)] = Field(
        default_factory=list,
        description="Profiles edited on the phone; profiles not sent start from the defaults.",
    )
    active_profile: ProfileId | None = None

    @field_validator("profiles")
    @classmethod
    def _unique(cls, value: list[MobilityProfile]) -> list[MobilityProfile]:
        if len({p.id for p in value}) != len(value):
            raise ValueError("one profile per id")
        return value


class SignUpResult(ApiContract):
    """The new account's state and its recovery codes, shown once."""

    state: AuthState
    recovery_codes: list[str]


class RecoverWithCode(ApiContract):
    """``POST /api/auth/recover``."""

    username: UsernameInput
    code: RecoveryCodeInput


class RecoverWithLink(ApiContract):
    """``POST /api/auth/recover/link``."""

    token: LinkToken


# ---------------------------------------------------------------------------------------------
# Self-service
# ---------------------------------------------------------------------------------------------


class PasskeyView(ApiContract):
    id: PublicId
    label: Label
    created_at: Epoch
    last_used_at: Epoch | None
    synced: bool = Field(description="The authenticator said the passkey is backed up (synced).")


class PasskeyRename(ApiContract):
    label: Label


class SessionView(ApiContract):
    id: PublicId
    created_at: Epoch
    last_used_at: Epoch
    expires_at: Epoch = Field(description="The latest end; 30 days without use end it sooner.")
    current: bool = Field(description="The session this request came with.")
    recovery_only: bool


class RecoveryCodes(ApiContract):
    """``POST /api/account/recovery-codes``: new codes; every older code stops working."""

    codes: list[str]


class DeleteAccount(ApiContract):
    """``POST /api/account/delete``: the account's username, typed again as confirmation."""

    confirm_username: UsernameInput


# ---------------------------------------------------------------------------------------------
# Profiles
# ---------------------------------------------------------------------------------------------


class ProfilesView(ApiContract):
    """``GET``/``PUT /api/profiles``: the account's four profiles in the app's order, and the
    one new searches start with."""

    profiles: list[MobilityProfile]
    active: ProfileId


class ProfilesUpdate(ApiContract):
    """``PUT /api/profiles``: all four profiles, one per id."""

    profiles: Annotated[list[MobilityProfile], Field(min_length=4, max_length=4)]

    @field_validator("profiles")
    @classmethod
    def _one_each(cls, value: list[MobilityProfile]) -> list[MobilityProfile]:
        if {p.id for p in value} != set(ProfileId):
            raise ValueError("one profile per id")
        return value


class ActiveProfile(ApiContract):
    """``PUT /api/profiles/active``."""

    active: ProfileId


# ---------------------------------------------------------------------------------------------
# Admin
# ---------------------------------------------------------------------------------------------


class AdminAccount(ApiContract):
    """Account metadata for the admin screen: never journeys or outcomes."""

    id: PublicId
    username: Username
    role: Role
    created_at: Epoch
    last_seen_at: Epoch
    disabled: bool
    outcomes: int = Field(description="Number of logged outcomes (their contents stay private).")
    passkeys: int
    sessions: int


class AdminAccountList(ApiContract):
    accounts: list[AdminAccount] = Field(description="Newest account first.")


class RoleUpdate(ApiContract):
    role: Role


class DisabledUpdate(ApiContract):
    disabled: StrictBool


class InviteCreate(ApiContract):
    valid_hours: Annotated[int, Field(strict=True, ge=1, le=INVITE_MAX_HOURS)] = 7 * 24


class LinkCreated(ApiContract):
    """An invite or recovery link's token, shown once (the server keeps only its SHA-256)."""

    id: PublicId
    kind: Literal["invite", "recovery"]
    token: LinkToken
    expires_at: Epoch


class LinkView(ApiContract):
    id: PublicId
    kind: Literal["invite", "recovery"]
    account_id: PublicId | None = Field(description="The account a recovery link is for.")
    username: Username | None
    created_at: Epoch
    expires_at: Epoch
    used_at: Epoch | None


class LinkList(ApiContract):
    links: list[LinkView] = Field(description="Links not yet expired, newest first.")


class SignUpSettings(ApiContract):
    """``GET``/``PUT /api/admin/sign-up``."""

    mode: SignUpMode
    per_address_per_hour: Annotated[int, Field(strict=True, ge=1, le=1000)] = Field(
        description="Sign-ups from one client address within an hour."
    )
    per_day: Annotated[int, Field(strict=True, ge=1, le=10_000)] = Field(
        description="Sign-ups within 24 hours, all addresses together."
    )
    max_accounts: Annotated[int, Field(strict=True, ge=1, le=100_000)]


class SignUpView(ApiContract):
    """``GET``/``PUT /api/admin/sign-up``: the settings, and how close sign-up is to its caps."""

    mode: SignUpMode
    per_address_per_hour: int
    per_day: int
    max_accounts: int
    accounts: int = Field(description="Accounts now.")
    created_last_day: int = Field(description="Accounts created within the last 24 hours.")
    per_day_hit_at: Epoch | None = Field(
        description="When a sign-up was last refused for the daily cap (null: never)."
    )
    max_accounts_hit_at: Epoch | None = Field(
        description="When a sign-up was last refused for the account cap (null: never)."
    )


class BulkAction(ApiContract):
    """``POST /api/admin/accounts/bulk``: disable or delete the user accounts created in
    ``[createdFrom, createdTo)`` that have no outcomes (admins are never touched)."""

    action: Literal["disable", "delete"]
    created_from: Epoch
    created_to: Epoch


class BulkResult(ApiContract):
    accounts: int = Field(description="Accounts disabled or deleted.")


class AuditEntry(ApiContract):
    id: int
    at: Epoch
    actor_id: str | None = Field(description="null: the server itself (the inactive cleanup).")
    actor: Username | None = Field(description="null: no actor, or the account is deleted.")
    action: AuditAction
    target_id: str | None
    target: Username | None


class AuditPage(ApiContract):
    entries: list[AuditEntry] = Field(description="Newest first.")
    next_before: int | None = Field(description="Pass as ?before= for older entries.")


EventActor = Literal["you", "admin", "system"]


class AccountEvent(ApiContract):
    """A security event of the account, as its owner sees it: who acted is "you", "admin" (an
    admin) or "system" (the server itself), never another account."""

    id: int = Field(
        description="Opaque, unique within the account, larger for later events (a cursor for "
        "?before=); it says nothing about other accounts' events."
    )
    at: Epoch
    action: AuditAction
    actor: EventActor


class AccountEventsPage(ApiContract):
    """``GET /api/account/events``."""

    entries: list[AccountEvent] = Field(description="Newest first.")
    next_before: int | None = Field(description="Pass as ?before= for older events.")


class AccountExport(ApiContract):
    """``GET /api/account/export``: everything the server holds about the account."""

    format_version: Literal[1] = 1
    exported_at: Epoch
    account: AccountView
    privacy_accepted_at: Epoch
    disabled: bool
    passkeys: list[PasskeyView]
    sessions: list[SessionView]
    recovery_codes_left: int
    profiles: ProfilesView
    calibration_settings: CalibrationSettings
    outcomes: list[StoredOutcome]
    audit: list[AuditEntry] = Field(description="Audit entries whose actor or target it is.")
