"""One workspace must never see or change another's rows, whatever ids it is given.

Workspaces "a" and "b" hold the same kinds of rows. Each query runs through a's handle, where it
must find something, and through b's handle with a's ids, where it must find nothing.
"""

import asyncio
import inspect
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest

from casedesk.db import repo
from casedesk.db.audit import add_audit
from casedesk.db.pool import open_pool
from casedesk.db.repo import (
    NewAnswer,
    NewDocument,
    NewPassage,
    Page,
    Repo,
    SavedQuote,
    SavedSentence,
    for_workspace,
)

NOW = datetime.now(UTC)


def document(name: str, file: bytes = b"file") -> NewDocument:
    return NewDocument(
        id=f"doc-{name}",
        name=f"{name}.pdf",
        source_url=None,
        sha256=file.ljust(32, b"."),
        mime="application/pdf",
        char_count=9,
        uploaded_by=f"user-{name}",
    )


PAGES = [Page(1, 0, "One"), Page(2, 4, "Two")]


@pytest.fixture
async def db(address: Callable[[str], str]) -> AsyncIterator[psycopg.AsyncConnection]:
    async with (
        await psycopg.AsyncConnection.connect(address("api"), autocommit=True) as connection,
        connection.transaction(force_rollback=True),
    ):
        for name in ("a", "b"):
            await connection.execute(
                "INSERT INTO app.workspaces (id, name) VALUES (%s, %s)", (name, name)
            )
        await for_workspace(connection, "a").add_document(document("a"), PAGES)
        await add_answer(connection, "answer-a", "a", "user-a")
        await connection.execute("UPDATE app.answers SET is_sample = true")
        await connection.execute("INSERT INTO app.memberships VALUES ('a', 'user-a', 'viewer')")
        await for_workspace(connection, "a").add_invite("invite-a", b"a" * 32, timedelta(days=1))
        await add_audit(connection, "a", "user-a", "upload", "doc-a", "done", "r")
        await connection.execute(
            "INSERT INTO app.usage_events (id, workspace_id, user_id, request_id, kind, model,"
            " input_tokens, output_tokens, neurons, list_price_usd, latency_ms)"
            " VALUES ('use-a', 'a', 'user-a', 'request-a', 'answer', 'fake', 1, 1, 1, 0, 1)"
        )
        await connection.execute(
            "INSERT INTO app.usage_days VALUES ('a', (now() AT TIME ZONE 'utc')::date, 1)"
        )
        yield connection


async def add_answer(
    db: psycopg.AsyncConnection,
    id: str,
    workspace: str,
    user: str,
    expires: datetime = NOW + timedelta(days=1),
) -> None:
    await db.execute(
        "INSERT INTO app.answers (id, workspace_id, user_id, mode, question, status, model,"
        " expires_at) VALUES (%s, %s, %s, 'documents', 'What?', 'answered', 'fake', %s)",
        (id, workspace, user, expires),
    )


async def search(repo: Repo) -> object:
    """Runs through a's handle first, which makes a's document searchable."""
    vector = [1.0] * 1024
    await repo.save_passages("doc-a", 0, [NewPassage("p", 0, 1, 0, 3, "One", vector)])
    return await repo.search_by_meaning(vector, 50)


async def list_vectors(repo: Repo) -> object:
    """Also makes a's document ready first."""
    await repo.save_passages("doc-a", 0, [NewPassage("p", 0, 1, 0, 3, "One", [1.0] * 1024)])
    return await repo.list_vectors()


async def words(repo: Repo) -> object:
    """Also makes a's document searchable first."""
    await repo.save_passages("doc-a", 0, [NewPassage("p", 0, 1, 0, 3, "One word")])
    return await repo.search_by_words("word", 50)


async def page_starts(repo: Repo) -> object:
    """Also gives a's document a passage that runs over onto its second page first."""
    await repo.save_passages("doc-a", 0, [NewPassage("p", 0, 1, 0, 7, "One Two")])
    return await repo.get_page_starts(["p"])


async def built_in(repo: Repo) -> object:
    await words(repo)
    return await repo.search_built_in("word", 50)


KEY = b"k" * 32


def answer(name: str, document_id: str, **changes: Any) -> NewAnswer:
    quotes = (SavedQuote(document_id, 1, 0, 3, "One"), SavedQuote(document_id, 2, 4, 7, "Two"))
    sentences = [SavedSentence("First.", quotes), SavedSentence("Second.", quotes[::-1])]
    new = NewAnswer(
        id=f"new-{name}",
        user_id=f"user-{name}",
        question="Which?",
        status="answered",
        model="fake",
        sentences=sentences,
        document_ids=[document_id],
        cache_key=KEY,
        keep=timedelta(days=1),
    )
    return replace(new, **changes)


async def reusable(repo: Repo) -> object:
    """Also saves an answer in a first."""
    await repo.save_answer(answer("a", "doc-a"))
    return await repo.find_reusable(KEY)


async def sample(repo: Repo) -> object:
    """Also saves a sample in a first."""
    await repo.save_answer(answer("a", "doc-a", keep=None))
    return await repo.has_sample(KEY)


async def version(repo: Repo) -> object:
    """Also makes a's document ready first, which makes its version 1."""
    await repo.save_passages("doc-a", 0, [NewPassage("p", 0, 1, 0, 3, "One")])
    return await repo.get_content_version()


async def used_today(repo: Repo) -> object:
    return (await repo.get_allowance()).used


# Every read, called with a's ids.
READS: dict[str, Callable[[Repo], Awaitable[object]]] = {
    "find_document": lambda repo: repo.find_document(document("a").sha256),
    "get_document": lambda repo: repo.get_document("doc-a"),
    "get_documents": lambda repo: repo.get_documents(["doc-a"]),
    "list_documents": lambda repo: repo.list_documents(),
    "count_characters": lambda repo: repo.count_characters(),
    "get_page": lambda repo: repo.get_page("doc-a", 1),
    "list_pages": lambda repo: repo.list_pages("doc-a"),
    "get_page_starts": page_starts,
    "search_by_meaning": search,
    "list_vectors": list_vectors,
    "search_by_words": words,
    "search_built_in": built_in,
    "get_answer": lambda repo: repo.get_answer("user-a", "answer-a"),
    "list_answers": lambda repo: repo.list_answers("user-a"),
    "find_reusable": reusable,
    "has_sample": sample,
    "list_members": lambda repo: repo.list_members(),
    "list_invites": lambda repo: repo.list_invites(),
    "list_audit": lambda repo: repo.list_audit(limit=50),
    "get_content_version": version,
    "get_usage": lambda repo: repo.get_usage(30),
    "get_allowance": used_today,
}


# Every write, tried by b against a's rows. It may fail, or work inside b only.
async def b_adds_the_same_file(b: Repo) -> None:
    assert await b.add_document(document("b"), PAGES)


async def b_reuses_a_document_id(b: Repo) -> None:
    with pytest.raises(psycopg.errors.UniqueViolation):
        await b.add_document(document("a", b"other"), PAGES)


async def b_saves_passages_for_a_document_of_a(b: Repo) -> None:
    assert not await b.save_passages("doc-a", 0, [NewPassage("p", 0, 1, 0, 3, "One")])


async def b_saves_an_answer_from_a_document_of_a(b: Repo) -> None:
    assert not await b.save_answer(answer("b", "doc-a"))
    assert not await b.list_answers("user-b")


async def b_removes_all_samples(b: Repo) -> None:
    await b.remove_samples(keep=[])


async def b_deletes_a_document_of_a(b: Repo) -> None:
    assert not await b.delete_document("doc-a")


async def b_sets_its_retention(b: Repo) -> None:
    assert await b.set_retention(documents=1, answers=1) == (1, 1)


async def b_removes_a_member_of_a(b: Repo) -> None:
    assert not await b.remove_member("user-a")


async def b_cancels_an_invite_of_a(b: Repo) -> None:
    assert not await b.cancel_invite("invite-a")


async def b_invites(b: Repo) -> None:
    await b.add_invite("invite-b", b"b" * 32, timedelta(days=1))


async def b_notes_a_time_for_an_answer_of_a(b: Repo) -> None:
    await b.note_first_sentence("request-a", 5)
    found = await b._connection.execute(
        "SELECT first_sentence_ms FROM app.usage_events WHERE id = 'use-a'"
    )
    assert await found.fetchall() == [(None,)]


WRITES: dict[str, list[Callable[[Repo], Awaitable[None]]]] = {
    "add_document": [b_adds_the_same_file, b_reuses_a_document_id],
    "save_passages": [b_saves_passages_for_a_document_of_a],
    "save_answer": [b_saves_an_answer_from_a_document_of_a],
    "remove_samples": [b_removes_all_samples],
    "delete_document": [b_deletes_a_document_of_a],
    "set_retention": [b_sets_its_retention],
    "remove_member": [b_removes_a_member_of_a],
    "cancel_invite": [b_cancels_an_invite_of_a],
    "add_invite": [b_invites],
    "note_first_sentence": [b_notes_a_time_for_an_answer_of_a],
}


def test_every_query_has_an_isolation_test() -> None:
    queries = {name for name, _ in inspect.getmembers(Repo, callable) if not name.startswith("_")}
    assert queries == READS.keys() | WRITES.keys()


def test_there_is_no_way_around_the_workspace() -> None:
    functions = {
        name
        for name, function in inspect.getmembers(repo, inspect.isfunction)
        if function.__module__ == repo.__name__
    }
    assert functions == {"for_workspace"}


@pytest.mark.parametrize("read", READS.values(), ids=READS)
async def test_read_finds_only_its_own_workspace(
    db: psycopg.AsyncConnection, read: Callable[[Repo], Awaitable[object]]
) -> None:
    assert await read(for_workspace(db, "a"))
    assert not await read(for_workspace(db, "b"))


# The reads that don't depend on a document. Any other must not find one that has expired.
NOT_FROM_DOCUMENTS = {
    "get_answer",
    "list_answers",
    "list_members",
    "list_invites",
    "list_audit",
    "get_content_version",
    "get_usage",
    "get_allowance",
}


@pytest.mark.parametrize("name", READS.keys() - NOT_FROM_DOCUMENTS)
async def test_expired_documents_are_hidden_before_they_are_deleted(
    db: psycopg.AsyncConnection, name: str
) -> None:
    await db.execute("UPDATE app.documents SET created_at = now() - interval '10 days'")
    await db.execute("UPDATE app.workspaces SET retention_days = 11")
    assert await READS[name](for_workspace(db, "a"))
    await db.execute("UPDATE app.workspaces SET retention_days = 10")
    assert not await READS[name](for_workspace(db, "a"))


async def test_nothing_is_saved_from_an_expired_document(db: psycopg.AsyncConnection) -> None:
    await db.execute("UPDATE app.documents SET created_at = now() - interval '1 day'")
    await db.execute("UPDATE app.workspaces SET retention_days = 1")
    assert not await for_workspace(db, "a").save_answer(answer("a", "doc-a"))


async def everything_of_a(db: psycopg.AsyncConnection) -> list[object]:
    found: list[object] = []
    for query in (
        "SELECT to_jsonb(d) FROM app.documents d WHERE workspace_id = 'a' ORDER BY id",
        "SELECT to_jsonb(p) FROM app.pages p WHERE document_id = 'doc-a' ORDER BY number",
        "SELECT to_jsonb(p) FROM app.passages p WHERE document_id = 'doc-a' ORDER BY id",
        "SELECT to_jsonb(t) FROM app.passage_terms t WHERE workspace_id = 'a' ORDER BY term",
        "SELECT to_jsonb(w) FROM app.workspaces w WHERE id = 'a'",
        "SELECT to_jsonb(a) FROM app.answers a WHERE workspace_id = 'a' ORDER BY id",
        "SELECT to_jsonb(m) FROM app.memberships m WHERE workspace_id = 'a' ORDER BY user_id",
        "SELECT to_jsonb(i) FROM app.invites i WHERE workspace_id = 'a' ORDER BY id",
    ):
        found += await (await db.execute(query)).fetchall()
    return found


@pytest.mark.parametrize("write", [write for writes in WRITES.values() for write in writes])
async def test_write_leaves_the_other_workspace_alone(
    db: psycopg.AsyncConnection, write: Callable[[Repo], Awaitable[None]]
) -> None:
    before = await everything_of_a(db)
    await write(for_workspace(db, "b"))
    assert await everything_of_a(db) == before


async def test_added_document_reads_back(db: psycopg.AsyncConnection) -> None:
    a = for_workspace(db, "a")
    found = await a.get_document("doc-a")
    assert found
    assert (found.name, found.page_count, found.status) == ("a.pdf", 2, "processing")
    assert found == await a.find_document(document("a").sha256)
    assert await a.list_documents() == [found]
    assert [await a.get_page("doc-a", number) for number in (1, 2, 3)] == [*PAGES, None]


async def test_pages_are_listed_in_order(db: psycopg.AsyncConnection) -> None:
    assert await for_workspace(db, "a").list_pages("doc-a") == PAGES


async def test_same_file_twice_adds_nothing(db: psycopg.AsyncConnection) -> None:
    a = for_workspace(db, "a")
    before = await everything_of_a(db)
    assert not await a.add_document(document("again"), PAGES)
    assert await everything_of_a(db) == before


async def test_document_is_not_saved_without_all_its_pages(db: psycopg.AsyncConnection) -> None:
    a = for_workspace(db, "a")
    with pytest.raises(psycopg.errors.UniqueViolation):
        await a.add_document(document("bad", b"other"), [PAGES[0], PAGES[0]])
    assert await a.get_document("doc-bad") is None


async def test_values_are_never_read_as_sql(db: psycopg.AsyncConnection) -> None:
    trick = "' OR '1'='1"
    assert not await for_workspace(db, trick).list_documents()
    assert not await for_workspace(db, "a").get_document(trick)
    assert not await for_workspace(db, "a").list_answers(trick)


async def test_answers_are_hidden_from_colleagues(db: psycopg.AsyncConnection) -> None:
    a = for_workspace(db, "a")
    assert await a.get_answer("user-a", "answer-a")
    assert not await a.get_answer("colleague", "answer-a")
    assert not await a.list_answers("colleague")


async def test_expired_answers_are_hidden_before_they_are_deleted(
    db: psycopg.AsyncConnection,
) -> None:
    await add_answer(db, "old", "a", "user-a", expires=NOW - timedelta(seconds=1))
    a = for_workspace(db, "a")
    assert not await a.get_answer("user-a", "old")
    assert [answer.id for answer in await a.list_answers("user-a")] == ["answer-a"]


async def test_pool_replaces_a_connection_the_server_closed(
    address: Callable[[str], str],
) -> None:
    async with open_pool(address("api")) as pool:
        async with pool.connection() as connection:
            first = connection.info.backend_pid
        async with await psycopg.AsyncConnection.connect(address("api")) as other:
            await other.execute("SELECT pg_terminate_backend(%s, 1000)", (first,))
        async with pool.connection() as connection:
            assert connection.info.backend_pid != first
            assert await (await connection.execute("SELECT 1")).fetchone() == (1,)


async def test_pool_opens_while_the_database_is_down() -> None:
    async with open_pool("postgresql://api:api@127.0.0.1:1/none", timeout=0.1) as pool:
        with pytest.raises(psycopg.OperationalError):
            async with pool.connection():
                pass


async def test_saved_answer_reads_back(db: psycopg.AsyncConnection) -> None:
    a = for_workspace(db, "a")
    new = answer("a", "doc-a")
    assert await a.save_answer(new)
    saved = await a.get_answer("user-a", "new-a")
    assert saved
    assert saved.sentences == new.sentences  # quotes too, in the same order
    assert (saved.document_ids, saved.question, saved.status) == (["doc-a"], "Which?", "answered")
    assert await a.find_reusable(KEY) == saved
    assert await a.find_reusable(b"x" * 32) is None
    # One without any sentence.
    assert await a.save_answer(answer("c", "doc-a", sentences=[], document_ids=[], cache_key=None))
    empty = await a.get_answer("user-c", "new-c")
    assert empty
    assert (empty.sentences, empty.document_ids) == ([], [])


async def test_samples_never_expire_and_are_reused_first(db: psycopg.AsyncConnection) -> None:
    a = for_workspace(db, "a")
    assert await a.save_answer(answer("sample", "doc-a", keep=None))
    assert await a.save_answer(answer("later", "doc-a"))
    found = await db.execute(
        "SELECT id, is_sample, expires_at = 'infinity' FROM app.answers WHERE cache_key = %s"
        " ORDER BY id",
        (KEY,),
    )
    assert await found.fetchall() == [("new-later", False, False), ("new-sample", True, True)]
    reused = await a.find_reusable(KEY)
    assert reused
    assert reused.id == "new-sample"
    await a.remove_samples(keep=["new-sample"])
    left = await db.execute("SELECT id FROM app.answers WHERE workspace_id = 'a' ORDER BY id")
    assert await left.fetchall() == [("new-later",), ("new-sample",)]  # not the old "answer-a"


async def test_saving_waits_for_a_deletion_and_then_saves_nothing(
    address: Callable[[str], str],
) -> None:
    async with (
        await psycopg.AsyncConnection.connect(address("api"), autocommit=True) as one,
        await psycopg.AsyncConnection.connect(address("api"), autocommit=True) as two,
    ):
        await one.execute("INSERT INTO app.workspaces (id, name) VALUES ('a', 'a')")
        try:
            await for_workspace(one, "a").add_document(document("a"), PAGES)
            async with one.transaction():
                await one.execute("DELETE FROM app.documents WHERE id = 'doc-a'")
                saving = asyncio.create_task(
                    for_workspace(two, "a").save_answer(answer("a", "doc-a"))
                )
                await asyncio.sleep(0.3)
                assert not saving.done()
            assert not await saving
            assert not await for_workspace(one, "a").list_answers("user-a")
        finally:
            await one.execute("DELETE FROM app.workspaces WHERE id = 'a'")
