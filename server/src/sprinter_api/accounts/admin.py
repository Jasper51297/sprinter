"""Admin routes (``/api/admin``, decision D20). Every route needs the admin role and a passkey
step-up within ``STEP_UP_S`` (403 ``forbidden`` or ``step-up-required``), and writes an audit
entry. They show account metadata only, never outcomes or journeys.

- ``GET    /accounts``: ``AdminAccountList``.
- ``PUT    /accounts/{id}/disabled`` (``DisabledUpdate``): disabling ends every session of the
  account and refuses its sign-ins; ``AdminAccount``.
- ``PUT    /accounts/{id}/role`` (``RoleUpdate``): ``AdminAccount``.
- ``DELETE /accounts/{id}``: hard delete (204).
- ``POST   /accounts/{id}/recovery-link``: ``LinkCreated``, valid 24 hours, single use.
- ``POST   /invites`` (``InviteCreate``): ``LinkCreated``, single use.
- ``GET    /links``: ``LinkList`` (links not yet expired); ``DELETE /links/{id}`` revokes one.
- ``GET``/``PUT /sign-up``: ``SignUpView`` (mode and caps, the number of accounts, and when a
  cap last refused a sign-up); ``PUT`` takes ``SignUpSettings``.
- ``POST   /accounts/bulk`` (``BulkAction``): disable or delete the unused user accounts (no
  outcomes, no favourites, the first-run walkthrough not finished) created in a time range;
  ``BulkResult``.
- ``GET    /audit?before=&limit=``: ``AuditPage``, newest first (``limit`` 1–200, default 50).

An admin cannot disable or delete their own account here (the account screen deletes it), and
no change may leave the server without an enabled admin (409 ``last-admin``). An unknown account
or link id answers 404.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi import Path as PathParam

from sprinter_contracts.account import (
    PUBLIC_ID,
    AdminAccountList,
    BulkAction,
    BulkResult,
    DisabledUpdate,
    InviteCreate,
    LinkCreated,
    LinkList,
    RoleUpdate,
    SignUpSettings,
)

from ..deps import admin, services, store_call
from ..errors import ApiProblem
from .routes import json_response
from .store import RECOVERY_LINK_S, Session

PublicIdPath = Annotated[str, PathParam(pattern=PUBLIC_ID)]
Admin = Annotated[Session, Depends(admin)]


def admin_router() -> APIRouter:
    router = APIRouter(prefix="/api/admin")

    def account_view(request: Request, account_id: str) -> Response:
        found = store_call(services(request).accounts.admin_account, account_id)
        if found is None:
            raise ApiProblem(404, "not-found", "no account with this id")
        return json_response(found)

    @router.get("/accounts")
    def accounts(request: Request, current: Admin) -> Response:
        svc = services(request)
        store_call(svc.accounts.audit, svc.now(), current.account.id, "admin.accounts-listed", None)
        return json_response(AdminAccountList(accounts=store_call(svc.accounts.admin_accounts)))

    @router.put("/accounts/{account_id}/disabled")
    def set_disabled(
        account_id: PublicIdPath, body: DisabledUpdate, request: Request, current: Admin
    ) -> Response:
        svc = services(request)
        if not store_call(
            svc.accounts.set_disabled, current.account.id, account_id, body.disabled, svc.now()
        ):
            raise ApiProblem(404, "not-found", "no account with this id")
        return account_view(request, account_id)

    @router.put("/accounts/{account_id}/role")
    def set_role(
        account_id: PublicIdPath, body: RoleUpdate, request: Request, current: Admin
    ) -> Response:
        svc = services(request)
        if not store_call(
            svc.accounts.set_role, current.account.id, account_id, body.role, svc.now()
        ):
            raise ApiProblem(404, "not-found", "no account with this id")
        return account_view(request, account_id)

    @router.delete("/accounts/{account_id}", status_code=204)
    def delete_account(account_id: PublicIdPath, request: Request, current: Admin) -> Response:
        svc = services(request)
        if account_id == current.account.id:
            raise ApiProblem(409, "forbidden", "delete your own account from the account screen")
        if not store_call(svc.accounts.delete_account, current.account.id, account_id, svc.now()):
            raise ApiProblem(404, "not-found", "no account with this id")
        svc.host.forget(account_id)
        return Response(status_code=204)

    @router.post("/accounts/{account_id}/recovery-link", status_code=201)
    def recovery_link(account_id: PublicIdPath, request: Request, current: Admin) -> Response:
        svc = services(request)
        if store_call(svc.accounts.account, account_id) is None:
            raise ApiProblem(404, "not-found", "no account with this id")
        link_id, token, expires = store_call(
            svc.accounts.create_link,
            "recovery",
            account_id,
            current.account.id,
            svc.now(),
            RECOVERY_LINK_S,
        )
        created = LinkCreated(id=link_id, kind="recovery", token=token, expires_at=expires)
        return json_response(created, 201)

    @router.post("/invites", status_code=201)
    def invite(body: InviteCreate, request: Request, current: Admin) -> Response:
        svc = services(request)
        link_id, token, expires = store_call(
            svc.accounts.create_link,
            "invite",
            None,
            current.account.id,
            svc.now(),
            body.valid_hours * 3600,
        )
        return json_response(
            LinkCreated(id=link_id, kind="invite", token=token, expires_at=expires), 201
        )

    @router.get("/links")
    def links(request: Request, current: Admin) -> Response:
        svc = services(request)
        now = svc.now()
        store_call(svc.accounts.audit, now, current.account.id, "admin.links-listed", None)
        return json_response(LinkList(links=store_call(svc.accounts.links, now)))

    @router.delete("/links/{link_id}", status_code=204)
    def revoke_link(link_id: PublicIdPath, request: Request, current: Admin) -> Response:
        svc = services(request)
        if not store_call(svc.accounts.revoke_link, link_id, current.account.id, svc.now()):
            raise ApiProblem(404, "not-found", "no link with this id")
        return Response(status_code=204)

    @router.get("/sign-up")
    def sign_up(request: Request, current: Admin) -> Response:
        svc = services(request)
        store_call(svc.accounts.audit, svc.now(), current.account.id, "admin.sign-up-read", None)
        return json_response(store_call(svc.accounts.sign_up_view, svc.now()))

    @router.put("/sign-up")
    def set_sign_up(body: SignUpSettings, request: Request, current: Admin) -> Response:
        svc = services(request)
        store_call(svc.accounts.set_sign_up_settings, body, current.account.id, svc.now())
        return json_response(store_call(svc.accounts.sign_up_view, svc.now()))

    @router.post("/accounts/bulk")
    def bulk(body: BulkAction, request: Request, current: Admin) -> Response:
        svc = services(request)
        if body.created_to <= body.created_from:
            raise ApiProblem(422, "invalid-request", "createdTo must be after createdFrom")
        done = store_call(
            svc.accounts.bulk,
            current.account.id,
            body.action,
            body.created_from,
            body.created_to,
            svc.now(),
        )
        if body.action == "delete":
            for account_id in done:
                svc.host.forget(account_id)
        return json_response(BulkResult(accounts=len(done)))

    @router.get("/audit")
    def audit(
        request: Request,
        current: Admin,
        before: Annotated[int | None, Query(ge=1)] = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> Response:
        svc = services(request)
        store_call(svc.accounts.audit, svc.now(), current.account.id, "admin.audit-read", None)
        return json_response(store_call(svc.accounts.audit_page, before, limit))

    return router
