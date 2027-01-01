"""The queue of documents to process. The only queries that look across workspaces."""

from dataclasses import dataclass

from psycopg import AsyncConnection
from psycopg.rows import class_row

MAX_ATTEMPTS = 5


@dataclass(frozen=True, slots=True)
class Job:
    document_id: str
    workspace_id: str
    attempt: int


async def claim(connection: AsyncConnection) -> Job | None:
    """Takes the oldest waiting document for five minutes. Two workers never get the same one.

    If a worker dies, its document is free again when the time is up.
    """
    await connection.execute(
        "UPDATE app.documents SET status = 'failed', error_code = 'INTAKE_FAILED',"
        " lease_until = NULL"
        " WHERE status = 'processing' AND attempts >= %s AND lease_until < now()",
        (MAX_ATTEMPTS,),
    )
    async with connection.cursor(row_factory=class_row(Job)) as cursor:
        await cursor.execute(
            "UPDATE app.documents"
            " SET lease_until = now() + interval '5 minutes', attempts = attempts + 1,"
            " error_code = NULL"
            " WHERE id = (SELECT id FROM app.documents"
            "   WHERE status = 'processing' AND (lease_until IS NULL OR lease_until < now())"
            "   ORDER BY created_at, id FOR UPDATE SKIP LOCKED LIMIT 1)"
            " RETURNING id AS document_id, workspace_id, attempts AS attempt"
        )
        return await cursor.fetchone()


async def renew(connection: AsyncConnection, job: Job) -> bool:
    """Another five minutes. False if the document is gone or someone else has it now."""
    renewed = await connection.execute(
        "UPDATE app.documents SET lease_until = now() + interval '5 minutes'"
        " WHERE workspace_id = %s AND id = %s AND status = 'processing' AND attempts = %s",
        (job.workspace_id, job.document_id, job.attempt),
    )
    return renewed.rowcount == 1


async def postpone(connection: AsyncConnection, job: Job, seconds: int) -> None:
    """Leaves the document until the day's allowance is back. This doesn't count as a try."""
    await connection.execute(
        "UPDATE app.documents SET attempts = attempts - 1, error_code = 'BUDGET_EXCEEDED',"
        " lease_until = now() + make_interval(secs => %s)"
        " WHERE workspace_id = %s AND id = %s AND status = 'processing' AND attempts = %s",
        (seconds, job.workspace_id, job.document_id, job.attempt),
    )


async def seconds_until_next(connection: AsyncConnection) -> float | None:
    """How long until a document can be taken. None if nothing is waiting."""
    found = await connection.execute(
        "SELECT extract(epoch FROM min(coalesce(lease_until, now())) - now())::float8"
        " FROM app.documents WHERE status = 'processing'"
    )
    row = await found.fetchone()
    return None if row is None or row[0] is None else max(0.0, row[0])
