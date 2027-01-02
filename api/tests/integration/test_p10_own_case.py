"""Anyone with an account can make one case of their own, without filling the database."""

from collections.abc import AsyncIterator, Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from threading import Thread
from typing import Any

import httpx2
import psycopg
import pytest
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool
from starlette.testclient import TestClient

from casedesk.config import load_settings
from casedesk.core.ids import new_id
from casedesk.db.pool import open_pool
from casedesk.http.app import create_app
from casedesk.intake.extract import Extractor, FileRefused
from casedesk.intake.upload import FileInfo, Uploader
from tests.key_server import Signer, serve

SIGNER = Signer()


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


def header(user: str) -> dict[str, str]:
    return {"authorization": f"Bearer {SIGNER.token(user, visitor=user == 'visitor')}"}


def make(client: TestClient, user: str, body: Any = None) -> httpx2.Response:
    sent = {"name": "My case"} if body is None else body
    reply: httpx2.Response = client.post("/v1/workspaces", json=sent, headers=header(user))
    return reply


def count(db: psycopg.Connection) -> int:
    row = db.execute("SELECT count(*) FROM app.workspaces").fetchone()
    assert row
    return int(row[0])


def test_a_new_case_belongs_to_whoever_made_it(client: TestClient, db: psycopg.Connection) -> None:
    reply = make(client, "ann", {"name": "  My\u200b \n case "})
    assert reply.status_code == 200, reply.text
    case = reply.json()["data"]
    assert case == {
        "id": case["id"],
        "name": "My case",
        "is_sample": False,
        "role": "owner",
        "retention_days": 30,
        "answer_retention_days": 30,
        "hub_enabled": False,
    }
    listed = client.get("/v1/workspaces", headers=header("ann")).json()["data"]
    assert listed == [case]
    assert client.get("/v1/workspaces", headers=header("bob")).json()["data"] == []
    sent = client.post(
        f"/v1/workspaces/{case['id']}/documents",
        content=b"The valve was open.",
        headers=header("ann") | {"x-file-name": "a.txt"},
    )
    assert sent.status_code == 202
    rows = db.execute(
        "SELECT actor, action, target, result, request_id FROM app.audit_log"
        " WHERE workspace_id = %s ORDER BY id LIMIT 1",
        (case["id"],),
    ).fetchall()
    assert rows == [("ann", "create", case["id"], "done", reply.json()["request_id"])]


def test_visitors_cant_make_one(client: TestClient, db: psycopg.Connection) -> None:
    reply = make(client, "visitor")
    assert (reply.status_code, reply.json()["error"]["code"]) == (403, "FORBIDDEN")
    assert count(db) == 0


def test_one_for_each_person(client: TestClient, db: psycopg.Connection) -> None:
    assert make(client, "ann").status_code == 200
    again = make(client, "ann")
    assert (again.status_code, again.json()["error"]["code"]) == (409, "CONFLICT")
    assert make(client, "bob").status_code == 200
    assert count(db) == 2


def test_two_clicks_at_once_make_one(client: TestClient, db: psycopg.Connection) -> None:
    with ThreadPoolExecutor(8) as threads:
        replies = list(threads.map(lambda _: make(client, "ann").status_code, range(8)))
    assert sorted(replies) == [200] + [409] * 7
    assert count(db) == 1


def test_being_in_someone_elses_case_or_owning_the_sample_does_not_count(
    client: TestClient, db: psycopg.Connection
) -> None:
    for role, is_sample in (("viewer", False), ("owner", True)):
        id = new_id()
        db.execute(
            "INSERT INTO app.workspaces (id, name, is_sample) VALUES (%s, 'C', %s)", (id, is_sample)
        )
        db.execute("INSERT INTO app.memberships VALUES (%s, 'ann', %s)", (id, role))
    assert make(client, "ann").status_code == 200


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"name": ""},
        {"name": " \u200b\n"},
        {"name": "x" * 81},
        {"name": 5},
        {"name": "x", "is_sample": True},
        {"name": "x", "daily_neurons": 9000},
    ],
)
def test_wrong_requests_are_refused(
    client: TestClient, db: psycopg.Connection, body: dict[str, Any]
) -> None:
    reply = make(client, "ann", body)
    assert (reply.status_code, reply.json()["error"]["code"]) == (422, "VALIDATION_ERROR")
    assert count(db) == 0


def test_no_case_without_its_audit_row(
    client: TestClient, db: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: object) -> None:
        raise RuntimeError

    monkeypatch.setattr("casedesk.db.workspaces.add_audit", broken)
    assert make(client, "ann").status_code == 500
    assert count(db) == 0


# --- Room for documents ---

type Pool = AsyncConnectionPool[AsyncConnection]


@pytest.fixture
async def pool(address: Callable[[str], str], db: psycopg.Connection) -> AsyncIterator[Pool]:
    db.execute(
        "INSERT INTO app.workspaces (id, name, is_sample)"
        " VALUES ('own-a', 'A', false), ('own-b', 'B', false), ('own-s', 'S', true)"
    )
    async with open_pool(address("api")) as pool:
        yield pool


@pytest.fixture
def uploader(pool: Pool) -> Uploader:
    return Uploader(pool, Extractor(), max_bytes=10_000, case_room=100, app_room=150)


async def add(uploader: Uploader, case: str, letter: str, size: int) -> bool:
    async def chunks() -> AsyncIterator[bytes]:
        yield letter.encode() * size

    return (await uploader.add(case, "u", FileInfo(name="a.txt"), chunks()))[1]


async def test_a_case_has_room_for_so_much_text(uploader: Uploader, db: psycopg.Connection) -> None:
    assert await add(uploader, "own-a", "x", 60)
    with pytest.raises(FileRefused) as refused:
        await add(uploader, "own-a", "y", 41)
    assert refused.value.code == "PAYLOAD_TOO_LARGE"
    assert "case" in str(refused.value.message)
    # Nothing of it stays, and what just fits still does.
    assert db.execute("SELECT count(*) FROM app.documents").fetchone() == (1,)
    assert await add(uploader, "own-a", "z", 40)
    assert not await add(uploader, "own-a", "x", 60)  # there already, so it takes no room


async def test_all_cases_together_have_room_for_so_much(uploader: Uploader) -> None:
    assert await add(uploader, "own-a", "x", 100)
    with pytest.raises(FileRefused) as refused:
        await add(uploader, "own-b", "x", 51)
    assert "app" in str(refused.value.message)
    assert await add(uploader, "own-b", "x", 50)


async def test_the_sample_has_no_such_limit_and_takes_no_room(uploader: Uploader) -> None:
    assert await add(uploader, "own-s", "x", 1000)
    assert await add(uploader, "own-a", "x", 100)


async def test_deleted_and_expired_documents_give_their_room_back(
    uploader: Uploader, db: psycopg.Connection
) -> None:
    assert await add(uploader, "own-a", "x", 100)
    db.execute("UPDATE app.workspaces SET retention_days = 1 WHERE id = 'own-a'")
    db.execute("UPDATE app.documents SET created_at = now() - interval '2 days'")
    assert await add(uploader, "own-a", "y", 100)


def test_a_full_case_is_explained(
    client: TestClient, db: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = make(client, "ann").json()["data"]["id"]
    monkeypatch.setattr(client.app.state.uploader, "_case_room", 5)  # type: ignore[attr-defined]
    reply = client.post(
        f"/v1/workspaces/{case}/documents",
        content=b"The valve was open.",
        headers=header("ann") | {"x-file-name": "a.txt"},
    )
    assert reply.status_code == 413
    assert "Delete a document" in reply.json()["error"]["message"]
