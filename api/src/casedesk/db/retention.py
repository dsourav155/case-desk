"""Deletes what has expired. It is hidden from every read before that, so being late does no harm."""

import asyncio
import logging

from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from casedesk.core.ids import new_id
from casedesk.db.audit import add_audit
from casedesk.db.repo import for_workspace

ACTOR = "retention"
EVERY = 3600.0  # seconds
BATCH = 500  # answers in one transaction

log = logging.getLogger(__name__)


async def delete_expired_documents(connection: AsyncConnection, request_id: str) -> int:
    """In every workspace, each with everything made from it."""
    found = await connection.execute(
        "SELECT workspace_id, id FROM app.documents"
        " EXCEPT SELECT workspace_id, id FROM app.current_documents ORDER BY id"
    )
    deleted = 0
    for workspace_id, id in await found.fetchall():
        async with connection.transaction():
            repo = for_workspace(connection, workspace_id)
            if await repo.delete_document(id, expired_only=True):
                await add_audit(connection, workspace_id, ACTOR, "delete", id, "done", request_id)
                deleted += 1
    return deleted


async def _delete_expired_answers(connection: AsyncConnection, request_id: str) -> int:
    """Up to one batch, taken in the same order as when a document is deleted."""
    async with connection.transaction():
        deleted = await connection.execute(
            # An array, because the database may run a plain subquery, and its limit, repeatedly.
            "WITH deleted AS (DELETE FROM app.answers WHERE id = ANY(ARRAY("
            "  SELECT a.id FROM app.answers a"
            "  WHERE NOT EXISTS (SELECT FROM app.current_answers c WHERE c.id = a.id)"
            "  ORDER BY a.id LIMIT %s FOR UPDATE)) RETURNING workspace_id)"
            " SELECT workspace_id, count(*) FROM deleted GROUP BY workspace_id",
            (BATCH,),
        )
        total = 0
        for workspace_id, count in await deleted.fetchall():
            await add_audit(
                connection, workspace_id, ACTOR, "expire_answers", workspace_id, "done", request_id
            )
            total += count
    return total


async def clean_up(pool: AsyncConnectionPool[AsyncConnection]) -> None:
    run = new_id()
    async with pool.connection() as connection:
        documents = await delete_expired_documents(connection, run)
        answers = 0
        while count := await _delete_expired_answers(connection, run):
            answers += count
    if documents or answers:
        log.info("retention", extra={"result": f"documents:{documents} answers:{answers}"})


async def keep_clean(pool: AsyncConnectionPool[AsyncConnection]) -> None:
    """Now and then every hour, until cancelled."""
    while True:
        try:
            await clean_up(pool)
        except Exception:
            log.exception("retention_failed")
        await asyncio.sleep(EVERY)
