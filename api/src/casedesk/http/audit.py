"""Reading the log of who did what."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from casedesk.core.envelope import Envelope, success
from casedesk.db.repo import for_workspace
from casedesk.http.access import Access, Allow
from casedesk.http.describe import IN_WORKSPACE, errors
from casedesk.http.request import RequestId

router = APIRouter(prefix="/v1/workspaces/{workspace_id}/audit", tags=["audit"])


class AuditEntryView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    actor: str = Field(description="A user id, or `cli` for the person who runs the app.")
    action: str
    target: str = Field(
        description="The id of what it was done to. It may be gone, or never have been saved."
    )
    result: str = Field(
        description="`done`, `refused`, or `accepted`: a question was taken, however it ended."
    )
    request_id: str
    created_at: datetime


class AuditList(BaseModel):
    items: list[AuditEntryView]
    next_cursor: str | None


@router.get("", summary="Who did what", responses=errors(*IN_WORKSPACE, "FORBIDDEN"))
async def list_all(
    request: Request,
    access: Annotated[Access, Depends(Allow("audit"))],
    request_id: RequestId,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(pattern="^[0-9]{1,18}$")] = None,
) -> Envelope[AuditList]:
    """For owners, newest first. It never holds questions, answers or names.

    Pass next_cursor as cursor to get the next part.
    """
    before = int(cursor) if cursor is not None else None
    async with request.app.state.pool.connection() as connection:
        repo = for_workspace(connection, access.workspace.id)
        found = await repo.list_audit(before=before, limit=limit + 1)
    more, found = len(found) > limit, found[:limit]
    next_cursor = str(found[-1].id) if more else None
    items = [AuditEntryView.model_validate(entry) for entry in found]
    return success(AuditList(items=items, next_cursor=next_cursor), request_id)
