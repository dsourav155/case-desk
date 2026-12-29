"""Workspaces, and who is in them. Only the command line creates them."""

from dataclasses import dataclass
from typing import Literal

from psycopg import AsyncConnection
from psycopg.rows import class_row

from casedesk.core.ids import new_id

# How much of the day's free model allowance one workspace may use.
DAILY_NEURONS = 2000
SAMPLE_DAILY_NEURONS = 5000

type Role = Literal["owner", "viewer", "visitor"]


@dataclass(frozen=True, slots=True)
class Workspace:
    id: str
    name: str
    is_sample: bool
    role: Role
    retention_days: int | None
    answer_retention_days: int


async def create_workspace(
    connection: AsyncConnection, name: str, *, is_sample: bool, owner: str | None
) -> str:
    id = new_id()
    async with connection.transaction():
        await connection.execute(
            "INSERT INTO app.workspaces (id, name, is_sample, daily_neurons)"
            " VALUES (%s, %s, %s, %s)",
            (id, name, is_sample, SAMPLE_DAILY_NEURONS if is_sample else DAILY_NEURONS),
        )
        if owner is not None:
            await connection.execute(
                "INSERT INTO app.memberships (workspace_id, user_id, role)"
                " VALUES (%s, %s, 'owner')",
                (id, owner),
            )
    return id


async def workspace_exists(connection: AsyncConnection, id: str) -> bool:
    found = await connection.execute("SELECT 1 FROM app.workspaces WHERE id = %s", (id,))
    return await found.fetchone() is not None


# Members have their own role. In a sample, everyone else who is signed in may look around.
# A visitor is never a member, even if a row says so.
_SEEN_BY = """
    SELECT * FROM (
        SELECT w.id, w.name, w.is_sample,
            CASE
                WHEN NOT %(is_visitor)s AND m.role IS NOT NULL THEN m.role
                WHEN w.is_sample AND %(is_visitor)s THEN 'visitor'
                WHEN w.is_sample THEN 'viewer'
            END AS role,
            w.retention_days, w.answer_retention_days
        FROM app.workspaces w
        LEFT JOIN app.memberships m ON m.workspace_id = w.id AND m.user_id = %(user)s
    ) seen WHERE role IS NOT NULL
"""


async def find_workspace(
    connection: AsyncConnection, id: str, user_id: str, *, is_visitor: bool
) -> Workspace | None:
    """The workspace with this user's role in it, or None if they may not know about it."""
    async with connection.cursor(row_factory=class_row(Workspace)) as cursor:
        await cursor.execute(
            _SEEN_BY + " AND id = %(id)s", {"id": id, "user": user_id, "is_visitor": is_visitor}
        )
        return await cursor.fetchone()


async def list_workspaces(
    connection: AsyncConnection, user_id: str, *, is_visitor: bool
) -> list[Workspace]:
    async with connection.cursor(row_factory=class_row(Workspace)) as cursor:
        await cursor.execute(
            _SEEN_BY + " ORDER BY name, id", {"user": user_id, "is_visitor": is_visitor}
        )
        return await cursor.fetchall()
