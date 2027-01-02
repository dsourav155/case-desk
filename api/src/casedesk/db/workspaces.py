"""Workspaces, and who is in them."""

import hashlib
from dataclasses import dataclass
from typing import Literal

from psycopg import AsyncConnection
from psycopg.rows import class_row

from casedesk.core.ids import new_id
from casedesk.db.audit import add_audit

# How much of the day's free model allowance one workspace may use.
DAILY_NEURONS = 2000
SAMPLE_DAILY_NEURONS = 5000
# For a case that someone makes in the web app. Its owner can change it.
KEEP_DAYS = 30

type Role = Literal["owner", "viewer", "visitor"]


@dataclass(frozen=True, slots=True)
class Workspace:
    id: str
    name: str
    is_sample: bool
    role: Role
    retention_days: int | None
    answer_retention_days: int
    hub_enabled: bool  # the assistant may also read live items from the hub


async def create_workspace(
    connection: AsyncConnection,
    name: str,
    *,
    is_sample: bool,
    owner: str | None,
    retention_days: int | None = None,
) -> str:
    id = new_id()
    async with connection.transaction():
        await connection.execute(
            "INSERT INTO app.workspaces (id, name, is_sample, daily_neurons, retention_days)"
            " VALUES (%s, %s, %s, %s, %s)",
            (
                id,
                name,
                is_sample,
                SAMPLE_DAILY_NEURONS if is_sample else DAILY_NEURONS,
                retention_days,
            ),
        )
        if owner is not None:
            await connection.execute(
                "INSERT INTO app.memberships (workspace_id, user_id, role)"
                " VALUES (%s, %s, 'owner')",
                (id, owner),
            )
    return id


async def create_own(
    connection: AsyncConnection, name: str, user_id: str, request_id: str
) -> Workspace | None:
    """One for each person. None if they own one already, whoever made it."""
    async with connection.transaction():
        # So of two requests at the same moment, the second finds what the first one made.
        await connection.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended('own case ' || %s, 0))", (user_id,)
        )
        owned = await connection.execute(
            "SELECT 1 FROM app.memberships m JOIN app.workspaces w ON w.id = m.workspace_id"
            " WHERE m.user_id = %s AND m.role = 'owner' AND NOT w.is_sample LIMIT 1",
            (user_id,),
        )
        if await owned.fetchone():
            return None
        id = await create_workspace(
            connection, name, is_sample=False, owner=user_id, retention_days=KEEP_DAYS
        )
        await add_audit(connection, id, user_id, "create", id, "done", request_id)
        return await find_workspace(connection, id, user_id, is_visitor=False)


async def count_all_characters(connection: AsyncConnection) -> int:
    """Of the documents in every case but the samples.

    Until the transaction ends, others who count have to wait. So two documents that are saved at
    the same moment can't both take the last room.
    """
    await connection.execute("SELECT pg_advisory_xact_lock(hashtextextended('room', 0))")
    found = await connection.execute(
        "SELECT coalesce(sum(d.char_count), 0) FROM app.current_documents d"
        " JOIN app.workspaces w ON w.id = d.workspace_id WHERE NOT w.is_sample"
    )
    row = await found.fetchone()
    return int(row[0]) if row else 0


async def is_sample(connection: AsyncConnection, id: str) -> bool:
    found = await connection.execute(
        "SELECT 1 FROM app.workspaces WHERE id = %s AND is_sample", (id,)
    )
    return await found.fetchone() is not None


async def set_hub(connection: AsyncConnection, id: str, *, enabled: bool) -> bool:
    """False if there is no such workspace."""
    changed = await connection.execute(
        "UPDATE app.workspaces SET hub_enabled = %s WHERE id = %s", (enabled, id)
    )
    return changed.rowcount == 1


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
            w.retention_days, w.answer_retention_days, w.hub_enabled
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


def hash_token(token: str) -> bytes:
    """Only this is kept. A plain hash is enough, because a token is 32 random bytes."""
    return hashlib.sha256(token.encode()).digest()


async def accept_invite(
    connection: AsyncConnection, token: str, user_id: str, request_id: str
) -> Workspace | None:
    """Lets this person in, once. None if the token is used, expired or unknown.

    Not for visitors. Members just get their workspace, and the invite stays unused.
    """
    async with connection.transaction():
        # Locked, so of two people at the same moment, the second finds it used.
        found = await connection.execute(
            "SELECT id, workspace_id, role, used_at IS NULL AND expires_at > now()"
            " FROM app.invites WHERE token_hash = %s FOR UPDATE",
            (hash_token(token),),
        )
        invite = await found.fetchone()
        if invite is None:
            return None
        id, workspace_id, role, is_open = invite
        joined = False
        if is_open:
            # Does nothing for a member, or if this person is joining with another link right now.
            added = await connection.execute(
                "INSERT INTO app.memberships (workspace_id, user_id, role) VALUES (%s, %s, %s)"
                " ON CONFLICT DO NOTHING",
                (workspace_id, user_id, role),
            )
            joined = added.rowcount == 1
        if joined:
            await connection.execute("UPDATE app.invites SET used_at = now() WHERE id = %s", (id,))
            await add_audit(
                connection, workspace_id, user_id, "accept_invite", id, "done", request_id
            )
        else:
            member = await connection.execute(
                "SELECT 1 FROM app.memberships WHERE workspace_id = %s AND user_id = %s",
                (workspace_id, user_id),
            )
            if await member.fetchone() is None:
                await add_audit(
                    connection, workspace_id, user_id, "accept_invite", id, "refused", request_id
                )
                return None
        return await find_workspace(connection, workspace_id, user_id, is_visitor=False)
