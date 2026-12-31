"""Who is in a workspace, and the links that let people in."""

import secrets
from datetime import datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Request
from pydantic import BaseModel, ConfigDict, Field

from casedesk.core.envelope import Envelope, success
from casedesk.core.errors import AppError
from casedesk.core.ids import is_id, new_id
from casedesk.db.audit import add_audit
from casedesk.db.repo import LastOwner, for_workspace
from casedesk.db.workspaces import Workspace, accept_invite, hash_token
from casedesk.http.access import Access, Allow
from casedesk.http.auth import CurrentUser
from casedesk.http.describe import IN_WORKSPACE, errors
from casedesk.http.request import RequestId

INVITE_LASTS = timedelta(days=7)

members = APIRouter(prefix="/v1/workspaces/{workspace_id}/members", tags=["members"])
invites = APIRouter(prefix="/v1/workspaces/{workspace_id}/invites", tags=["invites"])
accepting = APIRouter(prefix="/v1/invites", tags=["invites"])


class MemberView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: str
    role: Literal["owner", "viewer"]
    created_at: datetime


class InviteView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    role: Literal["viewer"]
    expires_at: datetime
    created_at: datetime


class NewInviteView(InviteView):
    token: str = Field(description="Shown only now. Whoever has it can join, once.")


class AcceptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: Annotated[str, Field(max_length=200)]


@members.get("", summary="List members", responses=errors(*IN_WORKSPACE, "FORBIDDEN"))
async def list_all(
    request: Request, access: Annotated[Access, Depends(Allow("members"))], request_id: RequestId
) -> Envelope[list[MemberView]]:
    """For owners, in the order they joined."""
    async with request.app.state.pool.connection() as connection:
        found = await for_workspace(connection, access.workspace.id).list_members()
    return success([MemberView.model_validate(member) for member in found], request_id)


@members.delete(
    "/{user_id}",
    summary="Remove a member",
    responses=errors(*IN_WORKSPACE, "FORBIDDEN", "CONFLICT"),
)
async def remove(
    request: Request,
    access: Annotated[Access, Depends(Allow("remove_member"))],
    request_id: RequestId,
    user_id: Annotated[str, Path(max_length=200, pattern=r"^[^\x00]+$")],
) -> Envelope[MemberView]:
    """Works from their next request. The last owner can't be removed."""
    async with request.app.state.pool.connection() as connection, connection.transaction():
        try:
            removed = await for_workspace(connection, access.workspace.id).remove_member(user_id)
        except LastOwner:
            raise AppError("CONFLICT", "The last owner can't be removed.") from None
        if removed is None:
            raise AppError("NOT_FOUND")
        await add_audit(
            connection,
            access.workspace.id,
            access.user.id,
            "remove_member",
            user_id,
            "done",
            request_id,
        )
    return success(MemberView.model_validate(removed), request_id)


@invites.get("", summary="List open invites", responses=errors(*IN_WORKSPACE, "FORBIDDEN"))
async def list_open(
    request: Request, access: Annotated[Access, Depends(Allow("members"))], request_id: RequestId
) -> Envelope[list[InviteView]]:
    """For owners, newest first: those that can still be used."""
    async with request.app.state.pool.connection() as connection:
        found = await for_workspace(connection, access.workspace.id).list_invites()
    return success([InviteView.model_validate(invite) for invite in found], request_id)


@invites.post(
    "",
    summary="Invite someone",
    responses=errors(*IN_WORKSPACE, "FORBIDDEN"),
)
async def create(
    request: Request, access: Annotated[Access, Depends(Allow("invite"))], request_id: RequestId
) -> Envelope[NewInviteView]:
    """Lets one person in as a viewer, within 7 days. Send them the token yourself."""
    token = secrets.token_urlsafe(32)
    async with request.app.state.pool.connection() as connection, connection.transaction():
        repo = for_workspace(connection, access.workspace.id)
        made = await repo.add_invite(new_id(), hash_token(token), INVITE_LASTS)
        await add_audit(
            connection, access.workspace.id, access.user.id, "invite", made.id, "done", request_id
        )
    view = InviteView.model_validate(made)
    return success(NewInviteView(**view.model_dump(), token=token), request_id)


@invites.delete(
    "/{invite_id}", summary="Cancel an invite", responses=errors(*IN_WORKSPACE, "FORBIDDEN")
)
async def cancel(
    request: Request,
    access: Annotated[Access, Depends(Allow("invite"))],
    request_id: RequestId,
    invite_id: str,
) -> Envelope[InviteView]:
    """Not found if it was used already, or has expired."""
    if not is_id(invite_id):
        raise AppError("NOT_FOUND")
    async with request.app.state.pool.connection() as connection, connection.transaction():
        cancelled = await for_workspace(connection, access.workspace.id).cancel_invite(invite_id)
        if cancelled is None:
            raise AppError("NOT_FOUND")
        await add_audit(
            connection,
            access.workspace.id,
            access.user.id,
            "cancel_invite",
            invite_id,
            "done",
            request_id,
        )
    return success(InviteView.model_validate(cancelled), request_id)


@accepting.post(
    "/accept",
    summary="Join a workspace",
    responses=errors(*IN_WORKSPACE, "FORBIDDEN", "PAYLOAD_TOO_LARGE"),
)
async def accept(
    request: Request, user: CurrentUser, request_id: RequestId, body: AcceptRequest
) -> Envelope[Workspace]:
    """The token is in the body, because addresses end up in logs.

    Members get their workspace back, and don't use up the invite. Visitors can't join.
    """
    if user.is_visitor:
        raise AppError("FORBIDDEN", "Sign in with an account to join.")
    async with request.app.state.pool.connection() as connection:
        workspace = await accept_invite(connection, body.token, user.id, request_id)
    if workspace is None:
        # The same for used, expired and made-up ones.
        raise AppError("NOT_FOUND", "This link doesn't work any more. Ask for a new one.")
    request.state.workspace_id = workspace.id  # for the log
    return success(workspace, request_id)
