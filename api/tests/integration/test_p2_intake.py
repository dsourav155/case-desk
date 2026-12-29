import json
import subprocess
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from hashlib import sha256
from pathlib import Path
from typing import Any, LiteralString

import pytest
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from casedesk.db.jobs import Job, claim, renew
from casedesk.db.pool import open_pool
from casedesk.db.repo import NewDocument, Page, for_workspace
from casedesk.intake.worker import Worker
from casedesk.llm.client import ModelBusy, Usage
from casedesk.llm.fake import FakeEmbedder

type Pool = AsyncConnectionPool[AsyncConnection]

TEXT = " ".join(f"word{number}" for number in range(12_500))  # 70 passages


class Embedder(FakeEmbedder):
    """Notes the size of each batch, and first does what the test asks for."""

    def __init__(self, before: Callable[[int], Awaitable[None]] | None = None) -> None:
        self.batches: list[int] = []
        self.asked: list[str] = []
        self._before = before

    async def embed(self, texts: Sequence[str]) -> tuple[list[list[float]], Usage]:
        self.batches.append(len(texts))
        self.asked += texts
        if self._before:
            await self._before(len(self.batches))
        return await super().embed(texts)


@pytest.fixture
async def pool(address: Callable[[str], str]) -> AsyncIterator[Pool]:
    async with open_pool(address("api")) as pool:
        async with pool.connection() as db:
            await db.execute("INSERT INTO app.workspaces (id, name) VALUES ('w', 'W'), ('v', 'V')")
            document = NewDocument("d", "d", None, bytes(32), "text/plain", len(TEXT), "u")
            assert await for_workspace(db, "w").add_document(document, [Page(1, 0, TEXT)])
        yield pool
        async with pool.connection() as db:
            await db.execute("DELETE FROM app.workspaces")


async def ask(pool: Pool, query: LiteralString) -> list[Any]:
    async with pool.connection() as db:
        found = await db.execute(query)
        return await found.fetchall() if found.description else []


async def state(pool: Pool) -> tuple[Any, ...]:
    query: LiteralString = (
        "SELECT status, attempts, (SELECT count(*) FROM app.passages) FROM app.documents"
    )
    return tuple((await ask(pool, query))[0])


async def test_every_passage_gets_its_own_vector(pool: Pool) -> None:
    embedder = Embedder()
    assert await Worker(pool, embedder).run_once()
    assert embedder.batches == [32, 32, 6]
    assert await state(pool) == ("ready", 1, 70)
    rows = await ask(pool, "SELECT text, embedding::text FROM app.passages ORDER BY ordinal")
    expected, _ = await FakeEmbedder().embed([f"d\n\n{text}" for text, _ in rows])
    for (_, stored), vector in zip(rows, expected, strict=True):
        assert json.loads(stored) == pytest.approx(vector, abs=1e-6)


async def test_the_title_is_in_front_only_for_the_model(pool: Pool) -> None:
    await ask(pool, "UPDATE app.documents SET name = 'Zanzibar report'")
    embedder = Embedder()
    assert await Worker(pool, embedder).run_once()
    rows = await ask(
        pool, "SELECT text, start_offset, end_offset FROM app.passages ORDER BY ordinal"
    )
    assert embedder.asked == [f"Zanzibar report\n\n{text}" for text, _, _ in rows]
    assert all(text == TEXT[start:end] for text, start, end in rows)
    assert await ask(pool, "SELECT 1 FROM app.passage_terms WHERE term LIKE 'zanzibar%'") == []


async def test_the_lease_is_renewed_before_each_batch(pool: Pool) -> None:
    left: list[float] = []

    async def almost_over(_: int) -> None:
        rows = await ask(
            pool, "SELECT extract(epoch FROM lease_until - now())::float8 FROM app.documents"
        )
        left.append(rows[0][0])
        await ask(pool, "UPDATE app.documents SET lease_until = now() + interval '1 second'")

    assert await Worker(pool, Embedder(almost_over)).run_once()
    assert len(left) == 3
    assert all(290 < seconds <= 300 for seconds in left)


async def test_worker_that_lost_its_document_stops_asking_the_model(pool: Pool) -> None:
    async def taken_over(batch: int) -> None:
        if batch == 1:
            await ask(pool, "UPDATE app.documents SET lease_until = now() - interval '1 second'")
            async with pool.connection() as db:
                assert await claim(db)

    embedder = Embedder(taken_over)
    assert await Worker(pool, embedder).run_once()
    assert embedder.batches == [32]
    assert await state(pool) == ("processing", 2, 0)


async def test_deleted_document_stops_the_work(pool: Pool) -> None:
    async def deleted(_: int) -> None:
        await ask(pool, "DELETE FROM app.documents")

    embedder = Embedder(deleted)
    assert await Worker(pool, embedder).run_once()
    assert embedder.batches == [32]


async def test_failure_halfway_leaves_nothing_and_is_tried_again(
    pool: Pool, caplog: pytest.LogCaptureFixture
) -> None:
    async def busy(batch: int) -> None:
        if batch == 2:
            raise ModelBusy

    embedder = Embedder(busy)
    worker = Worker(pool, embedder)
    assert await worker.run_once()
    assert await state(pool) == ("processing", 1, 0)
    assert [record.message for record in caplog.records] == ["intake_failed"]
    await ask(pool, "UPDATE app.documents SET lease_until = now() - interval '1 second'")
    assert await worker.run_once()
    assert await state(pool) == ("ready", 2, 70)


async def test_no_connection_is_held_while_the_model_works(address: Callable[[str], str]) -> None:
    async with open_pool(address("api")) as pool:
        async with pool.connection() as db:
            await db.execute("INSERT INTO app.workspaces (id, name) VALUES ('p', 'P')")
            document = NewDocument("p", "p", None, bytes(32), "text/plain", len(TEXT), "u")
            await for_workspace(db, "p").add_document(document, [Page(1, 0, TEXT)])
        in_use: list[int] = []

        async def look(_: int) -> None:
            stats = pool.get_stats()
            in_use.append(stats["pool_size"] - stats["pool_available"])

        try:
            assert await Worker(pool, Embedder(look)).run_once()
        finally:
            await ask(pool, "DELETE FROM app.workspaces WHERE id = 'p'")
    assert in_use == [0, 0, 0]


async def test_only_the_holder_can_renew(pool: Pool) -> None:
    async with pool.connection() as db:
        job = await claim(db)
        assert job
        assert await renew(db, job)
        assert not await renew(db, Job(job.document_id, job.workspace_id, job.attempt + 1))
        assert not await renew(db, Job(job.document_id, "v", job.attempt))
        await db.execute("UPDATE app.documents SET status = 'ready', lease_until = NULL")
        assert not await renew(db, job)


def load(address: Callable[[str], str], folder: Path, **env: str) -> Any:
    data = TEXT.encode()
    (folder / "a.txt").write_bytes(data)
    listed = {"file": "a.txt", "name": "A", "source_url": "https://example.com/a"}
    listed["sha256"] = sha256(data).hexdigest()
    (folder / "manifest.json").write_text(json.dumps({"credit": "x", "documents": [listed]}))
    return subprocess.run(  # noqa: S603
        [sys.executable, "-m", "casedesk.cli", "ingest", str(folder), "--workspace", "v"],
        env={"DATABASE_URL": address("api"), **env},
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )


async def test_the_command_saves_vectors(
    pool: Pool, address: Callable[[str], str], tmp_path: Path
) -> None:
    await ask(pool, "DELETE FROM app.documents")
    done = load(address, tmp_path)
    assert done.returncode == 0, done.stderr
    assert await ask(pool, "SELECT count(*), count(embedding) FROM app.passages") == [(70, 70)]
