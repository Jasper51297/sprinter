"""Routes of sign-up, sign-in, recovery, the claim, step-up, the account itself and its profiles.

Auth (``/api/auth``; the guard lets the first seven through without a session):

- ``GET  /state``: ``AuthState``.
- ``POST /signup/options`` (``SignUpStart``) and ``/signup/finish`` (``PasskeyFinish``):
  ``SignUpResult`` and the session cookie. Refused while no admin exists (403
  ``sign-up-unavailable``), in the ``closed`` mode (403 ``sign-up-closed``), in the ``invite``
  mode without a valid invite (403 ``invite-invalid``), beyond the caps (429 ``sign-up-limit``),
  for a username on the reserved list (422 ``username-invalid``) or taken (409
  ``username-taken``). The invite is spent when the account is created.
- ``POST /signin/options`` and ``/signin/finish`` (``PasskeyFinish``): ``AuthState`` and a new
  session cookie (an older session of this browser ends). A credential that is unknown or does
  not verify is 401 ``passkey-failed`` and counts as a failure of the client; a disabled
  account is 403 ``account-disabled``.
- ``POST /recover`` (``RecoverWithCode``) and ``/recover/link`` (``RecoverWithLink``): a
  recovery-only session (15 minutes) and ``AuthState``. A wrong code, an unknown username or a
  spent, expired or unknown link is 401 ``recovery-failed`` and counts as a failure of the
  client (and, for codes, of the username).
- ``POST /claim/options`` (``ClaimStart``) and ``/claim/finish`` (``ClaimFinish``), with the
  device token, while no admin exists (the guard checks both): the admin account, which takes
  the outcome log and the learning setting from before accounts, and the phone's profiles.
- ``POST /signout``: ends the session, clears the cookie (204).
- ``POST /step-up/options`` and ``/step-up/finish``: a passkey check in this session; admin
  routes and the sensitive account routes accept the session for ``STEP_UP_S`` afterwards.

Account (``/api/account``; a session):

- ``POST /passkeys/options`` and ``/passkeys/finish``: a new passkey (``PasskeyView``). A full
  session needs a step-up first; a recovery session may (it is the one thing it may do), and
  then every session of the account ends and the answer carries a new full session.
- ``GET /passkeys``; ``PATCH /passkeys/{id}`` (``PasskeyRename``); ``DELETE /passkeys/{id}``
  (step-up; 409 ``last-passkey`` for the last one).
- ``GET /sessions``; ``DELETE /sessions/{id}``; ``POST /sessions/sign-out-others``.
- ``POST /recovery-codes`` (step-up): 8 new codes, the older ones stop working.
- ``GET /export``: ``AccountExport``.
- ``POST /delete`` (step-up, ``DeleteAccount`` naming the username): hard delete (204); 409
  ``last-admin`` for the last enabled admin.

Profiles (``/api/profiles``; a full session): ``GET``, ``PUT`` (``ProfilesUpdate``) and ``PUT
/active`` (``ActiveProfile``), each answering ``ProfilesView``.

Every route answers in the threadpool. Passkey and recovery failures are logged by class
only; usernames, codes, tokens and credentials are never logged.
"""

from __future__ import annotations

import logging
import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi import Path as PathParam
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from sprinter_contracts.account import (
    PUBLIC_ID,
    ActiveProfile,
    AuthState,
    ClaimFinish,
    ClaimStart,
    DeleteAccount,
    PasskeyFinish,
    PasskeyOptions,
    PasskeyRename,
    ProfilesUpdate,
    RecoverWithCode,
    RecoverWithLink,
    RecoveryCodes,
    SignUpResult,
    SignUpStart,
)
from sprinter_contracts.search import ErrorCode

from ..calibration import read_settings
from ..deps import (
    Services,
    clear_session_cookie,
    client,
    full_session,
    services,
    session,
    set_session_cookie,
    stepped_up,
    store_call,
)
from ..errors import ApiProblem
from ..guard import SESSION_SCOPE, session_token
from .passkeys import (
    CeremonyKind,
    PasskeyError,
    Pending,
    authentication_options,
    credential_id_of,
    registration_options,
    user_handle_of,
    verify_assertion,
    verify_registration,
)
from .store import (
    RECOVERY_SESSION_S,
    SESSION_IDLE_S,
    SESSION_MAX_S,
    NewAccount,
    Session,
)
from .tokens import token_hash

log = logging.getLogger("sprinter.accounts")

PublicIdPath = Annotated[str, PathParam(pattern=PUBLIC_ID)]
DEFAULT_LABEL = "Passkey"
RESERVED = frozenset(
    {
        "abuse", "account", "accounts", "admin", "administrator", "anonymous", "api", "auth",
        "contact", "deleted", "guest", "help", "hostmaster", "info", "me", "moderator", "none",
        "ns", "null", "official", "operator", "owner", "postmaster", "privacy", "prorail",
        "ret", "root", "security", "server", "settings", "sprinter", "staff", "support",
        "system", "undefined", "unknown", "webmaster",
    }
)  # fmt: skip
RESERVED_PREFIXES = ("admin", "sprinter", "support", "official")


def username_allowed(username: str) -> bool:
    name = username.lower()
    return name not in RESERVED and not name.startswith(RESERVED_PREFIXES)


def json_response(model: BaseModel, status: int = 200) -> Response:
    return Response(model.model_dump_json(by_alias=True), status, media_type="application/json")


def auth_state(svc: Services, current: Session | None) -> AuthState:
    mode = svc.accounts.sign_up_mode()
    now = svc.now()
    until = None if current is None else current.step_up_until()
    return AuthState(
        account=None if current is None else current.account.view(),
        recovery_only=current is not None and current.recovery_only,
        step_up_until=until if until is not None and until > now else None,
        sign_up=mode,
        claimable=mode == "unavailable" and svc.device.configured,
        inactive_days=svc.settings.sprinter_inactive_days,
        session_idle_days=SESSION_IDLE_S // 86_400,
        session_max_days=SESSION_MAX_S // 86_400,
    )


def _state_for_token(svc: Services, token: str) -> AuthState:
    return auth_state(svc, svc.accounts.resolve_session(token, svc.now()))


def _limited(retry_after: int | None, code: ErrorCode = "rate-limited") -> None:
    if retry_after is not None:
        raise ApiProblem(429, code, "too many attempts; wait a moment", retry_after_s=retry_after)


def _take(
    svc: Services, request: Request, body: PasskeyFinish | ClaimFinish, kind: CeremonyKind
) -> Pending:
    pending = svc.ceremonies.take(body.credential, kind)
    if pending is None or pending.rp != svc.relying_party(request):
        raise ApiProblem(400, "challenge-expired", "the passkey request expired; start again")
    return pending


def _options(public_key: dict[str, object]) -> Response:
    return json_response(PasskeyOptions.model_validate({"publicKey": public_key}))


def auth_router() -> APIRouter:
    router = APIRouter(prefix="/api/auth")

    @router.get("/state")
    def state(request: Request) -> Response:
        svc = services(request)
        current = request.scope.get(SESSION_SCOPE)
        return json_response(
            store_call(auth_state, svc, current if isinstance(current, Session) else None)
        )

    # ---- sign-up ---------------------------------------------------------------------------

    def check_username(svc: Services, username: str) -> str:
        name = username.lower()
        if not username_allowed(name):
            raise ApiProblem(422, "username-invalid", "this username is not available")
        if store_call(svc.accounts.username_taken, name):
            raise ApiProblem(409, "username-taken", "this username is taken")
        return name

    @router.post("/signup/options")
    def signup_options(body: SignUpStart, request: Request) -> Response:
        svc = services(request)
        rp = svc.relying_party(request)
        address = client(request)
        _limited(svc.limits.sign_up_options.hit(address))
        mode = store_call(svc.accounts.sign_up_mode)
        if mode == "unavailable":
            raise ApiProblem(403, "sign-up-unavailable", "sign-up is not open yet")
        if mode == "closed":
            raise ApiProblem(403, "sign-up-closed", "sign-up is closed")
        invite_hash = None
        if mode == "invite":
            if body.invite is None or not store_call(
                svc.accounts.invite_valid, body.invite, svc.now()
            ):
                raise ApiProblem(403, "invite-invalid", "an invite is needed to sign up")
            invite_hash = token_hash(body.invite)
        caps = store_call(svc.accounts.sign_up_settings)
        _limited(
            svc.limits.sign_up_address.blocked(address, caps.per_address_per_hour), "sign-up-limit"
        )
        name = check_username(svc, body.username)
        handle = secrets.token_bytes(32)
        pending = svc.ceremonies.start(
            "signup", rp, username=name, user_handle=handle, invite_hash=invite_hash
        )
        return _options(registration_options(pending, name, handle, ()))

    @router.post("/signup/finish")
    def signup_finish(body: PasskeyFinish, request: Request) -> Response:
        svc = services(request)
        pending = _take(svc, request, body, "signup")
        try:
            new = verify_registration(pending, body.credential)
        except PasskeyError as exc:
            log.info("sign-up passkey refused (%s)", exc)
            raise ApiProblem(400, "passkey-failed", "the passkey could not be checked") from None
        mode = store_call(svc.accounts.sign_up_mode)
        if mode == "closed" or (mode == "invite" and pending.invite_hash is None):
            raise ApiProblem(403, "sign-up-closed", "sign-up is closed")
        caps = store_call(svc.accounts.sign_up_settings)
        address = client(request)
        _limited(
            svc.limits.sign_up_address.hit(address, caps.per_address_per_hour), "sign-up-limit"
        )
        assert pending.username is not None and pending.user_handle is not None  # noqa: S101
        now = svc.now()
        _, token, codes = store_call(
            svc.accounts.create_account,
            NewAccount(
                username=pending.username,
                user_handle=pending.user_handle,
                passkey=new,
                label=body.label or DEFAULT_LABEL,
                privacy_accepted=now,
                invite_hash=pending.invite_hash,
            ),
            now,
            caps,
        )
        log.info("account created")
        result = SignUpResult(state=store_call(_state_for_token, svc, token), recovery_codes=codes)
        response = json_response(result, 201)
        set_session_cookie(response, token)
        return response

    # ---- sign-in ---------------------------------------------------------------------------

    @router.post("/signin/options")
    def signin_options(request: Request) -> Response:
        svc = services(request)
        rp = svc.relying_party(request)
        address = client(request)
        _limited(svc.limits.sign_in_options.hit(address))
        _limited(svc.limits.sign_in_failures.locked(address), "too-many-attempts")
        pending = svc.ceremonies.start("signin", rp)
        return _options(authentication_options(pending))

    @router.post("/signin/finish")
    def signin_finish(body: PasskeyFinish, request: Request) -> Response:
        svc = services(request)
        address = client(request)
        throttle = svc.limits.sign_in_failures
        _limited(throttle.locked(address), "too-many-attempts")

        def refuse(why: str) -> ApiProblem:
            log.info("passkey sign-in refused (%s)", why)
            lockout = throttle.failed(address)
            if lockout is not None:
                return ApiProblem(
                    429, "too-many-attempts", "too many failed attempts", retry_after_s=lockout
                )
            return ApiProblem(401, "passkey-failed", "this passkey was not accepted")

        pending = svc.ceremonies.take(body.credential, "signin")
        if pending is None or pending.rp != svc.relying_party(request):
            raise refuse("challenge")
        credential_id = credential_id_of(body.credential)
        passkey = (
            None
            if credential_id is None
            else store_call(svc.accounts.passkey_by_credential, credential_id)
        )
        account = None if passkey is None else store_call(svc.accounts.account, passkey.account_id)
        if passkey is None or account is None:
            raise refuse("unknown passkey")
        handle = user_handle_of(body.credential)
        if handle is not None and handle != account.user_handle:
            raise refuse("user handle")
        try:
            assertion = verify_assertion(
                pending, body.credential, passkey.public_key, passkey.sign_count
            )
        except PasskeyError as exc:
            raise refuse(str(exc)) from None
        throttle.succeeded(address)
        if account.disabled:
            raise ApiProblem(403, "account-disabled", "this account is disabled")
        now = svc.now()
        store_call(
            svc.accounts.passkey_used, passkey.id, assertion.sign_count, assertion.backed_up, now
        )
        previous = request.scope.get(SESSION_SCOPE)
        if isinstance(previous, Session):
            store_call(svc.accounts.end_session, previous.token_hash)
        token = store_call(svc.accounts.create_session, account.id, now)
        response = json_response(store_call(_state_for_token, svc, token))
        set_session_cookie(response, token)
        return response

    @router.post("/signout", status_code=204)
    def signout(request: Request, current: Annotated[Session, Depends(session)]) -> Response:
        store_call(services(request).accounts.end_session, current.token_hash)
        response = Response(status_code=204)
        clear_session_cookie(response)
        return response

    # ---- recovery --------------------------------------------------------------------------

    def recovery_session(svc: Services, account_id: str) -> Response:
        token = store_call(svc.accounts.create_session, account_id, svc.now(), recovery_only=True)
        response = json_response(store_call(_state_for_token, svc, token))
        set_session_cookie(response, token, max_age=RECOVERY_SESSION_S)
        return response

    @router.post("/recover")
    def recover(body: RecoverWithCode, request: Request) -> Response:
        svc = services(request)
        address = client(request)
        name = body.username.lower()
        by_address, by_account = svc.limits.recovery_address, svc.limits.recovery_account
        _limited(by_address.locked(address), "too-many-attempts")
        _limited(by_account.locked(name), "too-many-attempts")
        account = store_call(svc.accounts.use_recovery_code, name, body.code, svc.now())
        if account is None:
            log.info("recovery code refused")
            lockouts = [by_address.failed(address), by_account.failed(name)]
            lockout = max((x for x in lockouts if x is not None), default=None)
            if lockout is not None:
                raise ApiProblem(
                    429, "too-many-attempts", "too many failed attempts", retry_after_s=lockout
                )
            raise ApiProblem(401, "recovery-failed", "this username and code do not match")
        by_address.succeeded(address)
        by_account.succeeded(name)
        if account.disabled:
            raise ApiProblem(403, "account-disabled", "this account is disabled")
        return recovery_session(svc, account.id)

    @router.post("/recover/link")
    def recover_link(body: RecoverWithLink, request: Request) -> Response:
        svc = services(request)
        address = client(request)
        throttle = svc.limits.link_address
        _limited(throttle.locked(address), "too-many-attempts")
        account = store_call(svc.accounts.use_recovery_link, body.token, svc.now())
        if account is None:
            log.info("recovery link refused")
            lockout = throttle.failed(address)
            if lockout is not None:
                raise ApiProblem(
                    429, "too-many-attempts", "too many failed attempts", retry_after_s=lockout
                )
            raise ApiProblem(401, "recovery-failed", "this link is not valid")
        throttle.succeeded(address)
        if account.disabled:
            raise ApiProblem(403, "account-disabled", "this account is disabled")
        return recovery_session(svc, account.id)

    # ---- the claim of the first admin account -----------------------------------------------

    @router.post("/claim/options")
    def claim_options(body: ClaimStart, request: Request) -> Response:
        svc = services(request)
        rp = svc.relying_party(request)
        name = check_username(svc, body.username)
        handle = secrets.token_bytes(32)
        pending = svc.ceremonies.start("claim", rp, username=name, user_handle=handle)
        return _options(registration_options(pending, name, handle, ()))

    @router.post("/claim/finish")
    def claim_finish(body: ClaimFinish, request: Request) -> Response:
        svc = services(request)
        pending = _take(svc, request, body, "claim")
        try:
            new = verify_registration(pending, body.credential)
        except PasskeyError as exc:
            log.info("claim passkey refused (%s)", exc)
            raise ApiProblem(400, "passkey-failed", "the passkey could not be checked") from None
        assert pending.username is not None and pending.user_handle is not None  # noqa: S101
        now = svc.now()
        account, token, codes = store_call(
            svc.accounts.create_account,
            NewAccount(
                username=pending.username,
                user_handle=pending.user_handle,
                passkey=new,
                label=body.label or DEFAULT_LABEL,
                privacy_accepted=now,
                claim=True,
                profiles=body.profiles,
                active_profile=body.active_profile,
            ),
            now,
            None,
        )
        log.warning("the first admin account was claimed: the device token is retired")
        svc.host.outcomes_changed(account.id)
        result = SignUpResult(state=store_call(_state_for_token, svc, token), recovery_codes=codes)
        response = json_response(result, 201)
        set_session_cookie(response, token)
        return response

    # ---- step-up ---------------------------------------------------------------------------

    @router.post("/step-up/options")
    def step_up_options(
        request: Request, current: Annotated[Session, Depends(full_session)]
    ) -> Response:
        svc = services(request)
        rp = svc.relying_party(request)
        _limited(svc.limits.sign_in_options.hit(client(request)))
        pending = svc.ceremonies.start(
            "step-up", rp, account_id=current.account.id, session_hash=current.token_hash
        )
        allow = [p.credential_id for p in store_call(svc.accounts.passkeys, current.account.id)]
        return _options(authentication_options(pending, allow))

    @router.post("/step-up/finish")
    def step_up_finish(
        body: PasskeyFinish, request: Request, current: Annotated[Session, Depends(full_session)]
    ) -> Response:
        svc = services(request)
        address = client(request)
        throttle = svc.limits.sign_in_failures
        _limited(throttle.locked(address), "too-many-attempts")
        pending = _take(svc, request, body, "step-up")
        credential_id = credential_id_of(body.credential)
        passkey = (
            None
            if credential_id is None
            else store_call(svc.accounts.passkey_by_credential, credential_id)
        )
        ok = (
            pending.session_hash == current.token_hash
            and passkey is not None
            and passkey.account_id == current.account.id
        )
        try:
            assertion = (
                verify_assertion(pending, body.credential, passkey.public_key, passkey.sign_count)
                if ok and passkey is not None
                else None
            )
        except PasskeyError as exc:
            log.info("step-up refused (%s)", exc)
            assertion = None
        if assertion is None or passkey is None:
            lockout = throttle.failed(address)
            if lockout is not None:
                raise ApiProblem(
                    429, "too-many-attempts", "too many failed attempts", retry_after_s=lockout
                )
            raise ApiProblem(401, "passkey-failed", "this passkey was not accepted")
        throttle.succeeded(address)
        now = svc.now()
        store_call(
            svc.accounts.passkey_used, passkey.id, assertion.sign_count, assertion.backed_up, now
        )
        store_call(svc.accounts.stepped_up, current.token_hash, now)
        return json_response(store_call(_state_for_token, svc, _token_of(request)))

    return router


def _token_of(request: Request) -> str:
    token = session_token(request.headers)
    if token is None:  # the guard let the request through with a session cookie
        raise ApiProblem(401, "signed-out", "signed out")
    return token


def account_router() -> APIRouter:
    router = APIRouter(prefix="/api/account")

    # ---- passkeys --------------------------------------------------------------------------

    @router.post("/passkeys/options")
    def passkey_options(
        request: Request, current: Annotated[Session, Depends(session)]
    ) -> Response:
        svc = services(request)
        rp = svc.relying_party(request)
        if not current.recovery_only and not current.stepped_up(svc.now()):
            raise ApiProblem(403, "step-up-required", "confirm with your passkey first")
        account = current.account
        pending = svc.ceremonies.start(
            "register",
            rp,
            account_id=account.id,
            session_hash=current.token_hash,
            username=account.username,
            user_handle=account.user_handle,
        )
        exclude = [p.credential_id for p in store_call(svc.accounts.passkeys, account.id)]
        return _options(
            registration_options(pending, account.username, account.user_handle, exclude)
        )

    @router.post("/passkeys/finish", status_code=201)
    def passkey_finish(
        body: PasskeyFinish, request: Request, current: Annotated[Session, Depends(session)]
    ) -> Response:
        svc = services(request)
        pending = _take(svc, request, body, "register")
        if pending.session_hash != current.token_hash or pending.account_id != current.account.id:
            raise ApiProblem(400, "challenge-expired", "the passkey request expired; start again")
        try:
            new = verify_registration(pending, body.credential)
        except PasskeyError as exc:
            log.info("new passkey refused (%s)", exc)
            raise ApiProblem(400, "passkey-failed", "the passkey could not be checked") from None
        passkey, token = store_call(
            svc.accounts.add_passkey,
            current.account.id,
            new,
            body.label or DEFAULT_LABEL,
            svc.now(),
            recovery_session=current.token_hash if current.recovery_only else None,
        )
        response = json_response(passkey.view(), 201)
        if token is not None:
            set_session_cookie(response, token)
        return response

    @router.get("/passkeys")
    def passkeys(request: Request, current: Annotated[Session, Depends(full_session)]) -> Response:
        svc = services(request)
        found = store_call(svc.accounts.passkeys, current.account.id)
        return JSONResponse([p.view().model_dump(mode="json", by_alias=True) for p in found])

    @router.patch("/passkeys/{passkey_id}")
    def rename_passkey(
        passkey_id: PublicIdPath,
        body: PasskeyRename,
        request: Request,
        current: Annotated[Session, Depends(full_session)],
    ) -> Response:
        svc = services(request)
        renamed = store_call(
            svc.accounts.rename_passkey, current.account.id, passkey_id, body.label
        )
        if renamed is None:
            raise ApiProblem(404, "not-found", "no passkey with this id")
        return json_response(renamed.view())

    @router.delete("/passkeys/{passkey_id}", status_code=204)
    def remove_passkey(
        passkey_id: PublicIdPath,
        request: Request,
        current: Annotated[Session, Depends(stepped_up)],
    ) -> Response:
        svc = services(request)
        if not store_call(svc.accounts.remove_passkey, current.account.id, passkey_id, svc.now()):
            raise ApiProblem(404, "not-found", "no passkey with this id")
        return Response(status_code=204)

    # ---- sessions --------------------------------------------------------------------------

    @router.get("/sessions")
    def sessions(request: Request, current: Annotated[Session, Depends(full_session)]) -> Response:
        svc = services(request)
        views = store_call(svc.accounts.sessions, current.account.id, current.token_hash)
        return JSONResponse([v.model_dump(mode="json", by_alias=True) for v in views])

    @router.delete("/sessions/{session_id}", status_code=204)
    def end_session(
        session_id: PublicIdPath,
        request: Request,
        current: Annotated[Session, Depends(full_session)],
    ) -> Response:
        svc = services(request)
        if not store_call(svc.accounts.end_session_by_id, current.account.id, session_id):
            raise ApiProblem(404, "not-found", "no session with this id")
        response = Response(status_code=204)
        if session_id == current.id:
            clear_session_cookie(response)
        return response

    @router.post("/sessions/sign-out-others", status_code=204)
    def sign_out_others(
        request: Request, current: Annotated[Session, Depends(full_session)]
    ) -> Response:
        svc = services(request)
        store_call(svc.accounts.end_other_sessions, current.account.id, current.token_hash)
        return Response(status_code=204)

    # ---- recovery codes, export, deletion ----------------------------------------------------

    @router.post("/recovery-codes")
    def recovery_codes(
        request: Request, current: Annotated[Session, Depends(stepped_up)]
    ) -> Response:
        svc = services(request)
        codes = store_call(svc.accounts.replace_recovery_codes, current.account.id, svc.now())
        return json_response(RecoveryCodes(codes=codes))

    @router.get("/export")
    def export(request: Request, current: Annotated[Session, Depends(full_session)]) -> Response:
        svc = services(request)
        account_id = current.account.id
        outcomes = store_call(svc.outcomes.list_outcomes, account_id)
        settings = store_call(read_settings, svc.outcomes, account_id)
        data = store_call(svc.accounts.export, current, outcomes, settings, svc.now())
        response = json_response(data)
        response.headers["Content-Disposition"] = 'attachment; filename="sprinter-account.json"'
        return response

    @router.post("/delete", status_code=204)
    def delete(
        body: DeleteAccount, request: Request, current: Annotated[Session, Depends(stepped_up)]
    ) -> Response:
        svc = services(request)
        if body.confirm_username.lower() != current.account.username:
            raise ApiProblem(422, "confirmation-mismatch", "type your username to confirm")
        store_call(svc.accounts.delete_account, current.account.id, current.account.id, svc.now())
        svc.host.forget(current.account.id)
        log.info("account deleted by its owner")
        response = Response(status_code=204)
        clear_session_cookie(response)
        return response

    return router


def profiles_router() -> APIRouter:
    router = APIRouter(prefix="/api/profiles")

    @router.get("")
    def profiles(request: Request, current: Annotated[Session, Depends(full_session)]) -> Response:
        svc = services(request)
        return json_response(store_call(svc.accounts.profiles, current.account.id))

    @router.put("")
    def put_profiles(
        body: ProfilesUpdate, request: Request, current: Annotated[Session, Depends(full_session)]
    ) -> Response:
        svc = services(request)
        for profile in body.profiles:
            svc.host.check_profile(profile)
        view = store_call(svc.accounts.put_profiles, current.account.id, body.profiles)
        return json_response(view)

    @router.put("/active")
    def put_active(
        body: ActiveProfile, request: Request, current: Annotated[Session, Depends(full_session)]
    ) -> Response:
        svc = services(request)
        view = store_call(svc.accounts.set_active_profile, current.account.id, body.active)
        return json_response(view)

    return router
