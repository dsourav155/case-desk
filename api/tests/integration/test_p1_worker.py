import asyncio
import signal
import sys
from collections.abc import AsyncIterator, Callable
from typing import Any, LiteralString

import psycopg
import pytest
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from casedesk.db.jobs import MAX_ATTEMPTS, Job, claim, seconds_until_next
from casedesk.db.pool import open_pool
from casedesk.db.repo import NewDocument, Page, Repo, for_workspace
from casedesk.intake.worker import Worker

type Pool = AsyncConnectionPool[AsyncConnection]

# Three pages, 600 words. The second page is empty.
PAGES = ["\n".join(f"p{page}w{word}" for word in range(300)) for page in (1, 3)]
PAGES.insert(1, "")
TEXT = "\n".join(PAGES)


@pytest.fixture
async def pool(address: Callable[[str], str]) -> AsyncIterator[Pool]:
    async with open_pool(address("api")) as pool:
        async with pool.connection() as db:
            await db.execute("INSERT INTO app.workspaces (id, name) VALUES ('w', 'W')")
        yield pool
        async with pool.connection() as db:
            await db.execute("DELETE FROM app.workspaces WHERE id = 'w'")


async def add(pool: Pool, name: str) -> None:
    pages, start = [], 0
    for number, text in enumerate(PAGES, 1):
        pages.append(Page(number, start, text))
        start += len(text) + 1
    file = name.encode().ljust(32)
    document = NewDocument(name, name, None, file, "text/plain", len(TEXT), "u")
    async with pool.connection() as db:
        assert await for_workspace(db, "w").add_document(document, pages)


async def ask(pool: Pool, query: LiteralString, *values: object) -> list[Any]:
    async with pool.connection() as db:
        found = await db.execute(query, values)
        return await found.fetchall() if found.description else []


async def state(pool: Pool, name: str = "d") -> tuple[str, str | None, int, int]:
    """Status, error code, attempts and number of passages."""
    query = (
        "SELECT status, error_code, attempts, (SELECT count(*) FROM app.passages"
        " WHERE document_id = d.id) FROM app.documents d WHERE id = %s"
    )
    row: tuple[str, str | None, int, int] = (await ask(pool, query, name))[0]
    return row


async def version(pool: Pool) -> int:
    rows = await ask(pool, "SELECT content_version FROM app.workspaces WHERE id = 'w'")
    return int(rows[0][0])


async def let_leases_run_out(pool: Pool) -> None:
    await ask(pool, "UPDATE app.documents SET lease_until = now() - interval '1 second'")


async def test_document_becomes_ready_with_passages_that_match_its_text(pool: Pool) -> None:
    await add(pool, "d")
    assert await Worker(pool).run_once()
    assert await state(pool) == ("ready", None, 1, 4)
    assert await version(pool) == 1
    passages = await ask(
        pool,
        "SELECT ordinal, page, start_offset, end_offset, text, workspace_id"
        " FROM app.passages ORDER BY ordinal",
    )
    assert [passage[0] for passage in passages] == [0, 1, 2, 3]
    for _, page, start, end, text, workspace in passages:
        assert TEXT[start:end] == text
        assert text.startswith(f"p{page}w")  # the page where it starts
        assert workspace == "w"
    assert [passage[1] for passage in passages] == [1, 1, 3, 3]
    assert not await Worker(pool).run_once()


async def test_oldest_document_goes_first(pool: Pool) -> None:
    for name in ("z", "a"):
        await add(pool, name)
    async with pool.connection() as db:
        jobs = [await claim(db) for _ in range(3)]
    assert [job and job.document_id for job in jobs] == ["z", "a", None]


async def test_two_workers_never_take_the_same_document(pool: Pool) -> None:
    for number in range(6):
        await add(pool, f"d{number}")

    async def take() -> Job | None:
        async with pool.connection() as db:
            return await claim(db)

    jobs = await asyncio.gather(*(take() for _ in range(10)))
    assert sorted(job.document_id for job in jobs if job) == [f"d{n}" for n in range(6)]


async def test_a_document_being_taken_does_not_hold_up_the_next(pool: Pool) -> None:
    for name in ("first", "second"):
        await add(pool, name)
    async with pool.connection() as slow, slow.transaction():
        first = await claim(slow)
        async with pool.connection() as db, asyncio.timeout(1):
            second = await claim(db)
    assert first
    assert second
    assert (first.document_id, second.document_id) == ("first", "second")


async def test_worker_killed_halfway_leaves_nothing_and_the_work_is_done_later(
    pool: Pool, address: Callable[[str], str], connect: Callable[[str], psycopg.Connection]
) -> None:
    await add(pool, "d")
    code = (
        "import asyncio, sys\n"
        "from casedesk.db.pool import open_pool\n"
        "from casedesk.intake.worker import Worker\n"
        "async def main():\n"
        "    async with open_pool(sys.argv[1]) as pool: await Worker(pool).run_once()\n"
        "asyncio.run(main())"
    )
    blocker = connect("migrator")
    with blocker.transaction():
        # The last thing a worker writes is the workspace, so it stops there with all passages
        # written but not yet committed.
        blocker.execute("SELECT 1 FROM app.workspaces WHERE id = 'w' FOR UPDATE")
        child = await asyncio.create_subprocess_exec(sys.executable, "-c", code, address("api"))
        waiting = (
            "SELECT count(*) FROM pg_stat_activity"
            " WHERE wait_event_type = 'Lock' AND datname = current_database()"
        )
        async with asyncio.timeout(4):
            while await ask(pool, waiting) == [(0,)]:  # noqa: ASYNC110
                await asyncio.sleep(0.02)
        child.send_signal(signal.SIGKILL)
        await child.wait()
    async with asyncio.timeout(4):
        while await ask(pool, waiting) != [(0,)]:  # noqa: ASYNC110
            await asyncio.sleep(0.02)

    assert await state(pool) == ("processing", None, 1, 0)
    assert not await Worker(pool).run_once()  # still leased to the dead worker
    await let_leases_run_out(pool)
    assert await Worker(pool).run_once()
    assert await state(pool) == ("ready", None, 2, 4)
    assert await version(pool) == 1


async def test_document_deleted_meanwhile_leaves_nothing(
    pool: Pool, monkeypatch: pytest.MonkeyPatch
) -> None:
    await add(pool, "d")
    save = Repo.save_passages

    async def delete_first(self: Repo, *args: Any) -> bool:
        await ask(pool, "DELETE FROM app.documents")
        return await save(self, *args)

    monkeypatch.setattr(Repo, "save_passages", delete_first)
    assert await Worker(pool).run_once()
    assert await ask(pool, "SELECT 1 FROM app.passages") == []
    assert await version(pool) == 0


async def test_worker_that_lost_its_lease_cannot_save(
    pool: Pool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A slow worker comes back after another one took over. Only the second may save."""
    await add(pool, "d")
    save = Repo.save_passages
    others = 0

    async def too_slow(self: Repo, *args: Any) -> bool:
        nonlocal others
        others += 1
        if others == 1:
            await let_leases_run_out(pool)
            async with pool.connection() as db:
                assert await claim(db)
        return await save(self, *args)

    monkeypatch.setattr(Repo, "save_passages", too_slow)
    assert await Worker(pool).run_once()
    assert await state(pool) == ("processing", None, 2, 0)
    assert await version(pool) == 0


async def test_document_that_keeps_failing_is_given_up(
    pool: Pool, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    await add(pool, "d")
    await add(pool, "good")
    save = Repo.save_passages

    async def broken(self: Repo, document_id: str, *args: Any) -> bool:
        if document_id == "d":
            raise RuntimeError("private text")
        return await save(self, document_id, *args)

    monkeypatch.setattr(Repo, "save_passages", broken)
    worker = Worker(pool)
    for attempt in range(1, MAX_ATTEMPTS + 1):
        while await worker.run_once():
            pass
        assert await state(pool) == ("processing", None, attempt, 0)
        await let_leases_run_out(pool)
    assert not await worker.run_once()
    assert await state(pool) == ("failed", "INTAKE_FAILED", MAX_ATTEMPTS, 0)
    assert (await state(pool, "good"))[0] == "ready"
    assert [record.message for record in caplog.records] == ["intake_failed"] * MAX_ATTEMPTS


async def test_time_until_the_next_job(pool: Pool) -> None:
    async def wait() -> float | None:
        async with pool.connection() as db:
            return await seconds_until_next(db)

    assert await wait() is None
    await add(pool, "d")
    assert await wait() == 0
    async with pool.connection() as db:
        await claim(db)
    seconds = await wait()
    assert seconds
    assert 290 < seconds <= 300


async def until_ready(pool: Pool, name: str) -> None:
    async with asyncio.timeout(4):
        while (await state(pool, name))[0] != "ready":  # noqa: ASYNC110
            await asyncio.sleep(0.02)


async def test_loop_works_at_startup_when_woken_and_when_a_lease_runs_out(pool: Pool) -> None:
    await add(pool, "waiting")
    await add(pool, "leased")
    await ask(
        pool,
        "UPDATE app.documents SET lease_until = now() + interval '1.5 seconds', attempts = 1"
        " WHERE id = 'leased'",
    )
    worker = Worker(pool)
    task = asyncio.create_task(worker.run())
    await until_ready(pool, "waiting")
    await add(pool, "new")
    worker.wake()
    await until_ready(pool, "new")
    assert (await state(pool, "leased"))[0] == "processing"
    await until_ready(pool, "leased")
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_loop_survives_a_database_that_is_down(
    pool: Pool, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from casedesk.intake import worker as module

    monkeypatch.setattr(module, "RETRY_SECONDS", 0.05)
    async with open_pool("postgresql://api:api@127.0.0.1:1/none", timeout=0.05) as down:
        worker = Worker(down)
        task = asyncio.create_task(worker.run())
        async with asyncio.timeout(4):
            while not any(r.message == "intake_unavailable" for r in caplog.records):  # noqa: ASYNC110
                await asyncio.sleep(0.02)
        assert not task.done()
        await add(pool, "d")
        worker._pool = pool
        await until_ready(pool, "d")
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
