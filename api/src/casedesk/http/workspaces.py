from typing import Annotated

from fastapi import APIRouter, Depends, Request

from casedesk.core.envelope import Envelope, success
from casedesk.db.workspaces import Workspace, list_workspaces
from casedesk.http.access import Access, Allow
from casedesk.http.auth import CurrentUser
from casedesk.http.request import RequestId

router = APIRouter(prefix="/v1/workspaces")


@router.get("")
async def list_mine(
    request: Request, user: CurrentUser, request_id: RequestId
) -> Envelope[list[Workspace]]:
    """The workspaces I'm a member of, and the sample."""
    async with request.app.state.pool.connection() as connection:
        found = await list_workspaces(connection, user.id, is_visitor=user.is_visitor)
    return success(found, request_id)


@router.get("/{workspace_id}")
async def get_one(
    access: Annotated[Access, Depends(Allow("view"))], request_id: RequestId
) -> Envelope[Workspace]:
    """One workspace, and my role in it."""
    return success(access.workspace, request_id)
