"""Deleting a document takes everything made from it along."""

import asyncio
import io
import logging
import time
from collections.abc import Callable, Iterator, Sequence
from datetime import timedelta
from threading import Thread
from typing import Any

import httpx2
import psycopg
import pytest
from psycopg import sql
from psycopg_pool import AsyncConnectionPool
from starlette.testclient import TestClient

from casedesk.config import load_settings
from casedesk.core.ids import new_id
from casedesk.db.pool import open_pool
from casedesk.db.repo import NewAnswer, NewDocument, Page, SavedQuote, SavedSentence, for_workspace
from casedesk.http.app import create_app
from casedesk.intake.worker import Worker
from casedesk.llm.client import Usage
from casedesk.llm.fake import NOTHING_FOUND, FakeEmbedder, FakeModel, Reply, cited
from casedesk.log import setup_logging
from tests.key_server import Signer, serve

type Pool = AsyncConnectionPool[psycopg.AsyncConnection]

SIGNER = Signer()
MARKER = "zanzibar"  # also the start of the form that word search saves
STORY = (
    "The zanzibarite pressure dropped to 9 before landing.\n"
    "The captain of the Zanzibarite flight declared an emergency at 14:32."
)
QUOTE = "The zanzibarite pressure dropped to 9"


@pytest.fixture(scope="module")
def keys_url() -> Iterator[str]:
    with serve(SIGNER, 0) as server:
        Thread(target=server.serve_forever).start()
        yield f"http://127.0.0.1:{server.server_port}/api/auth/jwks"
        server.shutdown()


@pytest.fixture
def db(address: Callable[[str], str]) -> Iterator[psycopg.Connection]:
    with psycopg.connect(address("migrator"), autocommit=True) as connection:
        yield connection
        connection.execute("DELETE FROM app.workspaces")


@pytest.fixture
def client(
    address: Callable[[str], str], keys_url: str, db: psycopg.Connection
) -> Iterator[TestClient]:
    app = create_app(load_settings({"DATABASE_URL": address("api"), "CASE_JWKS_URL": keys_url}))
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


@pytest.fixture
def place(db: psycopg.Connection) -> str:
    """A sample, so that people who aren't members can ask too."""
    id = new_id()
    db.execute("INSERT INTO app.workspaces (id, name, is_sample) VALUES (%s, 'Case', true)", (id,))
    db.execute("INSERT INTO app.memberships VALUES (%s, 'owner', 'owner')", (id,))
    return id


def call(client: TestClient, user: str, method: str, path: str, **more: Any) -> httpx2.Response:
    headers = {"authorization": f"Bearer {SIGNER.token(user)}"} | more.pop("headers", {})
    reply: httpx2.Response = client.request(method, f"/v1/{path}", headers=headers, **more)
    return reply


def upload(client: TestClient, place: str, name: str, text: str) -> str:
    headers = {"x-file-name": f"{name}.txt", "x-source-url": f"https://example.org/{name}"}
    path = f"workspaces/{place}/documents"
    reply = call(client, "owner", "POST", path, content=text.encode(), headers=headers)
    assert reply.status_code == 202, reply.text
    id: str = reply.json()["data"]["id"]
    for _ in range(200):
        status = call(client, "owner", "GET", f"{path}/{id}").json()["data"]["status"]
        if status == "ready":
            return id
        time.sleep(0.02)
    pytest.fail("the document never became ready")


def ask(client: TestClient, place: str, user: str, question: str, *turns: Any) -> None:
    app: Any = client.app
    app.state.chat = FakeModel(turns)
    path = f"workspaces/{place}/answers"
    reply = call(client, user, "POST", path, json={"question": question})
    assert "event: done" in reply.text, reply.text


def delete(client: TestClient, place: str, id: str, user: str = "owner") -> httpx2.Response:
    return call(client, user, "DELETE", f"workspaces/{place}/documents/{id}")


def column(db: psycopg.Connection, query: Any, *values: object) -> list[Any]:
    return [row[0] for row in db.execute(query, values).fetchall()]


def places_with(db: psycopg.Connection, *needles: str) -> set[str]:
    """Every table with one of these in it. Asks the database for its tables, so none is missed."""
    found = set()
    tables = db.execute(
        "SELECT nspname, relname FROM pg_class c JOIN pg_namespace n ON n.oid = relnamespace"
        " WHERE relkind IN ('r', 'p', 'm') AND nspname <> 'information_schema'"
        " AND nspname NOT LIKE 'pg\\_%'"
    ).fetchall()
    for schema, name in tables:
        rows = sql.SQL("SELECT to_jsonb(t)::text FROM {} t").format(sql.Identifier(schema, name))
        text = "\n".join(column(db, rows)).lower()
        if any(needle.lower() in text for needle in needles):
            found.add(f"{schema}.{name}")
    return found


def in_statistics(db: psycopg.Connection, *needles: str) -> bool:
    """The database keeps samples of what is in each column, to plan its searches."""
    db.execute("ANALYZE")
    text = "\n".join(column(db, "SELECT s::text FROM pg_stats s")).lower()
    return any(needle in text for needle in needles)


def test_nothing_is_left_of_a_deleted_document(
    client: TestClient, db: psycopg.Connection, place: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", root.handlers[:])
    monkeypatch.setattr(root, "level", root.level)
    log = io.StringIO()
    setup_logging("info", log)

    other = upload(client, place, "other", "The runway was wet and the crew was tired that night.")
    wet = cited("S1", "The runway was wet and the crew", "The runway was wet.")
    ask(client, place, "ann", "Was the runway wet?", Reply(wet))
    before = kept(db)

    # Used in every way there is: read, searched, quoted, given to the model but not quoted,
    # and quoted again in a copy for someone else.
    id = upload(client, place, MARKER, STORY)
    path = f"workspaces/{place}"
    assert MARKER in call(client, "ann", "GET", f"{path}/documents/{id}/pages/1").text
    search = {"question": "zanzibarite pressure"}
    assert MARKER in call(client, "ann", "POST", f"{path}/search", json=search).text
    drop = Reply(cited("S1", QUOTE, "The zanzibarite pressure fell to 9."))
    ask(client, place, "ann", "What was the pressure?", drop)
    ask(client, place, "bob", "What was the pressure?")
    ask(client, place, "ann", "Who built the zanzibarite engine?", Reply(NOTHING_FOUND))

    answers = column(db, "SELECT answer_id FROM app.answer_documents WHERE document_id = %s", id)
    quoting = column(db, "SELECT answer_id FROM app.citations WHERE document_id = %s", id)
    assert (len(answers), len(set(quoting))) == (3, 2)
    passages = column(db, "SELECT id FROM app.passages WHERE document_id = %s", id)
    vectors = column(db, "SELECT embedding::text FROM app.passages WHERE document_id = %s", id)
    [fingerprint] = column(db, "SELECT encode(sha256, 'hex') FROM app.documents WHERE id = %s", id)
    keys = "SELECT encode(cache_key, 'hex') FROM app.answers WHERE id = ANY(%s)"
    fingerprints = [fingerprint, *filter(None, column(db, keys, answers))]
    assert len(fingerprints) == 3
    assert passages
    assert all(vectors)
    # The search below can find things, or finding nothing would prove nothing.
    texts = {
        "answers",
        "documents",
        "pages",
        "passages",
        "passage_terms",
        "answer_sentences",
        "citations",
    }
    assert places_with(db, MARKER) == {f"app.{table}" for table in texts}
    assert places_with(db, *vectors) == {"app.passages"}
    assert places_with(db, *fingerprints) == {"app.documents", "app.answers"}
    assert not in_statistics(db, MARKER, *fingerprints)

    reply = delete(client, place, id)
    assert (reply.status_code, reply.json()["data"]["id"]) == (200, id)

    assert places_with(db, MARKER, *fingerprints, *passages, *vectors) == set()
    assert places_with(db, id, *answers) == {"app.audit_log"}
    assert not in_statistics(db, MARKER, *fingerprints)
    assert not any(needle in log.getvalue() for needle in (MARKER, id, *passages, *answers))
    assert kept(db) == before  # the other document, and the answer made from it alone
    assert call(client, "ann", "GET", f"{path}/documents/{id}").status_code == 404
    assert call(client, "ann", "GET", f"{path}/documents/{id}/pages/1").status_code == 404
    assert MARKER not in call(client, "ann", "POST", f"{path}/search", json=search).text
    assert call(client, "ann", "GET", f"{path}/documents/{other}").status_code == 200


def kept(db: psycopg.Connection) -> dict[str, list[str]]:
    tables = ("documents", "pages", "passages", "passage_terms", "answers", "answer_sentences")
    return {
        table: sorted(
            column(
                db, sql.SQL("SELECT to_jsonb(t)::text FROM app.{} t").format(sql.Identifier(table))
            )
        )
        for table in (*tables, "citations", "answer_documents")
    }


def test_a_new_table_would_be_noticed(db: psycopg.Connection) -> None:
    try:
        db.execute("CREATE TABLE app.extra (note text, more jsonb)")
        db.execute("INSERT INTO app.extra VALUES ('a', '{}'), ('b', '{\"x\": \"Zanzibarite\"}')")
        assert places_with(db, MARKER) == {"app.extra"}
        db.execute("UPDATE app.extra SET note = 'zanzibarite'")
        assert in_statistics(db, MARKER)
    finally:
        db.execute("DROP TABLE app.extra")


def test_what_was_not_found_leaves_no_trace(
    client: TestClient, db: psycopg.Connection, place: str
) -> None:
    id = upload(client, place, "a", STORY)
    elsewhere = new_id()
    db.execute("INSERT INTO app.workspaces (id, name) VALUES (%s, 'Other')", (elsewhere,))
    db.execute("INSERT INTO app.memberships VALUES (%s, 'owner', 'owner')", (elsewhere,))
    for workspace, document in (
        (elsewhere, id),
        (place, new_id()),
        (place, "x"),
        (place, "%00"),
    ):
        assert delete(client, workspace, document).status_code == 404
    assert column(
        db,
        "SELECT count(*) FROM app.audit_log WHERE action = 'delete' AND workspace_id = ANY(%s)",
        [place, elsewhere],
    ) == [0]
    assert call(client, "owner", "GET", f"workspaces/{place}/documents/{id}").status_code == 200


def test_it_is_recorded_once_and_the_file_can_come_back(
    client: TestClient, db: psycopg.Connection, place: str
) -> None:
    id = upload(client, place, "a", STORY)
    assert delete(client, place, id, user="ann").status_code == 403
    assert delete(client, place, id).json()["data"]["name"] == "a.txt"
    assert delete(client, place, id).status_code == 404
    rows = db.execute(
        "SELECT actor, target, result FROM app.audit_log WHERE action = 'delete'"
        " AND workspace_id = %s ORDER BY id",
        (place,),
    ).fetchall()
    assert rows == [("ann", place, "refused"), ("owner", id, "done")]
    assert upload(client, place, "a", STORY) != id


def test_a_question_is_asked_again_after_a_deletion(
    client: TestClient, db: psycopg.Connection, place: str
) -> None:
    """An answer from what is left could be different now."""
    upload(client, place, "other", "The runway was wet and the crew was tired that night.")
    wet = cited("S1", "The runway was wet and the crew", "The runway was wet.")
    ask(client, place, "ann", "Was the runway wet?", Reply(wet))
    id = upload(client, place, "a", STORY)
    db.execute("UPDATE app.workspaces SET content_version = content_version - 1")
    ask(client, place, "bob", "Was the runway wet?")  # no turns, so this was the saved answer
    assert delete(client, place, id).status_code == 200
    ask(client, place, "carol", "Was the runway wet?", Reply(NOTHING_FOUND))
    assert column(db, "SELECT status FROM app.answers WHERE user_id = 'carol'") == ["not_found"]


def test_nothing_is_deleted_without_its_audit_row(
    client: TestClient, db: psycopg.Connection, place: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    id = upload(client, place, "a", STORY)
    ask(client, place, "ann", "Who built the engine?", Reply(NOTHING_FOUND))
    before = kept(db)

    async def broken(*_: object) -> None:
        raise psycopg.OperationalError

    monkeypatch.setattr("casedesk.http.documents.add_audit", broken)
    assert delete(client, place, id).status_code == 503
    assert kept(db) == before


# The rest is about other things happening at the same moment.


@pytest.fixture
async def pool(address: Callable[[str], str]) -> Any:
    async with open_pool(address("api")) as pool:
        yield pool


async def add(pool: Pool, place: str, name: str = "a") -> str:
    id = new_id()
    new = NewDocument(id, name, None, (name * 32)[:32].encode(), "text/plain", len(STORY), "u")
    async with pool.connection() as connection:
        assert await for_workspace(connection, place).add_document(new, [Page(1, 0, STORY)])
    return id


def made_from(*documents: str) -> NewAnswer:
    sentence = SavedSentence("It fell.", (SavedQuote(documents[0], 1, 0, len(QUOTE), QUOTE),))
    return NewAnswer(
        id=new_id(),
        user_id="ann",
        question="What fell?",
        status="answered",
        model="fake",
        sentences=[sentence],
        document_ids=list(documents),
        cache_key=None,
        keep=timedelta(days=1),
    )


async def save(pool: Pool, place: str, answer: NewAnswer) -> bool:
    async with pool.connection() as connection:
        return await for_workspace(connection, place).save_answer(answer)


async def remove(pool: Pool, place: str, id: str) -> bool:
    async with pool.connection() as connection:
        return await for_workspace(connection, place).delete_document(id) is not None


class DeletesFirst(FakeEmbedder):
    """The document goes while its passages are away at the model."""

    def __init__(self, pool: Pool, place: str, id: str) -> None:
        self.where = pool, place, id

    async def embed(self, texts: Sequence[str]) -> tuple[list[list[float]], Usage]:
        assert await remove(*self.where)
        return await super().embed(texts)


async def test_deleted_while_it_is_being_made_searchable(
    db: psycopg.Connection, place: str, pool: Pool
) -> None:
    id = await add(pool, place)
    assert await Worker(pool, DeletesFirst(pool, place, id)).run_once()
    assert places_with(db, MARKER, id) == set()


async def test_deleted_at_the_moment_its_passages_are_saved(
    db: psycopg.Connection, place: str, pool: Pool
) -> None:
    for n in range(10):
        id = await add(pool, place)
        worker = Worker(pool, FakeEmbedder())

        async def a_little_later(id: str = id, wait: float = n / 1000) -> bool:
            await asyncio.sleep(wait)
            return await remove(pool, place, id)

        _, removed = await asyncio.gather(worker.run_once(), a_little_later())
        assert removed
        assert places_with(db, MARKER, id) == set()


async def test_an_answer_being_saved_is_waited_for_and_then_deleted(
    db: psycopg.Connection, place: str, pool: Pool
) -> None:
    id = await add(pool, place)
    async with pool.connection() as connection, connection.transaction():
        assert await for_workspace(connection, place).save_answer(made_from(id))
        deletion = asyncio.create_task(remove(pool, place, id))
        await asyncio.sleep(0.2)
        assert not deletion.done()
    assert await deletion
    assert places_with(db, MARKER, id) == set()


async def test_an_answer_that_comes_too_late_is_not_saved(
    db: psycopg.Connection, place: str, pool: Pool
) -> None:
    id = await add(pool, place)
    async with pool.connection() as connection, connection.transaction():
        assert await for_workspace(connection, place).delete_document(id)
        saving = asyncio.create_task(save(pool, place, made_from(id)))
        await asyncio.sleep(0.2)
        assert not saving.done()
    assert not await saving
    assert places_with(db, MARKER, id) == set()


async def test_two_deletions_of_one_document_count_once(
    db: psycopg.Connection, place: str, pool: Pool
) -> None:
    id = await add(pool, place)
    done = await asyncio.gather(*(remove(pool, place, id) for _ in range(4)))
    assert sorted(done) == [False, False, False, True]
    assert column(db, "SELECT content_version FROM app.workspaces WHERE id = %s", place) == [1]


async def test_two_documents_behind_the_same_answers_go_at_once(
    db: psycopg.Connection, place: str, pool: Pool
) -> None:
    a, b = await add(pool, place, "a"), await add(pool, place, "b")
    for _ in range(30):
        assert await save(pool, place, made_from(a, b))
    assert all(await asyncio.gather(remove(pool, place, a), remove(pool, place, b)))
    assert places_with(db, MARKER, a, b) == set()


async def test_shared_answers_are_taken_in_order(
    db: psycopg.Connection, place: str, pool: Pool
) -> None:
    """Or two deletions could each hold an answer that the other is waiting for."""
    id = await add(pool, place)
    # Saved last to first, so that taking them as they come would be the wrong order.
    for answer in sorted((made_from(id) for _ in range(30)), key=lambda new: new.id, reverse=True):
        assert await save(pool, place, answer)
    first, *others = column(db, "SELECT id FROM app.answers ORDER BY id")
    lock = "SELECT id FROM app.answers WHERE id = ANY(%s) FOR UPDATE NOWAIT"
    async with pool.connection() as connection, connection.transaction():
        await connection.execute(lock, ([first],))
        deletion = asyncio.create_task(remove(pool, place, id))
        await asyncio.sleep(0.2)
        assert not deletion.done()
        await connection.execute(lock, (others,))  # fails if the deletion has any of them
    assert await deletion
