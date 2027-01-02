from dataclasses import replace
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from casedesk.core.envelope import Envelope, success
from casedesk.core.errors import AppError
from casedesk.db.audit import add_audit
from casedesk.db.repo import for_workspace
from casedesk.db.workspaces import Workspace, create_own, list_workspaces
from casedesk.http.access import Access, Allow, as_it_works
from casedesk.http.auth import CurrentUser
from casedesk.http.describe import IN_WORKSPACE, SIGNED_IN, errors
from casedesk.http.request import RequestId
from casedesk.intake.read import clean

router = APIRouter(prefix="/v1/workspaces", tags=["workspaces"])


type Days = Annotated[int, Field(strict=True, ge=1, le=3650)]


def _name(given: str) -> str:
    name = " ".join(clean(given).split())
    if not name:
        raise ValueError("must not be empty")
    return name


class NewWorkspace(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, Field(max_length=80), AfterValidator(_name)]


class LiveView(BaseModel):
    is_awake: bool


class SettingsChange(BaseModel):
    """What is left out stays as it is."""

    model_config = ConfigDict(extra="forbid")

    retention_days: Days | None = Field(None, description="For documents. null: for ever.")
    answer_retention_days: Days = Field(30, description="For saved answers.")

    @model_validator(mode="after")
    def _not_empty(self) -> "SettingsChange":
        if not self.model_fields_set:
            raise ValueError("nothing to change")
        return self


@router.get("", summary="List my workspaces", responses=errors(*SIGNED_IN))
async def list_mine(
    request: Request, user: CurrentUser, request_id: RequestId
) -> Envelope[list[Workspace]]:
    """The workspaces I'm a member of, and the sample."""
    async with request.app.state.pool.connection() as connection:
        found = await list_workspaces(connection, user.id, is_visitor=user.is_visitor)
    return success([as_it_works(request, workspace) for workspace in found], request_id)


@router.post(
    "",
    summary="Make my own workspace",
    responses=errors(*SIGNED_IN, "FORBIDDEN", "CONFLICT", "PAYLOAD_TOO_LARGE", "VALIDATION_ERROR"),
)
async def create(
    request: Request, user: CurrentUser, request_id: RequestId, body: NewWorkspace
) -> Envelope[Workspace]:
    """One for each person, who becomes its owner. Not for visitors.

    Its documents are deleted after 30 days, unless the owner changes that.
    """
    if user.is_visitor:
        raise AppError("FORBIDDEN", "Sign in with an account to make a case.")
    async with request.app.state.pool.connection() as connection:
        made = await create_own(connection, body.name, user.id, request_id)
    if made is None:
        raise AppError("CONFLICT", "You have a case of your own already.")
    request.state.workspace_id = made.id  # for the log
    return success(as_it_works(request, made), request_id)


@router.get("/{workspace_id}", summary="Get a workspace", responses=errors(*IN_WORKSPACE))
async def get_one(
    access: Annotated[Access, Depends(Allow("view"))], request_id: RequestId
) -> Envelope[Workspace]:
    """One workspace, and my role in it."""
    return success(access.workspace, request_id)


@router.get(
    "/{workspace_id}/live",
    summary="Can live items be read right now?",
    responses=errors(*IN_WORKSPACE),
)
async def live(
    request: Request, access: Annotated[Access, Depends(Allow("ask"))], request_id: RequestId
) -> Envelope[LiveView]:
    """Asking also wakes the integration hub, which takes about a minute. Ask again until then.

    Always false in a workspace without live items.
    """
    is_awake = access.workspace.hub_enabled and await request.app.state.hub.is_awake()
    return success(LiveView(is_awake=is_awake), request_id)


@router.patch(
    "/{workspace_id}",
    summary="Change the settings",
    responses=errors(*IN_WORKSPACE, "FORBIDDEN", "PAYLOAD_TOO_LARGE"),
)
async def change(
    request: Request,
    access: Annotated[Access, Depends(Allow("settings"))],
    request_id: RequestId,
    body: SettingsChange,
) -> Envelope[Workspace]:
    """How many days documents and saved answers are kept.

    Fewer days work at once, for what is there already too: it can't be read any more, and is
    deleted within the hour. A deleted document takes along every answer that was given it.
    """
    given = body.model_fields_set
    id = access.workspace.id
    async with request.app.state.pool.connection() as connection, connection.transaction():
        documents, answers = await for_workspace(connection, id).set_retention(
            documents=body.retention_days if "retention_days" in given else ...,
            answers=body.answer_retention_days if "answer_retention_days" in given else None,
        )
        await add_audit(connection, id, access.user.id, "settings", id, "done", request_id)
    workspace = replace(access.workspace, retention_days=documents, answer_retention_days=answers)
    return success(workspace, request_id)
