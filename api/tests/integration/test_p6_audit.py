"""Each action leaves exactly one row, without content, and only owners can read them."""

import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import aclosing
from datetime import timedelta
from threading import Thread
from typing import Any

import httpx2
import psycopg
import pytest
from starlette.testclient import TestClient

from casedesk.answer import service
from casedesk.answer.service import Asker, Stage, answer
from casedesk.config import load_settings
from casedesk.core.ids import new_id
from casedesk.db.audit import add_audit
from casedesk.db.pool import open_pool
from casedesk.http.app import create_app
from casedesk.intake import upload as intake
from casedesk.llm.client import ModelBusy
from casedesk.llm.fake import NOTHING_FOUND, FakeEmbedder, FakeModel, Reply, cited
from tests.integration.test_p4_roles import ROUTES
from tests.key_server import Signer, serve

SIGNER = Signer()
SECRET = "zanzibar"  # noqa: S105  (a word to look for)
TEXT = f"The {SECRET} engine oil pressure dropped to 9 before the landing."
OIL = cited("S1", "engine oil pressure dropped to 9", f"The {SECRET} oil pressure fell to 9.")

# How many rows each route leaves that does more than read. A new one must be added here.
# The ones about members, settings and deleting are tried in their own files.
LEAVES = {
    ("POST", "/v1/workspaces"): 1,
    ("POST", "/v1/workspaces/{workspace_id}/search"): 0,
    ("POST", "/v1/workspaces/{workspace_id}/documents"): 1,
    ("POST", "/v1/workspaces/{workspace_id}/answers"): 1,
    ("DELETE", "/v1/workspaces/{workspace_id}/documents/{document_id}"): 1,
    ("PATCH", "/v1/workspaces/{workspace_id}"): 1,
    ("DELETE", "/v1/workspaces/{workspace_id}/members/{user_id}"): 1,
    ("POST", "/v1/workspaces/{workspace_id}/invites"): 1,
    ("DELETE", "/v1/workspaces/{workspace_id}/invites/{invite_id}"): 1,
    ("POST", "/v1/invites/accept"): 1,
}


@pytest.fixture(scope="module")
def keys_url() -> Iterator[str]:
    with serve(SIGNER, 0) as server:
        Thread(target=server.serve_forever).start()
        yield f"http://127.0.0.1:{server.server_port}/api/auth/jwks"
        server.shutdown()


@pytest.fixture
def db(address: Callable[[str], str]) -> Iterator[psycopg.Connection]:
    """Audit rows can't be removed, so tests use new workspace ids instead."""
    with psycopg.connect(address("migrator"), autocommit=True) as connection:
        yield connection
        connection.execute("DELETE FROM app.workspaces")


@pytest.fixture
def client(
    address: Callable[[str], str], keys_url: str, db: psycopg.Connection
) -> Iterator[TestClient]:
    app = create_app(load_settings({"DATABASE_URL": address("api"), "CASE_JWKS_URL": keys_url}))
    with TestClient(app, raise_server_exceptions=False) as client:
        become(client, "owner")
        yield client


@pytest.fixture
def place(db: psycopg.Connection) -> str:
    return add_place(db)


def add_place(db: psycopg.Connection) -> str:
    id = new_id()
    db.execute("INSERT INTO app.workspaces (id, name, is_sample) VALUES (%s, 'Case', true)", (id,))
    db.execute("INSERT INTO app.memberships VALUES (%s, 'owner', 'owner')", (id,))
    return id


def become(client: TestClient, user: str) -> None:
    token = SIGNER.token(user, visitor=user == "visitor")
    client.headers["authorization"] = f"Bearer {token}"


def upload(client: TestClient, place: str) -> httpx2.Response:
    reply: httpx2.Response = client.post(
        f"/v1/workspaces/{place}/documents",
        content=TEXT.encode(),
        headers={"x-file-name": f"{SECRET}.txt", "x-source-url": f"https://{SECRET}.org/"},
    )
    return reply


@pytest.fixture
def report(client: TestClient, db: psycopg.Connection, place: str) -> str:
    id = str(upload(client, place).json()["data"]["id"])
    for _ in range(100):
        if db.execute("SELECT status FROM app.documents WHERE id = %s", (id,)).fetchone() == (
            "ready",
        ):
            return id
        time.sleep(0.05)
    raise AssertionError("not ready in time")


def script(client: TestClient, *turns: Any) -> None:
    app: Any = client.app
    app.state.chat = FakeModel(turns)


def ask(client: TestClient, place: str) -> httpx2.Response:
    reply: httpx2.Response = client.post(
        f"/v1/workspaces/{place}/answers", json={"question": f"What about the {SECRET} engine?"}
    )
    assert reply.status_code == 200
    return reply


def rows(db: psycopg.Connection, place: str) -> list[tuple[Any, ...]]:
    return db.execute(
        "SELECT actor, action, target, result, request_id FROM app.audit_log"
        " WHERE workspace_id = %s ORDER BY id",
        (place,),
    ).fetchall()


def asks(db: psycopg.Connection, place: str) -> list[tuple[Any, ...]]:
    return [row for row in rows(db, place) if row[1] == "ask"]


def test_every_route_that_does_something_is_listed_here() -> None:
    assert {route for route in ROUTES if route[0] != "GET"} == LEAVES.keys()


def test_each_action_leaves_its_rows_and_reading_leaves_none(
    client: TestClient, db: psycopg.Connection, place: str, report: str
) -> None:
    assert len(rows(db, place)) == LEAVES["POST", "/v1/workspaces/{workspace_id}/documents"]
    base = f"/v1/workspaces/{place}"
    for path in ("", "/documents", f"/documents/{report}", "/answers", "/audit"):
        assert client.get(base + path).status_code == 200
    assert client.post(f"{base}/search", json={"question": "engine"}).status_code == 200
    assert len(rows(db, place)) == 1
    script(client, Reply(OIL))
    ask(client, place)
    assert len(rows(db, place)) == 2


ENDINGS: dict[str, tuple[Any, str]] = {
    "answered": (Reply(OIL), '"status":"answered"'),
    "not_found": (Reply(NOTHING_FOUND), '"status":"not_found"'),
    "incomplete": (Reply(OIL, cut_off=True), ""),
    "error": (ModelBusy(), "MODEL_BUSY"),
}


@pytest.mark.parametrize("ending", ENDINGS)
def test_an_ask_leaves_one_row_however_it_ends(
    client: TestClient, db: psycopg.Connection, place: str, report: str, ending: str
) -> None:
    turn, seen = ENDINGS[ending]
    script(client, turn)
    become(client, "visitor")
    reply = ask(client, place)
    assert seen in reply.text.replace(" ", "")
    [(actor, _, target, result, request_id)] = asks(db, place)
    assert (actor, result, request_id) == ("visitor", "accepted", reply.headers["x-request-id"])
    saved = db.execute("SELECT id FROM app.answers WHERE workspace_id = %s", (place,)).fetchall()
    assert saved in ([], [(target,)])
    assert saved or ending in ("error", "incomplete")


def test_a_reused_answer_is_an_ask_too(
    client: TestClient, db: psycopg.Connection, place: str, report: str
) -> None:
    script(client, Reply(OIL))  # one turn, so the second is a copy
    ask(client, place)
    become(client, "bob")
    assert '"cached":true' in ask(client, place).text.replace(" ", "")
    assert [row[0] for row in asks(db, place)] == ["owner", "bob"]
    saved = db.execute("SELECT id FROM app.answers ORDER BY created_at, id").fetchall()
    assert [(row[2],) for row in asks(db, place)] == saved


async def test_leaving_early_does_not_hide_the_ask(
    address: Callable[[str], str],
    db: psycopg.Connection,
    client: TestClient,
    place: str,
    report: str,
) -> None:
    async with open_pool(address("api")) as pool:
        reading = answer(
            pool,
            FakeEmbedder(),
            FakeModel([Reply(OIL)]),
            place,
            Asker("ann", timedelta(days=1)),
            "engine",
            request_id="r",
        )
        async with aclosing(reading):
            async for part in reading:
                if part == Stage("reading"):  # before the model has said anything
                    break
    assert [(row[0], row[4]) for row in asks(db, place)] == [("ann", "r")]


def test_nothing_happens_without_its_row(
    client: TestClient, db: psycopg.Connection, place: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: object) -> None:
        raise psycopg.OperationalError

    for module in (intake, service):
        monkeypatch.setattr(module, "add_audit", broken)
    assert upload(client, place).status_code == 503
    assert not db.execute("SELECT 1 FROM app.documents").fetchall()
    app: Any = client.app
    app.state.chat = model = FakeModel([Reply(OIL)])
    assert "UNAVAILABLE" in ask(client, place).text
    assert not model.sent


def test_an_upload_that_fails_leaves_no_row(
    client: TestClient, db: psycopg.Connection, place: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def then_fail(connection: Any, *values: Any) -> None:
        await add_audit(connection, *values)
        raise psycopg.OperationalError

    monkeypatch.setattr(intake, "add_audit", then_fail)
    assert upload(client, place).status_code == 503
    assert rows(db, place) == []


def test_no_content_in_any_row(
    client: TestClient, db: psycopg.Connection, place: str, report: str
) -> None:
    script(client, Reply(OIL))
    assert SECRET in ask(client, place).text
    become(client, "bob")
    assert upload(client, place).status_code == 403
    whole = db.execute(
        "SELECT to_jsonb(a)::text FROM app.audit_log a WHERE workspace_id = %s", (place,)
    ).fetchall()
    assert len(whole) == 3
    assert SECRET not in str(whole)


def entries(client: TestClient, place: str, **params: Any) -> Any:
    reply = client.get(f"/v1/workspaces/{place}/audit", params=params)
    assert reply.status_code == 200, reply.text
    return reply.json()["data"]


def test_an_owner_reads_it_newest_first_and_in_parts(
    client: TestClient, db: psycopg.Connection, place: str, report: str
) -> None:
    other = add_place(db)
    become(client, "bob")
    refused = upload(client, place).headers["x-request-id"]
    upload(client, other)
    become(client, "owner")
    script(client, Reply(OIL))
    ask(client, place)
    first = entries(client, place, limit=2)
    assert [(e["actor"], e["action"], e["result"]) for e in first["items"]] == [
        ("owner", "ask", "accepted"),
        ("bob", "upload", "refused"),
    ]
    entry = first["items"][1]
    assert entry.pop("created_at")
    assert entry == {
        "actor": "bob",
        "action": "upload",
        "target": place,
        "result": "refused",
        "request_id": refused,
    }
    rest = entries(client, place, limit=2, cursor=first["next_cursor"])
    assert [(e["action"], e["target"]) for e in rest["items"]] == [("upload", report)]
    assert rest["next_cursor"] is None
    assert len(entries(client, place)["items"]) == 3
    assert [e["target"] for e in entries(client, other)["items"]] == [other]


@pytest.mark.parametrize("cursor", ["x", "", "-1", "1.5", "9" * 19, "١", "1\n"])
def test_a_wrong_cursor_is_refused(client: TestClient, place: str, cursor: str) -> None:
    reply = client.get(f"/v1/workspaces/{place}/audit", params={"cursor": cursor})
    assert reply.status_code == 422


@pytest.mark.parametrize(("user", "status"), [("visitor", 403), ("bob", 403)])
def test_nobody_else_reads_it(client: TestClient, place: str, user: str, status: int) -> None:
    become(client, user)
    assert client.get(f"/v1/workspaces/{place}/audit").status_code == status


def test_one_workspace_is_read_through_an_index(connect: Callable[[str], Any]) -> None:
    found: Sequence[Any] = (
        connect("migrator")
        .execute("SELECT indexdef FROM pg_indexes WHERE tablename = 'audit_log'")
        .fetchall()
    )
    assert any("(workspace_id, id)" in row[0] for row in found)
