"""Creating workspaces. Only the command line does this."""

from psycopg import AsyncConnection

from casedesk.core.ids import new_id

# How much of the day's free model allowance one workspace may use.
DAILY_NEURONS = 2000
SAMPLE_DAILY_NEURONS = 5000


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
