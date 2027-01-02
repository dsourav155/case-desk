"""Who may do what. Every route must be in ROUTES, so a new one can't be left open."""

import io
import json
import logging
from collections.abc import Callable, Iterator
from threading import Thread
from typing import Annotated, Any, get_args

import psycopg
import pytest
from fastapi import Depends
from fastapi.routing import iter_route_contexts
from starlette.testclient import TestClient

from casedesk.config import Settings, load_settings
from casedesk.core.envelope import Envelope, success
from casedesk.core.ids import new_id
from casedesk.http.access import ALLOWED, Access, Action, Allow
from casedesk.http.app import RequestId, create_app
from casedesk.log import setup_logging
from tests.key_server import Signer, serve

# What each route needs. None: any signed-in user. "open": nobody has to sign in.
ROUTES: dict[tuple[str, str], Action | None | str] = {
    ("GET", "/health"): "open",
    ("GET", "/awake"): "open",
    ("GET", "/ready"): "open",
    ("GET", "/v1/workspaces"): None,
    ("POST", "/v1/workspaces"): None,
    ("GET", "/v1/workspaces/{workspace_id}"): "view",
    ("GET", "/v1/workspaces/{workspace_id}/live"): "ask",
    ("POST", "/v1/workspaces/{workspace_id}/search"): "search",
    ("POST", "/v1/workspaces/{workspace_id}/answers"): "ask",
    ("GET", "/v1/workspaces/{workspace_id}/answers"): "own_answers",
    ("GET", "/v1/workspaces/{workspace_id}/answers/{answer_id}"): "own_answers",
    ("DELETE", "/v1/workspaces/{workspace_id}/documents/{document_id}"): "delete",
    ("PATCH", "/v1/workspaces/{workspace_id}"): "settings",
    ("GET", "/v1/workspaces/{workspace_id}/members"): "members",
    ("DELETE", "/v1/workspaces/{workspace_id}/members/{user_id}"): "remove_member",
    ("GET", "/v1/workspaces/{workspace_id}/invites"): "members",
    ("POST", "/v1/workspaces/{workspace_id}/invites"): "invite",
    ("DELETE", "/v1/workspaces/{workspace_id}/invites/{invite_id}"): "invite",
    ("POST", "/v1/invites/accept"): None,
    ("GET", "/v1/workspaces/{workspace_id}/audit"): "audit",
    ("GET", "/v1/workspaces/{workspace_id}/usage"): "usage",
    ("GET", "/v1/workspaces/{workspace_id}/documents"): "view",
    ("POST", "/v1/workspaces/{workspace_id}/documents"): "upload",
    ("GET", "/v1/workspaces/{workspace_id}/documents/{document_id}"): "view",
    ("GET", "/v1/workspaces/{workspace_id}/documents/{document_id}/pages/{number}"): "view",
}
SHARED: set[Action] = {"view", "search", "ask", "own_answers"}
OWNERS_ONLY: set[Action] = {
    "upload",
    "delete",
    "members",
    "invite",
    "remove_member",
    "settings",
    "usage",
    "audit",
}
ACTIONS: list[Action] = sorted(SHARED | OWNERS_ONLY)

SIGNER = Signer()


@pytest.fixture(scope="module")
def keys_url() -> Iterator[str]:
    with serve(SIGNER, 0) as server:
        Thread(target=server.serve_forever).start()
        yield f"http://127.0.0.1:{server.server_port}/api/auth/jwks"
        server.shutdown()


@pytest.fixture
def settings(address: Callable[[str], str], keys_url: str) -> Settings:
    return load_settings({"DATABASE_URL": address("api"), "CASE_JWKS_URL": keys_url})


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    app = create_app(settings)

    def add(action: Action) -> None:
        @app.post(f"/v1/workspaces/{{workspace_id}}/try/{action}")
        async def route(
            access: Annotated[Access, Depends(Allow(action))], request_id: RequestId
        ) -> Envelope[str]:
            return success(access.workspace.role, request_id)

    for action in ACTIONS:
        add(action)
    with TestClient(app) as client:
        yield client


@pytest.fixture
def db(address: Callable[[str], str]) -> Iterator[psycopg.Connection]:
    """As the owner of the tables. Audit rows can't be removed, so tests use new ids instead."""
    with psycopg.connect(address("migrator"), autocommit=True) as connection:
        yield connection
        connection.execute("DELETE FROM app.workspaces")


class Place:
    def __init__(self, db: psycopg.Connection, name: str, *, is_sample: bool = False) -> None:
        self.id = new_id()
        db.execute(
            "INSERT INTO app.workspaces (id, name, is_sample) VALUES (%s, %s, %s)",
            (self.id, name, is_sample),
        )
        for user in ("owner", "viewer"):
            db.execute("INSERT INTO app.memberships VALUES (%s, %s, %s)", (self.id, user, user))


@pytest.fixture
def private(db: psycopg.Connection) -> Place:
    return Place(db, "Private")


@pytest.fixture
def sample(db: psycopg.Connection) -> Place:
    return Place(db, "Sample", is_sample=True)


def signed_in(user: str) -> dict[str, str]:
    return {"authorization": f"Bearer {SIGNER.token(user, visitor=user == 'visitor')}"}


def outcome(client: TestClient, place: str, action: str, user: str) -> str:
    reply = client.post(f"/v1/workspaces/{place}/try/{action}", headers=signed_in(user)).json()
    return str(reply["data"] if reply["ok"] else reply["error"]["code"])


def test_the_table_is_the_agreed_one() -> None:
    assert set(get_args(Action.__value__)) == SHARED | OWNERS_ONLY
    assert {role: set(actions) for role, actions in ALLOWED.items()} == {
        "owner": SHARED | OWNERS_ONLY,
        "viewer": SHARED,
        "visitor": SHARED,
    }


@pytest.mark.parametrize("action", ACTIONS)
def test_in_a_private_workspace(client: TestClient, private: Place, action: Action) -> None:
    assert outcome(client, private.id, action, "owner") == "owner"
    assert outcome(client, private.id, action, "viewer") == (
        "viewer" if action in SHARED else "FORBIDDEN"
    )
    assert outcome(client, private.id, action, "stranger") == "NOT_FOUND"
    assert outcome(client, private.id, action, "visitor") == "NOT_FOUND"
    assert client.post(f"/v1/workspaces/{private.id}/try/{action}").status_code == 401


@pytest.mark.parametrize("action", ACTIONS)
def test_in_a_sample_workspace(client: TestClient, sample: Place, action: Action) -> None:
    assert outcome(client, sample.id, action, "owner") == "owner"
    shared = action in SHARED
    assert outcome(client, sample.id, action, "viewer") == ("viewer" if shared else "FORBIDDEN")
    assert outcome(client, sample.id, action, "stranger") == ("viewer" if shared else "FORBIDDEN")
    assert outcome(client, sample.id, action, "visitor") == ("visitor" if shared else "FORBIDDEN")


def test_a_visitor_is_never_a_member_even_with_a_row(
    client: TestClient, db: psycopg.Connection, private: Place, sample: Place
) -> None:
    for place in (private, sample):
        db.execute("INSERT INTO app.memberships VALUES (%s, 'visitor', 'owner')", (place.id,))
    assert outcome(client, private.id, "view", "visitor") == "NOT_FOUND"
    assert outcome(client, sample.id, "upload", "visitor") == "FORBIDDEN"


def test_membership_counts_only_in_its_own_workspace(
    client: TestClient, db: psycopg.Connection, private: Place
) -> None:
    other = new_id()
    db.execute("INSERT INTO app.workspaces (id, name) VALUES (%s, 'Other')", (other,))
    assert outcome(client, other, "view", "owner") == "NOT_FOUND"


@pytest.mark.parametrize("id", ["01MB1Q732Q8MQX93DHTQ36JG7G", "x", "%00", "%F0%9F%99%82", "a" * 99])
def test_hidden_and_missing_look_the_same(client: TestClient, private: Place, id: str) -> None:
    replies = [
        client.get(f"/v1/workspaces/{place}", headers=signed_in("stranger"))
        for place in (private.id, id)
    ]
    hidden, missing = [
        (reply.status_code, reply.json() | {"request_id": "", "headers": sorted(reply.headers)})
        for reply in replies
    ]
    assert hidden == missing
    assert hidden[0] == 404


def test_changes_to_a_role_work_at_once(
    client: TestClient, db: psycopg.Connection, private: Place
) -> None:
    header = signed_in("viewer")  # the same token throughout
    address = f"/v1/workspaces/{private.id}/try/upload"
    assert client.post(address, headers=header).status_code == 403
    db.execute("UPDATE app.memberships SET role = 'owner' WHERE user_id = 'viewer'")
    assert client.post(address, headers=header).status_code == 200
    db.execute("DELETE FROM app.memberships WHERE user_id = 'viewer'")
    assert client.post(address, headers=header).status_code == 404


def audit(db: psycopg.Connection, place: Place) -> list[tuple[Any, ...]]:
    return db.execute(
        "SELECT actor, action, target, result, request_id FROM app.audit_log"
        " WHERE workspace_id = %s ORDER BY id",
        (place.id,),
    ).fetchall()


def test_refusals_are_in_the_audit_log(
    client: TestClient, db: psycopg.Connection, private: Place, sample: Place
) -> None:
    ids = []
    for user, action in (("viewer", "upload"), ("stranger", "view")):
        reply = client.post(f"/v1/workspaces/{private.id}/try/{action}", headers=signed_in(user))
        ids.append(reply.json()["request_id"])
    outcome(client, private.id, "upload", "owner")
    assert audit(db, private) == [
        ("viewer", "upload", private.id, "refused", ids[0]),
        ("stranger", "view", private.id, "refused", ids[1]),
    ]
    # Anyone can be a visitor, so their refusals could fill the table.
    outcome(client, sample.id, "upload", "visitor")
    assert audit(db, sample) == []


def test_a_missing_workspace_leaves_no_audit_row(
    client: TestClient, db: psycopg.Connection
) -> None:
    id = new_id()
    outcome(client, id, "view", "stranger")
    assert db.execute("SELECT 1 FROM app.audit_log WHERE workspace_id = %s", (id,)).fetchall() == []


def test_the_log_names_a_workspace_only_once_access_is_given(
    client: TestClient, private: Place, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", root.handlers[:])
    monkeypatch.setattr(root, "level", root.level)
    stream = io.StringIO()
    setup_logging("info", stream)
    client.get(f"/v1/workspaces/{private.id}", headers=signed_in("viewer"))
    client.get("/v1/workspaces/private-words", headers=signed_in("viewer"))
    lines = [json.loads(line) for line in stream.getvalue().splitlines()]
    good, bad = [line for line in lines if line["event"] == "request"]
    assert good["workspace_id"] == private.id
    assert "workspace_id" not in bad
    assert "private-words" not in stream.getvalue()


def test_one_workspace(client: TestClient, sample: Place) -> None:
    reply = client.get(f"/v1/workspaces/{sample.id}", headers=signed_in("visitor"))
    assert reply.json()["data"] == {
        "id": sample.id,
        "name": "Sample",
        "is_sample": True,
        "role": "visitor",
        "retention_days": None,
        "answer_retention_days": 30,
        "hub_enabled": False,
    }


def test_the_list_has_mine_and_the_sample(
    client: TestClient, db: psycopg.Connection, private: Place, sample: Place
) -> None:
    db.execute("INSERT INTO app.workspaces (id, name) VALUES (%s, 'Not mine')", (new_id(),))
    db.execute("INSERT INTO app.memberships VALUES (%s, 'visitor', 'owner')", (private.id,))

    def listed(user: str) -> list[tuple[str, str]]:
        reply = client.get("/v1/workspaces", headers=signed_in(user))
        return [(workspace["name"], workspace["role"]) for workspace in reply.json()["data"]]

    assert listed("owner") == [("Private", "owner"), ("Sample", "owner")]
    assert listed("viewer") == [("Private", "viewer"), ("Sample", "viewer")]
    assert listed("stranger") == [("Sample", "viewer")]
    assert listed("visitor") == [("Sample", "visitor")]


def test_every_route_is_in_the_table_and_asks_for_its_permission(settings: Settings) -> None:
    found: dict[tuple[str, str], Action | None | str] = {}
    for route in iter_route_contexts(create_app(settings).routes):
        path = str(route.path)
        needs = [d.call.action for d in route.dependant.dependencies if isinstance(d.call, Allow)]
        assert len(needs) == (1 if "{workspace_id}" in path else 0), path
        for method in route.methods or ():
            expected = ROUTES.get((method, path), "missing from ROUTES")
            found[method, path] = needs[0] if needs else expected
    assert found == ROUTES


@pytest.mark.parametrize(("method", "path"), [k for k, needs in ROUTES.items() if needs != "open"])
def test_every_other_route_needs_a_token(client: TestClient, method: str, path: str) -> None:
    assert client.request(method, path.replace("{workspace_id}", new_id())).status_code == 401
