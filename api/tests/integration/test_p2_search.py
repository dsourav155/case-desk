from collections.abc import AsyncIterator, Callable
from math import cos, sin

import psycopg
import pytest

from casedesk.db.repo import NewDocument, NewPassage, Page, for_workspace


def at(angle: float) -> list[float]:
    """The larger the angle (0 to 3), the further from at(0)."""
    return [cos(angle), sin(angle)] + [0.0] * 1022


QUESTION = at(0)


@pytest.fixture
async def db(address: Callable[[str], str]) -> AsyncIterator[psycopg.AsyncConnection]:
    async with (
        await psycopg.AsyncConnection.connect(address("api"), autocommit=True) as connection,
        connection.transaction(force_rollback=True),
    ):
        yield connection


async def add(
    db: psycopg.AsyncConnection, name: str, *vectors: list[float] | None, workspace: str = "w"
) -> None:
    """A ready document with one passage per vector, named like d0, d1."""
    await db.execute(
        "INSERT INTO app.workspaces (id, name) VALUES (%s, 'W') ON CONFLICT DO NOTHING",
        (workspace,),
    )
    repo = for_workspace(db, workspace)
    file = name.encode().ljust(32)
    document = NewDocument(name, name, None, file, "text/plain", 9, "u")
    assert await repo.add_document(document, [Page(1, 0, "Some text")])
    passages = [
        NewPassage(f"{name}{number}", number, 1, number, number + 4, f"text {number}", vector)
        for number, vector in enumerate(vectors)
    ]
    assert await repo.save_passages(name, 0, passages)


async def search(db: psycopg.AsyncConnection, workspace: str = "w", limit: int = 50) -> list[str]:
    found = await for_workspace(db, workspace).search_by_meaning(QUESTION, limit)
    return [passage.id for passage in found]


async def test_nearest_first(db: psycopg.AsyncConnection) -> None:
    await add(db, "d", at(1.5), at(0.1), at(3))
    await add(db, "e", at(0.5))
    assert await search(db) == ["d1", "e0", "d0", "d2"]
    assert await search(db, limit=2) == ["d1", "e0"]


async def test_a_result_says_where_it_is(db: psycopg.AsyncConnection) -> None:
    await add(db, "d", at(1), at(0))
    [first] = await for_workspace(db, "w").search_by_meaning(QUESTION, 1)
    assert (first.id, first.document_id, first.page) == ("d1", "d", 1)
    assert (first.start_offset, first.end_offset, first.text) == (1, 5, "text 1")


async def test_only_the_direction_counts(db: psycopg.AsyncConnection) -> None:
    await add(db, "d", [x * 100 for x in at(1)], at(2), [x / 100 for x in at(0.5)])
    assert await search(db) == ["d2", "d0", "d1"]


async def test_equal_passages_always_come_in_the_same_order(db: psycopg.AsyncConnection) -> None:
    await add(db, "z", *[at(1)] * 12)
    await add(db, "a", at(1))
    assert await search(db) == sorted(["a0", *(f"z{n}" for n in range(12))])  # z10 before z2


async def test_passages_without_a_vector_are_left_out(db: psycopg.AsyncConnection) -> None:
    await add(db, "d", None, at(1))
    assert await search(db) == ["d1"]


@pytest.mark.parametrize(("status", "code"), [("processing", None), ("failed", "INTAKE_FAILED")])
async def test_documents_that_are_not_ready_are_left_out(
    db: psycopg.AsyncConnection, status: str, code: str | None
) -> None:
    await add(db, "d", at(0.1))
    await add(db, "ready", at(1))
    await db.execute(
        "UPDATE app.documents SET status = %s, error_code = %s WHERE id = 'd'", (status, code)
    )
    assert await search(db) == ["ready0"]


async def test_nothing_to_find(db: psycopg.AsyncConnection) -> None:
    assert await search(db) == []


async def index_scans(db: psycopg.AsyncConnection) -> int:
    row = await (
        await db.execute("SELECT pg_stat_get_xact_numscans('app.passages_embedding_idx'::regclass)")
    ).fetchone()
    assert row
    return int(row[0])


async def avoid_sorting(db: psycopg.AsyncConnection) -> None:
    """On so little data Postgres sorts anyway. This makes it prefer the vector index, if it may."""
    await db.execute("SET LOCAL enable_sort = off")
    await db.execute("SET LOCAL enable_seqscan = off")
    await db.execute("SET LOCAL enable_bitmapscan = off")


async def test_small_workspace_beside_a_huge_one(db: psycopg.AsyncConnection) -> None:
    """The vector index knows nothing of workspaces: here its first 900 hits are all b's."""
    await add(db, "b", *(at(0.0005 * n) for n in range(900)), workspace="big")
    await add(db, "s", *(at(1 + 0.01 * n) for n in range(60)), workspace="small")
    await avoid_sorting(db)
    before = await index_scans(db)
    assert await search(db, "small") == [f"s{n}" for n in range(50)]
    assert await search(db, "big") == [f"b{n}" for n in range(50)]
    assert await index_scans(db) == before  # every passage was compared, so none can be missed


async def test_many_identical_passages_hide_no_others(db: psycopg.AsyncConnection) -> None:
    """As when several workspaces hold the same file. The vector index loses others among them."""
    for n in range(6):
        await add(db, f"copy{n}", *(at(n / 10) for _ in range(40)), workspace="other")
    await add(db, "d", at(1.5), at(0.1), at(3), at(0.5))
    await avoid_sorting(db)
    assert await search(db) == ["d1", "d3", "d0", "d2"]
