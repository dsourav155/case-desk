"""Word search: rare words count more, repeats count less and less, long passages are evened out."""

import random
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path

import bm25s
import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql
from psycopg.conninfo import make_conninfo

from casedesk.db.repo import NewDocument, NewPassage, Page, for_workspace

PYPROJECT = Path(__file__).parents[2] / "pyproject.toml"


@pytest.fixture
async def db(address: Callable[[str], str]) -> AsyncIterator[psycopg.AsyncConnection]:
    async with (
        await psycopg.AsyncConnection.connect(address("api"), autocommit=True) as connection,
        connection.transaction(force_rollback=True),
    ):
        yield connection


async def add(
    db: psycopg.AsyncConnection, name: str, *texts: str, workspace: str = "w", ready: bool = True
) -> None:
    """A document with one passage per text, named like d0, d1."""
    await db.execute(
        "INSERT INTO app.workspaces (id, name) VALUES (%s, 'W') ON CONFLICT DO NOTHING",
        (workspace,),
    )
    repo = for_workspace(db, workspace)
    file = name.encode().ljust(32)
    document = NewDocument(name, name, None, file, "text/plain", 9, "u")
    assert await repo.add_document(document, [Page(1, 0, "Some text")])
    passages = [
        NewPassage(f"{name}{number}", number, 1, number, number + 4, text)
        for number, text in enumerate(texts)
    ]
    assert await repo.save_passages(name, 0, passages)
    if not ready:
        await db.execute("UPDATE app.documents SET status = 'processing' WHERE id = %s", (name,))


async def scores(
    db: psycopg.AsyncConnection, question: str, workspace: str = "w", limit: int = 50
) -> dict[str, float]:
    """In the order found, best first."""
    found = await for_workspace(db, workspace).search_by_words(question, limit)
    return {passage.id: passage.score for passage in found}


async def test_scores_worked_out_by_hand(db: psycopg.AsyncConnection) -> None:
    await add(db, "d", "engine engine fire", "engine smoke lake night", "lake night")
    # 3 passages of 3, 4 and 2 words, so 3 on average. k1 = 1.2 and b = 0.75.
    # Worth of a word: ln(1 + (3 - n + 0.5) / (n + 0.5)), where n passages have it.
    #   engine, in 2: ln(1.6) = 0.47000       fire, in 1: ln(2.66667) = 0.98083
    # Share of that worth a passage gets: times / (times + 1.2 x (0.25 + 0.75 x length / 3)).
    #   d0: engine 2 / (2 + 1.2) = 0.625      fire 1 / (1 + 1.2) = 0.45455
    #   d1: engine 1 / (1 + 1.5) = 0.4
    # d0: 0.47000 x 0.625 + 0.98083 x 0.45455 = 0.73958      d1: 0.47000 x 0.4 = 0.18800
    found = await scores(db, "engine fire")
    assert list(found) == ["d0", "d1"]
    assert found == pytest.approx({"d0": 0.73958, "d1": 0.18800}, abs=0.00001)


async def test_same_scores_as_a_known_library(db: psycopg.AsyncConnection) -> None:
    draw = random.Random(7)  # noqa: S311
    words = ["lake", "ice", "wing", "flap", "pilot", "stall", "snow", "radar", "fuel", "gate"]
    passages = [draw.choices(words, range(1, 11), k=draw.randint(1, 40)) for _ in range(60)]
    # Two documents, to show that they are ranked as one collection.
    await add(db, "a", *(" ".join(passage) for passage in passages[:25]))
    await add(db, "b", *(" ".join(passage) for passage in passages[25:]))
    names = [f"a{number}" for number in range(25)] + [f"b{number}" for number in range(35)]
    library = bm25s.BM25(method="lucene", k1=1.2, b=0.75, dtype="float64")
    library.index(passages, show_progress=False)
    for size in (1, 2, 3, 5):
        question = draw.sample(words, size)
        expected = zip(names, library.get_scores(question).tolist(), strict=True)
        found = await scores(db, " ".join(question), limit=100)
        assert found == pytest.approx({name: score for name, score in expected if score})
        assert list(found.values()) == sorted(found.values(), reverse=True)


async def test_a_rare_word_beats_a_common_one(db: psycopg.AsyncConnection) -> None:
    await add(db, "d", "pilot lake", "seawall lake", "pilot ice", "pilot snow")
    assert next(iter(await scores(db, "pilot seawall"))) == "d1"


async def test_other_forms_of_a_word_and_capitals_match(db: psycopg.AsyncConnection) -> None:
    await add(db, "d", "Both ENGINES failed", "The runway was wet")
    assert list(await scores(db, "Why did the engine fail?")) == ["d0"]


async def test_one_matching_word_is_enough(db: psycopg.AsyncConnection) -> None:
    await add(db, "d", "The runway was wet", "Nothing here")
    assert list(await scores(db, "zebra runway unicorn")) == ["d0"]


async def test_equal_scores_are_ordered_by_id_and_the_limit_holds(
    db: psycopg.AsyncConnection,
) -> None:
    await add(db, "e", *["wet runway"] * 3)
    await add(db, "d", *["wet runway"] * 3)
    # Without sorting, Postgres groups the matches in no particular order.
    await db.execute("SET LOCAL enable_sort = off")
    assert list(await scores(db, "runway", limit=4)) == ["d0", "d1", "d2", "e0"]


async def test_a_result_says_where_it_is(db: psycopg.AsyncConnection) -> None:
    await add(db, "d", "Nothing", "wet runway")
    [found] = await for_workspace(db, "w").search_by_words("runway", 1)
    assert (found.id, found.document_id, found.page) == ("d1", "d", 1)
    assert (found.start_offset, found.end_offset, found.text) == (1, 5, "wet runway")


async def test_other_workspaces_change_nothing(db: psycopg.AsyncConnection) -> None:
    await add(db, "d", "wet runway", "dry runway lights")
    before = await scores(db, "wet runway")
    await add(db, "x", "wet wet wet", "a much longer text about something else", workspace="other")
    assert await scores(db, "wet runway") == before


async def test_only_ready_documents_are_found_or_counted(db: psycopg.AsyncConnection) -> None:
    await add(db, "d", "wet runway", "dry runway lights")
    before = await scores(db, "wet runway")
    await add(db, "x", "wet wet wet", "a much longer text about something else", ready=False)
    assert await scores(db, "wet runway") == before


async def test_deleted_documents_are_gone(db: psycopg.AsyncConnection) -> None:
    await add(db, "d", "wet runway")
    before = await scores(db, "wet runway")
    await add(db, "x", "wet lights")
    await db.execute("DELETE FROM app.documents WHERE id = 'x'")
    assert await scores(db, "wet runway") == before


@pytest.mark.parametrize(
    "question",
    [
        "",
        "   ",
        "the of and",
        "?!",
        "''",
        "'); DROP TABLE app.passages; --",
        "%s %(x)s",
        "a & !b |",
    ],
)
async def test_empty_or_odd_questions_are_harmless(
    db: psycopg.AsyncConnection, question: str
) -> None:
    await add(db, "d", "wet runway")
    assert await scores(db, question) == {}


async def test_symbols_around_a_word_do_not_hide_it(db: psycopg.AsyncConnection) -> None:
    await add(db, "d", "wet runway")
    assert list(await scores(db, "\"runway\" & !('wet' | <->:*) \\")) == ["d0"]


async def test_passage_without_words(db: psycopg.AsyncConnection) -> None:
    await add(db, "d", "the of and", "--- ???", "x" * 5000)
    assert await scores(db, "the runway") == {}
    await add(db, "e", "wet runway")
    assert list(await scores(db, "the runway")) == ["e0"]


@pytest.fixture
def old_database(address: Callable[[str], str], database: str) -> Iterator[str]:
    """A database as it was before passages had words. Returns the migrator's address."""
    name = sql.Identifier(f"{database}_old")
    admin = psycopg.connect(address("migrator"), autocommit=True)
    admin.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(name))
    admin.execute(sql.SQL("CREATE DATABASE {}").format(name))
    yield make_conninfo(address("migrator"), dbname=f"{database}_old")
    admin.execute(sql.SQL("DROP DATABASE {}").format(name))
    admin.close()


def test_documents_loaded_earlier_get_their_words(old_database: str) -> None:
    config = Config(toml_file=PYPROJECT)
    config.attributes["url"] = old_database
    command.upgrade(config, "0002")
    with psycopg.connect(old_database) as db:
        db.execute("INSERT INTO app.workspaces (id, name) VALUES ('w', 'W')")
        db.execute(
            "INSERT INTO app.documents (id, workspace_id, name, sha256, mime, page_count,"
            " char_count, status, uploaded_by)"
            " VALUES ('d', 'w', 'D', %s, 'text/plain', 1, 9, 'ready', 'u')",
            (bytes(32),),
        )
        for number, text in enumerate(["The engines and the engine failed", "the of and"]):
            db.execute(
                "INSERT INTO app.passages (id, workspace_id, document_id, ordinal, page,"
                " start_offset, end_offset, text, term_count)"
                " VALUES (%s, 'w', 'd', %s, 1, 0, 5, %s, 0)",
                (f"d{number}", number, text),
            )
    command.upgrade(config, "head")
    with psycopg.connect(old_database) as db:
        terms = db.execute(
            "SELECT workspace_id, passage_id, term, tf FROM app.passage_terms ORDER BY term"
        ).fetchall()
        assert terms == [("w", "d0", "engin", 2), ("w", "d0", "fail", 1)]
        counts = db.execute("SELECT id, term_count FROM app.passages ORDER BY id").fetchall()
        assert counts == [("d0", 3), ("d1", 0)]
