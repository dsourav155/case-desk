"""The log of who did what. It holds ids and outcomes only, and rows can't be changed."""

from psycopg import AsyncConnection


async def add_audit(
    connection: AsyncConnection,
    workspace_id: str,
    actor: str,
    action: str,
    target: str,
    result: str,
    request_id: str,
) -> None:
    """Call it inside the action's own transaction, so neither is saved without the other.

    A question has no single transaction, so its row is saved before anything is read.
    """
    await connection.execute(
        "INSERT INTO app.audit_log (workspace_id, actor, action, target, result, request_id)"
        " VALUES (%s, %s, %s, %s, %s, %s)",
        (workspace_id, actor, action, target, result, request_id),
    )
