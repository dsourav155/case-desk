"""Documents and answers that have been kept long enough: hidden at once, then deleted."""

import asyncio
import io
import logging
import time
from collections.abc import Callable, Iterator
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
from casedesk.db import retention
from casedesk.db.pool import open_pool
from casedesk.db.repo import Document, Repo, for_workspace
from casedesk.db.retention import clean_up
from casedesk.http.app import create_app
from casedesk.llm.fake import NOTHING_FOUND, FakeModel, Reply, cited
from casedesk.log import setup_logging
from tests.key_server import Signer, serve

type Pool = AsyncConnectionPool[psycopg.AsyncConnection]

SIGNER = Signer()
STORY = "The oil pressure dropped to 9 before landing. The captain declared an emergency at 14:32."
DROP = Reply(cited("S1", "The oil pressure dropped to 9", "The pressure fell to 9."))
QUESTION = "What was the pressure?"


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
    headers = {
        "authorization": f"Bearer {SIGNER.token(user, visitor=user == 'visitor')}"
    } | more.pop("headers", {})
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


def age(db: psycopg.Connection, table: str, **time: float) -> None:
    """Makes every row this much older."""
    query = "UPDATE app.{} SET created_at = created_at - %s"
    db.execute(sql.SQL(query).format(sql.Identifier(table)), (timedelta(**time),))


def keep(db: psycopg.Connection, place: str, documents: int | None, answers: int = 30) -> None:
    db.execute(
        "UPDATE app.workspaces SET retention_days = %s, answer_retention_days = %s WHERE id = %s",
        (documents, answers, place),
    )


def clean(address: Callable[[str], str], times: int = 1) -> None:
    async def run() -> None:
        async with open_pool(address("api")) as pool:
            await asyncio.gather(*(clean_up(pool) for _ in range(times)))

    asyncio.run(run())


def audit(db: psycopg.Connection, place: str) -> list[tuple[Any, ...]]:
    return db.execute(
        "SELECT action, target, result FROM app.audit_log WHERE workspace_id = %s"
        " AND actor = 'retention' ORDER BY id",
        (place,),
    ).fetchall()


def my_answers(client: TestClient, place: str, user: str) -> list[str]:
    reply = call(client, user, "GET", f"workspaces/{place}/answers")
    return [item["id"] for item in reply.json()["data"]["items"]]


def test_an_expired_document_is_hidden_everywhere_at_once(
    client: TestClient, db: psycopg.Connection, place: str
) -> None:
    id = upload(client, place, "a", STORY)
    ask(client, place, "ann", QUESTION, DROP)
    [answer] = my_answers(client, place, "ann")
    path = f"workspaces/{place}"
    search = {"question": "oil pressure"}

    def seen() -> list[bool]:
        documents = call(client, "ann", "GET", f"{path}/documents").json()["data"]["items"]
        found = call(client, "ann", "POST", f"{path}/search", json=search).json()["data"]
        return [
            bool(documents),
            bool(found["passages"]),
            bool(my_answers(client, place, "ann")),
            *(
                call(client, "ann", "GET", f"{path}/{rest}").status_code == 200
                for rest in (f"documents/{id}", f"documents/{id}/pages/1", f"answers/{answer}")
            ),
        ]

    age(db, "documents", days=10)
    assert all(seen())  # kept for ever, unless the owner says otherwise
    keep(db, place, documents=11)
    assert all(seen())
    keep(db, place, documents=10)
    assert not any(seen())
    assert column(db, "SELECT count(*) FROM app.documents") == [1]  # hidden, not deleted yet
    # The saved answer isn't given to the next person who asks, either.
    ask(client, place, "bob", QUESTION)
    assert column(db, "SELECT status FROM app.answers WHERE user_id = 'bob'") == ["not_found"]


def test_answers_go_after_the_days_the_owner_chose(
    client: TestClient, db: psycopg.Connection, place: str, address: Callable[[str], str]
) -> None:
    upload(client, place, "a", STORY)
    ask(client, place, "ann", QUESTION, DROP)
    ask(client, place, "visitor", QUESTION)
    ask(client, place, "bob", QUESTION)
    db.execute(
        "UPDATE app.answers SET is_sample = true, expires_at = 'infinity' WHERE user_id = 'bob'"
    )
    everyone = ("ann", "visitor", "bob")
    ids = {user: my_answers(client, place, user)[0] for user in everyone}

    def later(**time: float) -> list[bool]:
        age(db, "answers", **time)
        db.execute("UPDATE app.answers SET expires_at = expires_at - %s", (timedelta(**time),))
        seen = [bool(my_answers(client, place, user)) for user in everyone]
        paths = [f"workspaces/{place}/answers/{ids[user]}" for user in everyone]
        opened = [
            call(client, user, "GET", path) for user, path in zip(everyone, paths, strict=True)
        ]
        assert [reply.status_code == 200 for reply in opened] == seen
        clean(address)
        kept = column(db, "SELECT user_id FROM app.answers")
        assert [user in kept for user in everyone] == seen
        return seen

    assert later(hours=23.9) == [True, True, True]
    assert later(hours=0.2) == [True, False, True]
    keep(db, place, documents=None, answers=2)  # fewer days count for old answers too
    assert later(days=0.9) == [True, False, True]
    assert later(days=0.2) == [False, False, True]
    assert audit(db, place) == [("expire_answers", place, "done")] * 2


def test_the_clean_up_deletes_what_has_expired_and_nothing_else(
    client: TestClient,
    db: psycopg.Connection,
    place: str,
    address: Callable[[str], str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old = upload(client, place, "old", STORY)
    ask(client, place, "ann", QUESTION, DROP)
    age(db, "documents", days=10)
    new = upload(client, place, "new", STORY + " More.")
    elsewhere = new_id()
    db.execute("INSERT INTO app.workspaces (id, name) VALUES (%s, 'Other')", (elsewhere,))
    db.execute("INSERT INTO app.memberships VALUES (%s, 'owner', 'owner')", (elsewhere,))
    other = upload(client, elsewhere, "old", STORY)
    age(db, "documents", days=1)

    clean(address)
    assert set(column(db, "SELECT id FROM app.documents")) == {old, new, other}
    assert audit(db, place) == []

    keep(db, place, documents=5)
    deleted = []
    delete_document = Repo.delete_document

    async def noting(repo: Repo, id: str, **more: Any) -> Document | None:
        deleted.append(id)
        return await delete_document(repo, id, **more)

    monkeypatch.setattr(Repo, "delete_document", noting)
    clean(address)
    assert deleted == [old]  # the same way as when an owner deletes it
    assert set(column(db, "SELECT id FROM app.documents")) == {new, other}
    assert column(db, "SELECT count(*) FROM app.answers") == [0]
    assert audit(db, place) == [("delete", old, "done")]
    assert audit(db, elsewhere) == []


def test_two_clean_ups_at_once_record_everything_once(
    client: TestClient, db: psycopg.Connection, place: str, address: Callable[[str], str]
) -> None:
    ids = [upload(client, place, name, f"{STORY} {name}") for name in ("a", "b", "c")]
    age(db, "documents", days=1)
    ask(client, place, "ann", QUESTION, Reply(NOTHING_FOUND))
    keep(db, place, documents=1)
    clean(address, times=4)
    assert sorted(audit(db, place)) == [("delete", id, "done") for id in sorted(ids)]


def test_many_answers_are_deleted_in_parts(
    db: psycopg.Connection,
    place: str,
    address: Callable[[str], str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(retention, "BATCH", 2)
    # Knowing that the table is small, the database may run the inner query again for each row.
    db.execute("ANALYZE app.answers")
    for n in range(5):
        db.execute(
            "INSERT INTO app.answers (id, workspace_id, user_id, mode, question, status, model,"
            " expires_at) VALUES (%s, %s, 'ann', 'documents', 'Q', 'not_found', 'm', now())",
            (f"{n}", place),
        )
    clean(address)
    assert column(db, "SELECT count(*) FROM app.answers") == [0]
    assert len(audit(db, place)) == 3


async def test_answers_are_taken_in_order(
    db: psycopg.Connection, place: str, address: Callable[[str], str]
) -> None:
    """Or this and a deletion could each hold an answer that the other is waiting for."""
    ids = [f"{n:02}" for n in range(30)]
    for id in reversed(ids):
        db.execute(
            "INSERT INTO app.answers (id, workspace_id, user_id, mode, question, status, model,"
            " expires_at) VALUES (%s, %s, 'ann', 'documents', 'Q', 'not_found', 'm', now())",
            (id, place),
        )
    lock = "SELECT id FROM app.answers WHERE id = ANY(%s) FOR UPDATE NOWAIT"
    async with open_pool(address("api")) as pool:
        async with pool.connection() as connection, connection.transaction():
            await connection.execute(lock, (ids[:1],))
            cleaning = asyncio.create_task(clean_up(pool))
            await asyncio.sleep(0.2)
            assert not cleaning.done()
            await connection.execute(lock, (ids[1:],))  # fails if the clean-up has any of them
        await cleaning
    assert column(db, "SELECT count(*) FROM app.answers") == [0]


async def test_a_document_that_is_kept_longer_at_the_last_moment_stays(
    client: TestClient,
    db: psycopg.Connection,
    place: str,
    address: Callable[[str], str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    id = upload(client, place, "a", STORY)
    age(db, "documents", days=10)
    keep(db, place, documents=5)
    delete_document = Repo.delete_document

    async def after_a_change(repo: Repo, id: str, **more: Any) -> Document | None:
        keep(db, place, documents=50)
        return await delete_document(repo, id, **more)

    monkeypatch.setattr(Repo, "delete_document", after_a_change)
    async with open_pool(address("api")) as pool:
        await clean_up(pool)
    assert column(db, "SELECT id FROM app.documents") == [id]
    assert audit(db, place) == []


def test_nothing_expires_without_its_audit_row(
    client: TestClient,
    db: psycopg.Connection,
    place: str,
    address: Callable[[str], str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken(*_: object) -> None:
        raise psycopg.OperationalError

    monkeypatch.setattr(retention, "add_audit", broken)
    upload(client, place, "a", STORY)
    ask(client, place, "ann", QUESTION, DROP)
    for documents, answers in ((1, 30), (None, 1)):
        keep(db, place, documents, answers)
        age(db, "documents", days=1)
        age(db, "answers", days=1)
        with pytest.raises(psycopg.OperationalError):
            clean(address)
        assert column(db, "SELECT count(*) FROM app.documents") == [1]
        assert column(db, "SELECT count(*) FROM app.answers") == [1]


@pytest.mark.parametrize("expired_only", [False, True])
async def test_an_owner_can_delete_an_expired_document_too(
    client: TestClient,
    db: psycopg.Connection,
    place: str,
    address: Callable[[str], str],
    expired_only: bool,
) -> None:
    id = upload(client, place, "a", STORY)
    async with open_pool(address("api")) as pool, pool.connection() as connection:
        repo = for_workspace(connection, place)
        assert await repo.delete_document(id, expired_only=True) is None
        age(db, "documents", days=1)
        keep(db, place, documents=1)
        assert await repo.delete_document(id, expired_only=expired_only)


def test_an_expired_file_can_be_uploaded_again(
    client: TestClient, db: psycopg.Connection, place: str
) -> None:
    old = upload(client, place, "a", STORY)
    age(db, "documents", days=1)
    keep(db, place, documents=1)
    new = upload(client, place, "a", STORY)
    assert column(db, "SELECT id FROM app.documents") == [new]
    assert audit(db, place) == [("delete", old, "done")]


def test_it_runs_at_startup_and_again_and_again(
    address: Callable[[str], str],
    keys_url: str,
    db: psycopg.Connection,
    place: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert retention.EVERY == 3600
    monkeypatch.setattr(retention, "EVERY", 0.05)
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", root.handlers[:])
    monkeypatch.setattr(root, "level", root.level)
    log = io.StringIO()
    setup_logging("info", log)
    runs = 0

    async def twice_broken(pool: Pool) -> None:
        nonlocal runs
        runs += 1
        if runs <= 2:
            raise psycopg.OperationalError
        await clean_up(pool)

    monkeypatch.setattr(retention, "clean_up", twice_broken)
    db.execute(
        "INSERT INTO app.answers (id, workspace_id, user_id, mode, question, status, model,"
        " expires_at) VALUES ('x', %s, 'ann', 'documents', 'secret', 'not_found', 'm', now())",
        (place,),
    )
    app = create_app(load_settings({"DATABASE_URL": address("api"), "CASE_JWKS_URL": keys_url}))
    with TestClient(app):
        # The log line comes a moment after the row is gone, so wait for the line.
        for _ in range(100):
            if '"result"' in log.getvalue():
                break
            time.sleep(0.02)
        else:
            pytest.fail("the clean-up never finished")
    assert column(db, "SELECT id FROM app.answers") == []
    assert log.getvalue().count('"retention_failed"') == 2
    assert '"result": "documents:0 answers:1"' in log.getvalue()
    assert "secret" not in log.getvalue()


def test_an_owner_sets_how_long_things_are_kept(
    client: TestClient, db: psycopg.Connection, place: str
) -> None:
    path = f"workspaces/{place}"

    def change(**days: Any) -> Any:
        reply = call(client, "owner", "PATCH", path, json=days)
        assert reply.status_code == 200, reply.text
        data = reply.json()["data"]
        assert data == call(client, "owner", "GET", path).json()["data"]
        return data["retention_days"], data["answer_retention_days"]

    assert change(retention_days=90) == (90, 30)
    assert change(answer_retention_days=7) == (90, 7)
    assert change(retention_days=None) == (None, 7)
    assert change(retention_days=3650, answer_retention_days=3650) == (3650, 3650)
    rows = db.execute(
        "SELECT actor, target, result FROM app.audit_log WHERE action = 'settings'"
        " AND workspace_id = %s",
        (place,),
    ).fetchall()
    assert rows == [("owner", place, "done")] * 4


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"retention_days": 0},
        {"retention_days": 3651},
        {"retention_days": "7"},
        {"retention_days": 1.5},
        {"retention_days": True},
        {"answer_retention_days": None},
        {"answer_retention_days": 0},
        {"answer_retention_days": 3651},
        {"retention_days": 7, "name": "x"},
    ],
)
def test_wrong_settings_are_refused(client: TestClient, place: str, body: Any) -> None:
    before = call(client, "owner", "GET", f"workspaces/{place}").json()["data"]
    reply = call(client, "owner", "PATCH", f"workspaces/{place}", json=body)
    assert reply.status_code == 422
    assert call(client, "owner", "GET", f"workspaces/{place}").json()["data"] == before


def test_no_setting_changes_without_its_audit_row(
    client: TestClient, place: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: object) -> None:
        raise psycopg.OperationalError

    monkeypatch.setattr("casedesk.http.workspaces.add_audit", broken)
    path = f"workspaces/{place}"
    assert call(client, "owner", "PATCH", path, json={"retention_days": 7}).status_code == 503
    assert call(client, "owner", "GET", path).json()["data"]["retention_days"] is None


def test_a_question_is_asked_again_after_a_change(
    client: TestClient, db: psycopg.Connection, place: str
) -> None:
    """Documents may have disappeared or come back, so the answer could be different now."""
    upload(client, place, "a", STORY)
    ask(client, place, "ann", QUESTION, DROP)
    call(client, "owner", "PATCH", f"workspaces/{place}", json={"retention_days": 7})
    ask(client, place, "bob", QUESTION, Reply(NOTHING_FOUND))
    assert column(db, "SELECT status FROM app.answers WHERE user_id = 'bob'") == ["not_found"]
