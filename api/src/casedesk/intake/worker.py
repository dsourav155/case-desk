"""Turns saved documents into passages, in the background of the API process."""

import asyncio
import logging
from bisect import bisect_right
from contextlib import suppress

from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from casedesk.core.chunk import split
from casedesk.core.ids import new_id
from casedesk.db.jobs import Job, claim, seconds_until_next
from casedesk.db.repo import NewPassage, Page, for_workspace

log = logging.getLogger(__name__)

RETRY_SECONDS = 60.0


def make_passages(pages: list[Page]) -> list[NewPassage]:
    text = "\n".join(page.text for page in pages)
    starts = [page.start_offset for page in pages]
    return [
        NewPassage(
            id=new_id(),
            ordinal=ordinal,
            page=pages[bisect_right(starts, start) - 1].number,
            start_offset=start,
            end_offset=end,
            text=text[start:end],
        )
        for ordinal, (start, end) in enumerate(split(text))
    ]


class Worker:
    def __init__(self, pool: AsyncConnectionPool[AsyncConnection]) -> None:
        self._pool = pool
        self._wake = asyncio.Event()

    def wake(self) -> None:
        """Call after saving a document."""
        self._wake.set()

    async def run(self) -> None:
        """Works until cancelled. Sleeps while nothing is waiting, so the database can too."""
        while True:
            self._wake.clear()
            wait: float | None
            try:
                while await self.run_once():
                    pass
                async with self._pool.connection() as connection:
                    wait = await seconds_until_next(connection)
            except Exception:
                log.exception("intake_unavailable")
                wait = RETRY_SECONDS
            with suppress(TimeoutError):
                async with asyncio.timeout(wait):
                    await self._wake.wait()

    async def run_once(self) -> bool:
        """Handles one document. False if none is waiting."""
        async with self._pool.connection() as connection:
            job = await claim(connection)
        if job is None:
            return False
        try:
            await self._process(job)
        except Exception:
            # Tried again when the lease runs out, up to the limit.
            log.exception("intake_failed", extra={"workspace_id": job.workspace_id})
        return True

    async def _process(self, job: Job) -> None:
        async with self._pool.connection() as connection:
            pages = await for_workspace(connection, job.workspace_id).list_pages(job.document_id)
        passages = make_passages(pages)
        async with self._pool.connection() as connection:
            repo = for_workspace(connection, job.workspace_id)
            await repo.save_passages(job.document_id, job.attempt, passages)
