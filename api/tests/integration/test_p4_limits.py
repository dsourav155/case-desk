import json
from collections.abc import Callable, Iterator, MutableMapping
from threading import Thread
from typing import Any

import psycopg
import pytest
from starlette.testclient import TestClient

from casedesk.config import load_settings
from casedesk.core.ids import new_id
from casedesk.http.app import create_app
from tests.key_server import Signer, serve

SIGNER = Signer()
WEB = "http://localhost:3000"
SAFE = {
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "content-security-policy": "default-src 'none'; frame-ancestors 'none'",
    "strict-transport-security": "max-age=31536000",
    "cache-control": "no-store",
}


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

    @app.get("/v1/crash")
    async def crash() -> None:
        raise RuntimeError

    with TestClient(app) as client:
        yield client


@pytest.fixture
def place(db: psycopg.Connection) -> str:
    id = new_id()
    db.execute("INSERT INTO app.workspaces (id, name) VALUES (%s, 'Case')", (id,))
    db.execute("INSERT INTO app.memberships VALUES (%s, 'ann', 'owner')", (id,))
    return id


def signed_in(user: str = "ann") -> dict[str, str]:
    return {"authorization": f"Bearer {SIGNER.token(user)}"}


def test_the_61st_request_in_a_minute_has_to_wait(client: TestClient) -> None:
    for _ in range(60):
        assert client.get("/v1/workspaces", headers=signed_in()).status_code == 200
    reply = client.get("/v1/workspaces", headers=signed_in())
    assert (reply.status_code, reply.json()["error"]["code"]) == (429, "RATE_LIMITED")
    assert 50 <= int(reply.headers["retry-after"]) <= 60
    assert client.get("/v1/workspaces", headers=signed_in("bob")).status_code == 200
    assert client.get("/health").status_code == 200


def test_refusals_count_too_so_they_cannot_fill_the_audit_log(
    client: TestClient, db: psycopg.Connection, place: str
) -> None:
    address = f"/v1/workspaces/{place}"
    codes = [client.get(address, headers=signed_in("stranger")).status_code for _ in range(70)]
    assert codes == [404] * 60 + [429] * 10
    rows = db.execute("SELECT 1 FROM app.audit_log WHERE workspace_id = %s", (place,)).fetchall()
    assert len(rows) == 60


def test_a_forged_token_does_not_use_up_someones_requests(client: TestClient) -> None:
    forged = {"authorization": f"Bearer {Signer().token('ann')}"}
    for _ in range(70):
        assert client.get("/v1/workspaces", headers=forged).status_code == 401
    assert client.get("/v1/workspaces", headers=signed_in()).status_code == 200


@pytest.mark.parametrize("declared", [True, False])
def test_bodies_over_64_kb_are_refused(client: TestClient, place: str, declared: bool) -> None:
    body = json.dumps({"question": "a", "extra": "x" * 65536}).encode()

    def pieces() -> Iterator[bytes]:  # sent without saying how long it is
        for start in range(0, len(body), 1000):
            yield body[start : start + 1000]

    reply = client.post(
        f"/v1/workspaces/{place}/search",
        content=body if declared else pieces(),
        headers=signed_in() | {"content-type": "application/json"},
    )
    assert reply.status_code == 413
    assert reply.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
    assert len(reply.headers["x-request-id"]) == 26


def test_small_pieces_are_added_up(client: TestClient, place: str) -> None:
    """The test client joins pieces before it sends them, so this calls the app directly."""
    taken, statuses = 0, []

    async def receive() -> dict[str, Any]:
        nonlocal taken
        taken += 1
        return {"type": "http.request", "body": b" " * 1024, "more_body": taken < 200}

    async def send(message: MutableMapping[str, Any]) -> None:
        if message["type"] == "http.response.start":
            statuses.append(message["status"])

    headers = signed_in() | {"content-type": "application/json"}
    scope = {
        "type": "http",
        "method": "POST",
        "path": f"/v1/workspaces/{place}/search",
        "query_string": b"",
        "headers": [(name.encode(), value.encode()) for name, value in headers.items()],
    }
    assert client.portal is not None
    client.portal.call(client.app, scope, receive, send)
    assert statuses == [413]
    assert taken == 65  # and stops reading there


def test_uploads_may_be_larger(client: TestClient, place: str) -> None:
    reply = client.post(
        f"/v1/workspaces/{place}/documents",
        content=b"word " * 20_000,
        headers=signed_in() | {"x-file-name": "a.txt"},
    )
    assert reply.status_code == 202


@pytest.mark.parametrize(
    ("path", "status"),
    [("/health", 200), ("/v1/workspaces", 401), ("/no", 404), ("/v1/crash", 500)],
)
def test_every_reply_has_the_safety_headers_and_can_be_read_by_the_web_app(
    client: TestClient, path: str, status: int
) -> None:
    reply = client.get(path, headers={"origin": WEB})
    assert reply.status_code == status
    assert {name: reply.headers.get(name) for name in SAFE} == SAFE
    assert reply.headers["access-control-allow-origin"] == WEB
    exposed = {name.strip() for name in reply.headers["access-control-expose-headers"].split(",")}
    assert exposed == {"X-Request-Id", "Retry-After"}
    assert "access-control-allow-credentials" not in reply.headers
    assert "Origin" in reply.headers["vary"]


OTHERS = [
    "http://localhost:3001",
    "https://localhost:3000",
    "http://localhost:3000.evil.example",
    "null",
]


@pytest.mark.parametrize("origin", OTHERS)
def test_other_sites_cannot_read_replies(client: TestClient, origin: str) -> None:
    reply = client.get("/health", headers={"origin": origin})
    assert "access-control-allow-origin" not in reply.headers


def ask_first(client: TestClient, origin: str, method: str, headers: str) -> tuple[int, str | None]:
    """The question a browser asks before it sends the real request."""
    reply = client.options(
        "/v1/workspaces",
        headers={
            "origin": origin,
            "access-control-request-method": method,
            "access-control-request-headers": headers,
        },
    )
    return reply.status_code, reply.headers.get("access-control-allow-origin")


@pytest.mark.parametrize("method", ["GET", "POST", "PATCH", "DELETE"])
def test_the_web_app_may_send_what_it_needs(client: TestClient, method: str) -> None:
    headers = "authorization, content-type, x-file-name, x-source-url"
    assert ask_first(client, WEB, method, headers) == (200, WEB)


def test_anything_else_is_refused_beforehand(client: TestClient) -> None:
    for origin in OTHERS:
        assert ask_first(client, origin, "GET", "authorization") == (400, None)
    assert ask_first(client, WEB, "PUT", "authorization")[0] == 400
    assert ask_first(client, WEB, "GET", "x-other")[0] == 400
