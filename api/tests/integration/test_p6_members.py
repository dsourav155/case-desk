"""Links that let one person in, and removing people again."""

import asyncio
import hashlib
import io
import logging
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from threading import Thread
from typing import Any

import httpx2
import psycopg
import pytest
from starlette.testclient import TestClient

from casedesk.config import load_settings
from casedesk.core.ids import new_id
from casedesk.db.pool import open_pool
from casedesk.db.repo import LastOwner, for_workspace
from casedesk.db.workspaces import accept_invite
from casedesk.http.app import create_app
from casedesk.log import setup_logging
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


@pytest.fixture
def place(db: psycopg.Connection) -> str:
    return add_place(db)


def add_place(db: psycopg.Connection) -> str:
    id = new_id()
    db.execute("INSERT INTO app.workspaces (id, name) VALUES (%s, 'Case')", (id,))
    add_member(db, id, "owner", "owner")
    return id


def add_member(db: psycopg.Connection, place: str, user: str, role: str = "viewer") -> None:
    db.execute("INSERT INTO app.memberships VALUES (%s, %s, %s)", (place, user, role))


def call(
    client: TestClient, user: str, method: str, path: str, body: Any = None
) -> httpx2.Response:
    token = SIGNER.token(user, visitor=user == "visitor")
    reply: httpx2.Response = client.request(
        method, f"/v1/{path}", json=body, headers={"authorization": f"Bearer {token}"}
    )
    return reply


def invite(client: TestClient, place: str) -> dict[str, str]:
    reply = call(client, "owner", "POST", f"workspaces/{place}/invites")
    assert reply.status_code == 200, reply.text
    data: dict[str, str] = reply.json()["data"]
    return data


def accept(client: TestClient, user: str, token: str) -> httpx2.Response:
    return call(client, user, "POST", "invites/accept", {"token": token})


def members(db: psycopg.Connection, place: str) -> dict[str, str]:
    return dict(
        db.execute(
            "SELECT user_id, role FROM app.memberships WHERE workspace_id = %s", (place,)
        ).fetchall()
    )


def audit(db: psycopg.Connection, place: str) -> list[tuple[Any, ...]]:
    return db.execute(
        "SELECT actor, action, target, result FROM app.audit_log WHERE workspace_id = %s"
        " ORDER BY id",
        (place,),
    ).fetchall()


def test_from_link_to_member_to_removed(
    client: TestClient, db: psycopg.Connection, place: str
) -> None:
    link = invite(client, place)
    assert call(client, "bob", "GET", f"workspaces/{place}").status_code == 404
    joined = accept(client, "bob", link["token"])
    assert joined.status_code == 200
    assert (joined.json()["data"]["id"], joined.json()["data"]["role"]) == (place, "viewer")
    assert call(client, "bob", "GET", f"workspaces/{place}").status_code == 200
    listed = call(client, "owner", "GET", f"workspaces/{place}/members").json()["data"]
    assert [(m["user_id"], m["role"]) for m in listed] == [("owner", "owner"), ("bob", "viewer")]
    assert all(m["created_at"] for m in listed)
    removed = call(client, "owner", "DELETE", f"workspaces/{place}/members/bob")
    assert removed.json()["data"] == listed[1]
    assert call(client, "bob", "GET", f"workspaces/{place}").status_code == 404
    assert accept(client, "bob", link["token"]).status_code == 404  # used, so no way back
    assert audit(db, place) == [
        ("owner", "invite", link["id"], "done"),
        ("bob", "view", place, "refused"),
        ("bob", "accept_invite", link["id"], "done"),
        ("owner", "remove_member", "bob", "done"),
        ("bob", "view", place, "refused"),
        ("bob", "accept_invite", link["id"], "refused"),
    ]


def test_a_link_is_long_random_and_lasts_a_week(
    client: TestClient, db: psycopg.Connection, place: str
) -> None:
    links = [invite(client, place) for _ in range(3)]
    assert len({link["token"] for link in links}) == 3
    for link in links:
        assert len(link["token"]) >= 43  # 32 bytes
        made, ends = (datetime.fromisoformat(link[key]) for key in ("created_at", "expires_at"))
        assert ends - made == timedelta(days=7)


def test_the_link_itself_is_shown_once_and_never_kept(
    client: TestClient, db: psycopg.Connection, place: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", root.handlers[:])
    monkeypatch.setattr(root, "level", root.level)
    stream = io.StringIO()
    setup_logging("info", stream)
    link = invite(client, place)
    accept(client, "bob", link["token"] + "x")
    listed = call(client, "owner", "GET", f"workspaces/{place}/invites")
    assert listed.json()["data"] == [
        {key: link[key] for key in ("id", "role", "expires_at", "created_at")}
    ]
    rows = db.execute("SELECT to_jsonb(i)::text, token_hash FROM app.invites i").fetchall()
    kept = str(rows) + str(audit(db, place)) + stream.getvalue()
    assert link["token"] not in listed.text + kept
    assert rows[0][1] == hashlib.sha256(link["token"].encode()).digest()


def test_bad_links_all_look_the_same(
    client: TestClient, db: psycopg.Connection, place: str
) -> None:
    used, expired, cancelled, good = (invite(client, place) for _ in range(4))
    accept(client, "bob", used["token"])
    db.execute("UPDATE app.invites SET expires_at = now() WHERE id = %s", (expired["id"],))
    path = f"workspaces/{place}/invites/{cancelled['id']}"
    assert call(client, "owner", "DELETE", path).json()["data"]["id"] == cancelled["id"]
    altered = good["token"][:-1] + ("A" if good["token"][-1] != "A" else "B")
    for token in (
        used["token"],
        expired["token"],
        cancelled["token"],
        altered,
        good["token"].swapcase(),
        good["id"],
        "",
        "\x00",
        "é",
    ):
        reply = accept(client, "carol", token)
        assert reply.status_code == 404
        assert reply.json()["error"] == {
            "code": "NOT_FOUND",
            "message": "This link doesn't work any more. Ask for a new one.",
            "details": None,
        }
    assert members(db, place) == {"owner": "owner", "bob": "viewer"}
    # The two that name a real invite are recorded. The others belong to no workspace.
    refused = [row for row in audit(db, place) if row[3] == "refused"]
    assert [row[2] for row in refused] == [used["id"], expired["id"]]
    assert accept(client, "carol", good["token"]).status_code == 200


@pytest.mark.parametrize("body", [{}, {"token": 5}, {"token": "a" * 201}, {"token": "a", "x": 1}])
def test_a_wrong_body_is_refused(client: TestClient, body: Any) -> None:
    assert call(client, "bob", "POST", "invites/accept", body).status_code == 422


def test_half_a_character_is_not_a_crash(client: TestClient) -> None:
    headers = {
        "authorization": f"Bearer {SIGNER.token('bob')}",
        "content-type": "application/json",
    }
    reply = client.post("/v1/invites/accept", content=b'{"token": "\\ud800"}', headers=headers)
    assert reply.status_code == 422


def test_a_visitor_cannot_use_a_link(
    client: TestClient, db: psycopg.Connection, place: str
) -> None:
    link = invite(client, place)
    assert accept(client, "visitor", link["token"]).status_code == 403
    assert accept(client, "bob", link["token"]).status_code == 200
    assert members(db, place) == {"owner": "owner", "bob": "viewer"}


def test_a_member_does_not_use_up_a_link_or_change_role(
    client: TestClient, db: psycopg.Connection, place: str
) -> None:
    link = invite(client, place)
    before = audit(db, place)
    assert accept(client, "owner", link["token"]).json()["data"]["role"] == "owner"
    assert audit(db, place) == before
    assert accept(client, "bob", link["token"]).status_code == 200
    # Again, as after a lost reply: still fine for bob, who is in.
    assert accept(client, "bob", link["token"]).status_code == 200
    assert len(audit(db, place)) == len(before) + 1


async def test_two_people_at_once_and_only_one_gets_in(
    address: Callable[[str], str], client: TestClient, db: psycopg.Connection, place: str
) -> None:
    token = invite(client, place)["token"]

    async with open_pool(address("api")) as pool:

        async def join(user: str) -> Any:
            async with pool.connection() as connection:
                return await accept_invite(connection, token, user, "r")

        joined = await asyncio.gather(*(join(f"user{n}") for n in range(5)))
    assert sum(found is not None for found in joined) == 1
    assert len(members(db, place)) == 2


async def test_one_person_with_two_links_at_once_uses_up_one(
    address: Callable[[str], str], client: TestClient, db: psycopg.Connection
) -> None:
    async with open_pool(address("api")) as pool:

        async def join(token: str) -> Any:
            async with pool.connection() as connection:
                return await accept_invite(connection, token, "bob", "r")

        for _ in range(10):
            place = add_place(db)
            links = [invite(client, place) for _ in range(2)]
            joined = await asyncio.gather(*(join(link["token"]) for link in links))
            assert [found and found.role for found in joined] == ["viewer", "viewer"]
            used = db.execute(
                "SELECT count(used_at) FROM app.invites WHERE workspace_id = %s", (place,)
            ).fetchone()
            assert used == (1,)
            assert [row[1] for row in audit(db, place)].count("accept_invite") == 1


def test_only_waiting_links_are_listed_and_can_be_cancelled(
    client: TestClient, db: psycopg.Connection, place: str
) -> None:
    used, expired, first, second = (invite(client, place) for _ in range(4))
    accept(client, "bob", used["token"])
    db.execute("UPDATE app.invites SET expires_at = now() WHERE id = %s", (expired["id"],))
    path = f"workspaces/{place}/invites"
    listed = call(client, "owner", "GET", path).json()["data"]
    assert [item["id"] for item in listed] == [second["id"], first["id"]]
    before = len(audit(db, place))
    for id in (used["id"], "x", "%00", new_id()):
        assert call(client, "owner", "DELETE", f"{path}/{id}").status_code == 404
    assert len(audit(db, place)) == before
    assert call(client, "owner", "DELETE", f"{path}/{first['id']}").status_code == 200
    assert call(client, "owner", "DELETE", f"{path}/{first['id']}").status_code == 404
    assert audit(db, place)[before:] == [("owner", "cancel_invite", first["id"], "done")]


def test_the_last_owner_stays(client: TestClient, db: psycopg.Connection, place: str) -> None:
    add_member(db, place, "bob")
    add_member(db, add_place(db), "second", "owner")  # an owner, but of another workspace
    path = f"workspaces/{place}/members"
    reply = call(client, "owner", "DELETE", f"{path}/owner")
    assert reply.status_code == 409
    assert reply.json()["error"] == {
        "code": "CONFLICT",
        "message": "The last owner can't be removed.",
        "details": None,
    }
    assert members(db, place) == {"owner": "owner", "bob": "viewer"}
    assert audit(db, place) == []
    add_member(db, place, "second", "owner")
    assert call(client, "owner", "DELETE", f"{path}/owner").status_code == 200
    assert call(client, "second", "DELETE", f"{path}/second").status_code == 409


async def test_two_owners_removing_each_other_leave_one(
    address: Callable[[str], str], db: psycopg.Connection
) -> None:
    async with open_pool(address("api")) as pool:

        async def remove(place: str, user: str) -> bool:
            async with pool.connection() as connection:
                try:
                    await for_workspace(connection, place).remove_member(user)
                except LastOwner:
                    return False
                return True

        for _ in range(10):
            place = add_place(db)
            add_member(db, place, "second", "owner")
            done = await asyncio.gather(remove(place, "owner"), remove(place, "second"))
            assert sorted(done) == [False, True]
            assert len(members(db, place)) == 1


def test_someone_who_is_not_a_member_cannot_be_removed(
    client: TestClient, db: psycopg.Connection, place: str
) -> None:
    other = add_place(db)
    add_member(db, other, "bob")
    for user in ("bob", "nobody", "%F0%9F%99%82"):
        reply = call(client, "owner", "DELETE", f"workspaces/{place}/members/{user}")
        assert reply.status_code == 404
    for user in ("%00", "a" * 201):
        reply = call(client, "owner", "DELETE", f"workspaces/{place}/members/{user}")
        assert reply.status_code == 422
    assert "bob" in members(db, other)
    assert audit(db, place) == []


def test_viewers_can_do_none_of_this(
    client: TestClient, db: psycopg.Connection, place: str
) -> None:
    add_member(db, place, "bob")
    id = invite(client, place)["id"]
    before = len(audit(db, place))
    tries = [
        ("GET", "members", "members"),
        ("GET", "invites", "members"),
        ("POST", "invites", "invite"),
        ("DELETE", f"invites/{id}", "invite"),
        ("DELETE", "members/owner", "remove_member"),
        ("DELETE", "members/bob", "remove_member"),
    ]
    for method, path, _ in tries:
        assert call(client, "bob", method, f"workspaces/{place}/{path}").status_code == 403
    assert [row[1] for row in audit(db, place)[before:]] == [action for *_, action in tries]


@pytest.mark.parametrize("what", ["invite", "cancel", "accept", "remove"])
def test_nothing_changes_without_its_audit_row(
    client: TestClient,
    db: psycopg.Connection,
    place: str,
    monkeypatch: pytest.MonkeyPatch,
    what: str,
) -> None:
    add_member(db, place, "bob")
    link = invite(client, place)

    def state() -> list[Any]:
        found = db.execute("SELECT id, used_at FROM app.invites").fetchall()
        return [found, members(db, place)]

    before = state()

    async def broken(*_: object) -> None:
        raise psycopg.OperationalError

    monkeypatch.setattr("casedesk.http.members.add_audit", broken)
    monkeypatch.setattr("casedesk.db.workspaces.add_audit", broken)
    base = f"workspaces/{place}"
    reply = {
        "invite": lambda: call(client, "owner", "POST", f"{base}/invites"),
        "cancel": lambda: call(client, "owner", "DELETE", f"{base}/invites/{link['id']}"),
        "accept": lambda: accept(client, "carol", link["token"]),
        "remove": lambda: call(client, "owner", "DELETE", f"{base}/members/bob"),
    }[what]()
    assert reply.status_code == 503
    assert state() == before
