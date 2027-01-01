"""Who may do what in a workspace: one table and one function. Anything not listed is refused."""

from dataclasses import dataclass, replace
from typing import Literal

from fastapi import Request
from psycopg import AsyncConnection

from casedesk.core.errors import AppError
from casedesk.core.ids import is_id
from casedesk.db.audit import add_audit
from casedesk.db.workspaces import Role, Workspace, find_workspace, workspace_exists
from casedesk.http.auth import CurrentUser, User
from casedesk.http.request import RequestId

type Action = Literal[
    "view",
    "search",
    "ask",
    "own_answers",
    "upload",
    "delete",
    "members",  # see who is in, and the open invites
    "invite",
    "remove_member",
    "settings",
    "usage",
    "audit",
]

_SHARED: frozenset[Action] = frozenset({"view", "search", "ask", "own_answers"})
ALLOWED: dict[Role, frozenset[Action]] = {
    "owner": _SHARED
    | {"upload", "delete", "members", "invite", "remove_member", "settings", "usage", "audit"},
    "viewer": _SHARED,
    "visitor": _SHARED,
}


async def authorize(
    connection: AsyncConnection, user: User, workspace_id: str, action: Action, request_id: str
) -> Workspace:
    """The workspace as this user sees it. The role is read from the database every time."""
    if not is_id(workspace_id):
        raise AppError("NOT_FOUND")
    workspace = await find_workspace(connection, workspace_id, user.id, is_visitor=user.is_visitor)
    if workspace and action in ALLOWED[workspace.role]:
        return workspace
    # Anyone can become a visitor, so rows about them could fill the table.
    if not user.is_visitor and (workspace or await workspace_exists(connection, workspace_id)):
        await add_audit(
            connection, workspace_id, user.id, action, workspace_id, "refused", request_id
        )
    # Someone who can't see the workspace isn't told that it exists.
    raise AppError("FORBIDDEN" if workspace else "NOT_FOUND")


def as_it_works(request: Request, workspace: Workspace) -> Workspace:
    """Live items may be switched on for a workspace, but only work if the app has a hub."""
    has_hub = request.app.state.hub is not None
    return replace(workspace, hub_enabled=workspace.hub_enabled and has_hub)


@dataclass(frozen=True)
class Access:
    user: User
    workspace: Workspace


class Allow:
    """Lets a request through only if the user may do this.

    In a handler: `access: Annotated[Access, Depends(Allow("search"))]`.
    """

    def __init__(self, action: Action) -> None:
        self.action: Action = action

    async def __call__(
        self, request: Request, workspace_id: str, user: CurrentUser, request_id: RequestId
    ) -> Access:
        async with request.app.state.pool.connection() as connection:
            found = await authorize(connection, user, workspace_id, self.action, request_id)
        workspace = as_it_works(request, found)
        request.state.workspace_id = workspace.id  # for the log
        return Access(user, workspace)
