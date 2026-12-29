import asyncio
import io
import json
import logging
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from math import cos, sin

import pytest

from casedesk.db.pool import open_pool
from casedesk.db.repo import NewDocument, NewPassage, Page, for_workspace
from casedesk.db.search import Pool, Results, search
from casedesk.llm.client import ModelBusy, ModelError, Usage
from casedesk.log import setup_logging

QUESTION = "wet runway"


def at(angle: float) -> list[float]:
    """The larger the angle (0 to 3), the further from the question."""
    return [cos(angle), sin(angle)] + [0.0] * 1022


class Embedder:
    def __init__(self, error: Exception | None = None, seconds: float = 0) -> None:
        self._error, self._seconds = error, seconds
        self.asked: list[list[str]] = []

    async def embed(self, texts: Sequence[str]) -> tuple[list[list[float]], Usage]:
        self.asked.append(list(texts))
        await asyncio.sleep(self._seconds)
        if self._error:
            raise self._error
        return [at(0) for _ in texts], Usage(1)


@pytest.fixture
async def pool(address: Callable[[str], str]) -> AsyncIterator[Pool]:
    async with open_pool(address("api")) as pool:
        yield pool
        async with pool.connection() as connection:
            await connection.execute("DELETE FROM app.workspaces")


@pytest.fixture
def logged() -> Iterator[io.StringIO]:
    root = logging.getLogger()
    before = root.handlers[:], root.level
    stream = io.StringIO()
    setup_logging("info", stream)
    yield stream
    root.handlers[:], root.level = before


async def add(pool: Pool, name: str, *passages: tuple[str, float], workspace: str = "w") -> None:
    """A ready document with a passage for each text and angle, named like d0, d1."""
    async with pool.connection() as connection:
        await connection.execute(
            "INSERT INTO app.workspaces (id, name) VALUES (%s, 'W') ON CONFLICT DO NOTHING",
            (workspace,),
        )
        repo = for_workspace(connection, workspace)
        file = name.encode().ljust(32)
        document = NewDocument(name, name, None, file, "text/plain", 9, "u")
        assert await repo.add_document(document, [Page(1, 0, "Some text")])
        new = [
            NewPassage(f"{name}{number}", number, 1, number, number + 4, text, at(angle))
            for number, (text, angle) in enumerate(passages)
        ]
        assert await repo.save_passages(name, 0, new)


def ids(results: Results) -> list[str]:
    return [passage.id for passage in results.passages]


async def test_both_lists_are_merged(pool: Pool) -> None:
    await add(pool, "d", ("dry lights", 0.1), ("a wet runway", 0.2), ("runway", 3), ("snow", 0.3))
    results = await search(pool, Embedder(), "w", QUESTION)
    # By meaning: d0, d1, d3, d2. By words: d1, d2.
    # Meaning counts double.
    # d1: 2/62 + 1/61 = 0.048651    d2: 2/64 + 1/62 = 0.047379    d0: 2/61    d3: 2/63
    assert ids(results) == ["d1", "d2", "d0", "d3"]
    assert [passage.score for passage in results.passages] == pytest.approx(
        [0.048651, 0.047379, 0.032787, 0.031746], abs=0.000001
    )
    assert not results.degraded


async def test_a_result_says_where_it_is(pool: Pool) -> None:
    await add(pool, "d", ("dry", 3), ("wet runway", 0))
    found = (await search(pool, Embedder(), "w", QUESTION)).passages[0]
    assert (found.id, found.document_id, found.page) == ("d1", "d", 1)
    assert (found.start_offset, found.end_offset, found.text) == (1, 5, "wet runway")


async def test_the_question_is_embedded_once_and_unchanged(pool: Pool) -> None:
    await add(pool, "d", ("wet runway", 0))
    embedder = Embedder()
    await search(pool, embedder, "w", "Was the  RUNWAY wet?")
    assert embedder.asked == [["Was the  RUNWAY wet?"]]


async def test_ten_results_from_the_best_fifty_of_each(pool: Pool) -> None:
    # The nearest 50 by meaning don't have the words. The passage with the words is number 51.
    far = [(f"lights {number}", 0.01 * number) for number in range(50)]
    await add(pool, "d", *far, ("wet runway", 2))
    assert len((await search(pool, Embedder(), "w", QUESTION)).passages) == 10
    assert len((await search(pool, Embedder(), "w", QUESTION, limit=3)).passages) == 3
    everything = (await search(pool, Embedder(), "w", QUESTION, limit=100)).passages
    assert len(everything) == 51
    # Only from the word list, so 1/61. The last one by meaning gets 2/110, which is more.
    assert everything[-1].id == "d50"
    assert everything[-1].score == pytest.approx(1 / 61)


@pytest.mark.parametrize("error", [ModelError(), ModelBusy()])
async def test_words_alone_when_the_model_fails(
    pool: Pool, logged: io.StringIO, error: ModelError
) -> None:
    await add(pool, "d", ("dry lights", 0), ("a wet runway", 1), ("runway", 2))
    results = await search(pool, Embedder(error), "w", QUESTION)
    assert ids(results) == ["d1", "d2"]
    assert results.degraded
    [line] = logged.getvalue().splitlines()
    assert json.loads(line)["event"] == "search_without_meaning"
    assert json.loads(line)["workspace_id"] == "w"
    assert "runway" not in line


async def test_words_alone_when_the_model_is_slow(pool: Pool) -> None:
    await add(pool, "d", ("dry lights", 0), ("a wet runway", 1))
    async with asyncio.timeout(2):
        results = await search(pool, Embedder(seconds=60), "w", QUESTION, seconds=0.05)
    assert ids(results) == ["d1"]
    assert results.degraded


async def test_our_own_mistakes_are_not_hidden(pool: Pool) -> None:
    await add(pool, "d", ("wet runway", 0))
    with pytest.raises(ZeroDivisionError):
        await search(pool, Embedder(ZeroDivisionError()), "w", QUESTION)


async def test_no_connection_is_held_while_the_model_thinks(pool: Pool) -> None:
    await add(pool, "d", ("wet runway", 0))
    tasks = [
        asyncio.create_task(search(pool, Embedder(seconds=0.5), "w", QUESTION)) for _ in range(5)
    ]
    await asyncio.sleep(0.2)
    async with asyncio.timeout(0.2), pool.connection() as connection:  # the pool has only 5
        await connection.execute("SELECT 1")
    assert [ids(results) for results in await asyncio.gather(*tasks)] == [["d0"]] * 5


@pytest.mark.parametrize("error", [None, ModelError()])
async def test_only_its_own_workspace(pool: Pool, error: Exception | None) -> None:
    await add(pool, "d", ("wet runway", 0))
    await add(pool, "x", ("wet runway", 0), workspace="other")
    assert ids(await search(pool, Embedder(error), "w", QUESTION)) == ["d0"]
    assert ids(await search(pool, Embedder(error), "other", QUESTION)) == ["x0"]
    nothing = await search(pool, Embedder(error), "nowhere", QUESTION)
    assert nothing == Results([], degraded=error is not None)


async def test_no_shared_words(pool: Pool) -> None:
    await add(pool, "d", ("snow", 0.5), ("ice", 0.1))
    results = await search(pool, Embedder(), "w", QUESTION)
    assert ids(results) == ["d1", "d0"]
    assert not results.degraded
