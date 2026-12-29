import io
import json
import logging
from collections.abc import Callable, Iterator
from threading import Thread

import pytest
from starlette.testclient import TestClient

from casedesk.config import load_settings
from casedesk.core.envelope import Envelope, success
from casedesk.http.app import RequestId, create_app
from casedesk.http.auth import CurrentUser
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
def client(address: Callable[[str], str], keys_url: str) -> Iterator[TestClient]:
    app = create_app(load_settings({"DATABASE_URL": address("api"), "CASE_JWKS_URL": keys_url}))

    @app.get("/v1/me")
    async def me(user: CurrentUser, request_id: RequestId, number: int = 0) -> Envelope[list[str]]:
        return success([user.id, "visitor" if user.is_visitor else "member"], request_id)

    with TestClient(app) as client:
        yield client


@pytest.mark.parametrize("scheme", ["Bearer", "bearer"])
def test_a_token_in_the_header_signs_in(client: TestClient, scheme: str) -> None:
    header = {"authorization": f"{scheme} {SIGNER.token('v1', visitor=True)}"}
    assert client.get("/v1/me", headers=header).json()["data"] == ["v1", "visitor"]


@pytest.mark.parametrize("header", [None, "", "Bearer", "Bearer ", "Bearer x", "Basic YTpi"])
def test_without_a_good_token(client: TestClient, header: str | None) -> None:
    reply = client.get("/v1/me", headers={} if header is None else {"authorization": header})
    assert (reply.status_code, reply.json()["error"]["code"]) == (401, "UNAUTHENTICATED")
    assert reply.headers["www-authenticate"] == "Bearer"


def test_a_token_in_the_address_does_not_count(client: TestClient) -> None:
    token = SIGNER.token()
    for name in ("token", "access_token", "authorization"):
        assert client.get("/v1/me", params={name: token}).status_code == 401


def test_the_token_is_checked_before_the_input(client: TestClient) -> None:
    assert client.get("/v1/me?number=x").status_code == 401


def test_the_log_has_the_user_but_not_the_token(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", root.handlers[:])
    monkeypatch.setattr(root, "level", root.level)
    stream = io.StringIO()
    setup_logging("debug", stream)
    token = SIGNER.token("ann")
    client.get("/v1/me", headers={"authorization": f"Bearer {token}"})
    client.get("/v1/me", headers={"authorization": f"Bearer {token}x"})
    lines = [json.loads(line) for line in stream.getvalue().splitlines()]
    good, bad = [line for line in lines if line["event"] == "request"]
    assert good["user_id"] == "ann"
    assert "user_id" not in bad
    assert not any(piece in stream.getvalue() for piece in token.split("."))


def test_health_needs_no_token(client: TestClient) -> None:
    assert client.get("/health").status_code == 200
